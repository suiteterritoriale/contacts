"""People and group suggestions for other Suite apps (``/external_api/``).

The method, before the details: the response has ``limit`` places, filled
from four queues in priority order. Every queue only holds rows matching
the query, and the database hands each one over already sorted:

1. rows the user picked in the last ``MAX_RANKED_AGE``
   (``/interactions/``), by decayed rank;
2. rows the user starred, alphabetical;
3. rows where a word *starts with* the query, alphabetical;
4. rows with the query *inside* a word (words of 3+ characters only),
   alphabetical.

Queues 1 and 2 accept a match anywhere in a word: they are small and
personal, so a weaker match is fine. Queue 3 keeps word starts apart from
queue 4 because, across a whole directory, a word start ("mar": Martin) is
far more likely what the user means than a match inside a word ("mar":
Dumarais).

Each queue is asked only for the places still missing, skips the rows
already placed, and the search stops as soon as every place is filled. It
is exact (a queue that returns fewer rows than asked for has no more, and a
later queue only holds lower-priority rows) and fast (no query returns more
than a few dozen rows, whatever the size of the address book; PostgreSQL
can read more rows to find them). See docs/resource_server.md,
"Performance".

"Matching" means every word of the query is found in the row's
``search_text``: names, nickname, company, department, emails and phone
numbers, not the job title, notes or addresses
(``core.utils.build_search_text``). So "mai" also finds everyone whose
company is "Mairie de Brigny".

The user's correspondents (``core.models.Correspondent``: addresses they
interacted with but have no contact for) are individuals too: they join
the contacts in every queue but the favorites, matched on their name and
address.

The ``kinds`` of a search are card kinds (``core.services.jscontact``):
``individual``, ``org`` and ``group``. Each queue keeps only the rows of
these kinds before it applies the limit.
"""

import datetime
from dataclasses import dataclass
from functools import cached_property

from django.conf import settings
from django.db.models import Count, F, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce, Lower
from django.utils import timezone

from core import models
from core.enums import Scope
from core.phones import phone_query_digits
from core.services import jscontact
from core.utils import fold

# The tables a result row comes from.
CONTACT = "contact"
GROUP = jscontact.GROUP
CORRESPONDENT = "correspondent"
KINDS = jscontact.KINDS

# Interactions considered for ranking, most recent first. A pick older
# than a year weighs under 1/4000 of a fresh one with the default half-life.
MAX_RANKED = 1000
# A row that the user last picked before that is not in step 1: apps can give
# interactions of many years ago, which must not come before the favorites.
# The next steps still find the row, in alphabetical order.
MAX_RANKED_AGE = datetime.timedelta(days=180)
# Extra rows every step asks for. The user's own card is never suggested;
# it is dropped in Python (``_keep``), since matching it in SQL means
# comparing normalized addresses inside JSON lists, inherited by overlays.
# Without the margin, a dropped card would leave a step one row short, and
# the runner would wrongly take that step for exhausted. 3 covers the
# user's synced directory entry plus a duplicate or two in their own book.
SELF_MARGIN = 3
# Words shorter than this only match the start of a word: the trigram
# index can't serve "anywhere" below three characters (see ``anywhere``).
MIN_ANYWHERE_LENGTH = 3


@dataclass(frozen=True)
class Query:
    """A search query, folded and split as ``search_text`` is stored."""

    words: tuple

    @classmethod
    def parse(cls, text):
        """Parse *text*; a phone number is one run of digits."""
        if digits := phone_query_digits(text or ""):
            return cls((digits,))
        return cls(tuple(fold(text).split()))

    def __bool__(self):
        return bool(self.words)

    @property
    def can_match_inside(self):
        """Whether step 4 can find anything step 3 didn't."""
        return any(len(word) >= MIN_ANYWHERE_LENGTH for word in self.words)

    def word_start(self):
        """Every word of the query starts a word of the row."""
        condition = Q()
        for word in self.words:
            condition &= Q(search_text__contains=f" {word}")
        return condition

    def anywhere(self):
        """Every word matches: inside a word from 3 characters, else a start."""
        condition = Q()
        for word in self.words:
            # The trigram index stores 3-character pieces, padded with spaces
            # at word edges ("mairie": "  m", " ma", "mai", ...). "%ma%" gives
            # no full trigram, so Postgres would read the whole index, while
            # " ma" hits a word-start trigram: short words match starts only.
            if len(word) >= MIN_ANYWHERE_LENGTH:
                condition &= Q(search_text__contains=word)
            else:
                condition &= Q(search_text__contains=f" {word}")
        return condition


def _has_email(personal):
    """Rows with at least one address; an overlay may read its parent's."""
    own = Q(emails__0__isnull=False)
    if not personal:
        return own
    inherited = Q(overlay_of__emails__0__isnull=False) & ~Q(
        overridden_fields__contains=["emails"]
    )
    return own | inherited


def _kind_in(values, personal):
    """Rows of a kind in *values*; an overlay may read its parent's."""
    own = Q(kind__in=values)
    if not personal:
        return own
    inherited = Q(overlay_of__isnull=False) & ~Q(overridden_fields__contains=["kind"])
    return (own & ~inherited) | (inherited & Q(overlay_of__kind__in=values))


# Columns a result needs (core.services.jscontact.contact_card, the self
# filter); the rest (photo, notes, vCard extras, addresses, search_text...)
# stays in the database.
CONTACT_FIELDS = (
    "id",
    "organization_id",
    "owner_id",
    "scope",
    "source",
    "overlay_of_id",
    "overridden_fields",
    "kind",
    "form_of_address",
    "full_name",
    "honorific_prefix",
    "given_name",
    "middle_name",
    "family_name",
    "honorific_suffix",
    "nickname",
    "emails",
    "company",
    "department",
    "job_title",
    "photo_hash",
    "photo_url",
    "sort_key",
)
GROUP_FIELDS = ("id", "organization_id", "owner_id", "scope", "source", "name", "email")


def contact_books(user, kinds=None):
    """The user's searchable contacts, as two querysets: personal, organization.

    Kept apart so each walks the ``(organization, owner, sort_key)`` index
    on its own: an OR of both books can't be read in order from one index.
    The books show the cards the user sees (``ContactQuerySet.effective``).
    Contacts without any email are left out (consumers invite by email).
    *kinds* are stored contact kinds (``ContactKind`` values, "" included),
    not card kinds. The books keep only the contacts of these kinds, as the
    user sees them. None keeps all the contacts and adds no filter.
    """
    personal = (
        models.Contact.objects.personal_book(user)
        .filter(_has_email(personal=True))
        .select_related("overlay_of")
        .only(*CONTACT_FIELDS, *(f"overlay_of__{field}" for field in CONTACT_FIELDS))
    )
    organization = (
        models.Contact.objects.organization_book(user)
        .filter(_has_email(personal=False))
        .only(*CONTACT_FIELDS)
    )
    if kinds is not None:
        personal = personal.filter(_kind_in(kinds, personal=True))
        organization = organization.filter(_kind_in(kinds, personal=False))
    return personal, organization


def group_book(user):
    """The groups the user may see."""
    return models.ContactGroup.objects.visible_to(user).only(*GROUP_FIELDS)


def correspondent_book(user):
    """The user's correspondents."""
    return models.Correspondent.objects.filter(user=user)


def with_members_count(groups, user):
    """Annotate ``members_count``: visible, non-trashed members.

    An overlay and its parent are one logical contact. Counted per group
    from its own memberships (an index lookup each), not by checking members
    against everything the user can see.
    """
    memberships = (
        models.ContactGroupMembership.objects.filter(
            group=OuterRef("pk"),
            contact__organization_id=user.organization_id,
            contact__deleted_at__isnull=True,
        )
        .filter(Q(contact__scope=Scope.ORGANIZATION) | Q(contact__owner_id=user.pk))
        .order_by()
        .values("group")
        .annotate(
            count=Count(Coalesce("contact__overlay_of_id", "contact_id"), distinct=True)
        )
        .values("count")
    )
    return groups.annotate(members_count=Coalesce(Subquery(memberships), Value(0)))


def _sort_key(kind, row):
    return row.name.lower() if kind == GROUP else row.sort_key


class _Search:
    """One search: the steps, what they found, what is left to find."""

    def __init__(self, user, query, kinds, limit):
        self.user = user
        self.query = query
        self.kinds = kinds
        self.limit = limit
        self.results = []  # (kind, row), in order
        self.taken = {CONTACT: set(), GROUP: set(), CORRESPONDENT: set()}
        self.own_email = models.normalize_email(user.email)

    @cached_property
    def contact_kinds(self):
        """The stored contact kinds behind the card kinds of the search."""
        return tuple(
            value
            for value in models.ContactKind.values
            if jscontact.card_kind(value) in self.kinds
        )

    @property
    def finds_correspondents(self):
        """Whether the search finds correspondents: they are individuals."""
        return jscontact.INDIVIDUAL in self.kinds

    def books(self):
        """The contact books, with only the contacts of the kinds to find.

        When the search finds all the contact kinds, the books get no kind
        filter.
        """
        if len(self.contact_kinds) == len(models.ContactKind.values):
            return contact_books(self.user)
        return contact_books(self.user, self.contact_kinds)

    @property
    def missing(self):
        """How many more rows the response needs."""
        return self.limit - len(self.results)

    def _is_self(self, kind, row):
        if kind == CORRESPONDENT:
            return row.value == self.own_email
        return kind == CONTACT and self.own_email in row.email_values

    def _keep(self, rows):
        """Add *rows* (kind, row) in order, until every place is filled.

        Skips the user's own card, their own collected address, and rows
        already placed by an earlier step (``_untaken`` excludes those in SQL
        already; this is the backstop).
        """
        for kind, row in rows:
            if len(self.results) >= self.limit:
                return
            if self._is_self(kind, row) or row.pk in self.taken[kind]:
                continue
            self.taken[kind].add(row.pk)
            self.results.append((kind, row))

    def _untaken(self, queryset, kind):
        """*queryset* without the rows already placed (a person takes one place)."""
        if self.taken[kind]:
            return queryset.exclude(pk__in=self.taken[kind])
        return queryset

    def _alphabetical(self, condition_for):
        """Rows matching a condition, alphabetical, at most ``missing``.

        Shared by steps 2, 3 and 4. *condition_for(kind)* gives the filter
        for each kind. For the correspondents, None skips them. The personal
        book, the organization book, the correspondents and the groups are
        queried apart, each read in order and stopped after ``size`` rows,
        then the short lists are merged.
        """
        size = self.missing + SELF_MARGIN
        rows = []
        if self.contact_kinds:
            for book in self.books():
                matches = self._untaken(book.filter(condition_for(CONTACT)), CONTACT)
                rows += [
                    (CONTACT, row) for row in matches.order_by("sort_key", "pk")[:size]
                ]
        if (
            self.finds_correspondents
            and (condition := condition_for(CORRESPONDENT)) is not None
        ):
            matches = self._untaken(
                correspondent_book(self.user).filter(condition), CORRESPONDENT
            )
            rows += [
                (CORRESPONDENT, row)
                for row in matches.order_by("sort_key", "pk")[:size]
            ]
        if GROUP in self.kinds:
            groups = self._untaken(group_book(self.user), GROUP)
            groups = groups.filter(condition_for(GROUP)).order_by(Lower("name"), "pk")
            rows += [(GROUP, row) for row in groups[:size]]
        # Merge the lists by name; the pk only orders equal names.
        rows.sort(key=lambda item: (_sort_key(*item), str(item[1].pk)))
        self._keep(rows)

    def ranked(self):
        """Step 1: rows matching the query that the user picked lately, by rank.

        The rank is computed in SQL, so only the rows the response needs
        are loaded, however many the user ever picked.
        """
        size = self.missing + SELF_MARGIN
        interactions = models.Interaction.objects.filter(
            user=self.user,
            last_interaction_at__gte=timezone.now() - MAX_RANKED_AGE,
        )
        # A pick ranks a row higher; it never makes a row match. An empty
        # query has no filter: the "people you share with" list.
        match = self.query.anywhere() if self.query else Q()

        def ranked_rows(queryset, kind, target, *, overlays=False, weight=1.0):
            """*queryset* rows the user picked, with their rank, best first.

            The rank is the decayed score times *weight*.
            """
            field = f"{kind}_id"
            # Never loaded in Python: a sliced queryset stays lazy, and
            # Django inlines it as a subquery, IN (SELECT ... LIMIT 1000).
            recent = (
                interactions.filter(**{f"{field}__isnull": False})
                .order_by("-last_interaction_at")
                .values(field)[:MAX_RANKED]
            )
            rank = interactions.filter(**{field: target}).with_rank().values("rank")[:1]
            picked = Q(pk__in=recent)
            if overlays:
                # The user's overlay of a picked row (picks are stored on
                # the row it covers).
                picked |= Q(overlay_of_id__in=recent)
            queryset = self._untaken(queryset.filter(match), kind)
            # No Interaction row for the target gives NULL, which would reach
            # the sort below as None and fail on -None: count it as 0. Models
            # keep Interaction rows on canonical rows, so this is a backstop.
            return [
                (row.rank, kind, row)
                for row in queryset.filter(picked)
                .annotate(rank=Coalesce(Subquery(rank), Value(0.0)) * Value(weight))
                .order_by(F("rank").desc(), "pk")[:size]
            ]

        rows = []
        if self.contact_kinds:
            personal, organization = self.books()
            rows += ranked_rows(
                personal,
                CONTACT,
                Coalesce(OuterRef("overlay_of_id"), OuterRef("pk")),
                overlays=True,
            )
            rows += ranked_rows(organization, CONTACT, OuterRef("pk"))
        if self.finds_correspondents:
            rows += ranked_rows(
                correspondent_book(self.user),
                CORRESPONDENT,
                OuterRef("pk"),
                weight=settings.CORRESPONDENTS_RANK_WEIGHT,
            )
        if GROUP in self.kinds:
            rows += ranked_rows(group_book(self.user), GROUP, OuterRef("pk"))
        # Merge the lists, each already sorted by rank. sort() is
        # ascending, so the rank is negated to put the highest first; the
        # name then orders equal ranks A to Z (reverse=True would turn the
        # names around too).
        rows.sort(key=lambda item: (-item[0], _sort_key(item[1], item[2])))
        self._keep((kind, row) for _rank, kind, row in rows)

    def favorites(self):
        """Step 2: rows matching the query that the user starred.

        Stars are few: they are read first, and the step costs nothing more
        for a user who has none.
        """
        user = self.user
        # Loaded in Python on purpose (unlike step 1's subquery): an empty
        # list lets the step skip its three queries.
        starred = {
            CONTACT: list(
                models.Contact.favorited_by.through.objects.filter(
                    user_id=user.pk
                ).values_list("contact_id", flat=True)
            )
            if self.contact_kinds
            else [],
            GROUP: list(
                models.ContactGroup.favorited_by.through.objects.filter(
                    user_id=user.pk
                ).values_list("contactgroup_id", flat=True)
            )
            if GROUP in self.kinds
            else [],
        }
        if not starred[CONTACT] and not starred[GROUP]:
            return

        def condition(kind):
            if kind == CORRESPONDENT:
                return None  # a correspondent has no star
            ids = starred[kind]
            if kind == CONTACT:
                # A star on the row an overlay covers counts for the overlay.
                return self.query.anywhere() & (
                    Q(pk__in=ids) | Q(overlay_of_id__in=ids)
                )
            return self.query.anywhere() & Q(pk__in=ids)

        self._alphabetical(condition)

    def word_starts(self):
        """Step 3: everyone else where a word starts with the query.

        The only step limited to word starts: across the whole directory,
        they come before matches inside a word (step 4).
        """
        self._alphabetical(lambda kind: self.query.word_start())

    def inside_words(self):
        """Step 4: everyone else with the query inside a word.

        Only run when a word has 3+ characters (``can_match_inside``):
        below that, ``anywhere()`` is a word start and would repeat step 3.
        """
        self._alphabetical(lambda kind: self.query.anywhere())

    def run(self):
        """Run the steps until the response is full."""
        steps = [self.ranked]
        if self.query:
            steps += [self.favorites, self.word_starts]
            if self.query.can_match_inside:
                steps.append(self.inside_words)
        for step in steps:
            if self.missing <= 0:
                break  # every place is filled: later steps can't rank higher
            step()
        return self.results


def search(user, text="", *, kinds=KINDS, limit=10):
    """The contacts and groups suggested to *user* for *text*, in order.

    *kinds* are card kinds (``KINDS``). Returns ``(kind, row)`` pairs, where
    the kind is the table of the row: CONTACT, GROUP or CORRESPONDENT. Groups
    carry ``members_count``. An empty
    *text* returns only what the user interacted with, by rank: the "people
    you share with" list a share modal shows when it opens.
    """
    results = _Search(user, Query.parse(text), tuple(kinds), limit).run()
    group_ids = [row.pk for kind, row in results if kind == GROUP]
    if group_ids:
        counts = dict(
            with_members_count(
                models.ContactGroup.objects.filter(pk__in=group_ids), user
            ).values_list("pk", "members_count")
        )
        for kind, row in results:
            if kind == GROUP:
                row.members_count = counts.get(row.pk, 0)
    return results
