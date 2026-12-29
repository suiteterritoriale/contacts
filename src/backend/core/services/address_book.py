"""The contact a user knows under an email address, and the user's own card.

The books are those of the search (``ContactQuerySet.personal_book`` and
``organization_book``): the cards the user sees, with their overlays in
place of the rows they cover. They have no row in the trash. But an
overlay that is not in the trash can cover a row in the trash. The lookups
of the own card skip such overlays too (see ``in_trash``). An address
matches a card when the card shows it: an overlay shows the addresses it
inherits, or the ones it overrides them with.
"""

from collections.abc import Iterable, Sequence
from itertools import batched

from django.db.models import Q

from core import models
from core.enums import Scope
from core.services import user_transactions
from core.utils import fold

# Number of candidates fetched per batch during an email lookup.
CANDIDATE_BATCH_SIZE = 20

# Number of addresses looked up per query.
ADDRESS_BATCH_SIZE = 100


def find(
    user: models.User,
    address: str | None,
    *,
    directory_only: bool = False,
    skip_trashed_parents: bool = False,
) -> models.Contact | None:
    """The card *user* knows under the email *address*, or None.

    A card of the user's own book comes before one of the organization's.
    In a book, the oldest card comes first, then the smallest id. With
    *directory_only*, the own book gives only the overlays of directory
    cards. With *skip_trashed_parents*, an overlay of a card in the trash
    does not match, and the search goes on.
    """
    address = models.normalize_email(address)
    if not address:
        return None
    books = _books(
        user, directory_only=directory_only, skip_trashed_parents=skip_trashed_parents
    )
    for book in books:
        # Every address the card shows is a word of its search_text (an
        # overlay's includes what it inherits), so the trigram index finds
        # the candidates. The filter also matches a longer address
        # (bob@example.org.uk) or the address typed in another field: the
        # exact address is checked on each candidate. The iterator reads
        # the candidates in batches and stops at the first match.
        candidates = book.filter(search_text__contains=f" {fold(address)}").order_by(
            "created_at", "pk"
        )
        for contact in candidates.iterator(chunk_size=CANDIDATE_BATCH_SIZE):
            if address in contact.email_values:
                return contact
    return None


def _books(
    user: models.User, *, directory_only: bool, skip_trashed_parents: bool
) -> tuple[models.ContactQuerySet, models.ContactQuerySet]:
    """The two books of ``find``, in the order it reads them."""
    personal = models.Contact.objects.personal_book(user)
    if directory_only:
        personal = personal.filter(
            overlay_of__organization_id=user.organization_id,
            overlay_of__scope=Scope.ORGANIZATION.value,
            overlay_of__owner__isnull=True,
        )
    organization = models.Contact.objects.organization_book(user)
    if skip_trashed_parents:
        personal = personal.exclude(overlay_of__deleted_at__isnull=False)
        organization = organization.exclude(overlay_of__deleted_at__isnull=False)
    return personal.select_related("overlay_of"), organization


def find_many(
    user: models.User, addresses: Iterable[str], *, directory_only: bool = False
) -> dict[str, models.Contact]:
    """The cards *user* knows under *addresses*, by normalized address.

    Each address gives the card of ``find`` with ``skip_trashed_parents``.
    An address without a card is left out. The photo of the cards is not
    loaded.
    """
    missing = {models.normalize_email(address) for address in addresses} - {""}
    found: dict[str, models.Contact] = {}
    books = _books(user, directory_only=directory_only, skip_trashed_parents=True)
    for book in books:
        for batch in batched(
            sorted(missing - found.keys()), ADDRESS_BATCH_SIZE, strict=False
        ):
            words = [
                ("search_text__contains", f" {fold(address)}") for address in batch
            ]
            candidates = (
                book.filter(Q(*words, _connector=Q.OR))
                .defer("photo", "overlay_of__photo")
                .order_by("created_at", "pk")
            )
            # A candidate can also show an address of another batch. That
            # batch reads all the cards with it, the oldest first.
            for contact in candidates:
                for address in set(batch).intersection(contact.email_values):
                    found.setdefault(address, contact)
    return found


def me_card(user: models.User) -> models.Contact | None:
    """The card that *user* set as their own card, as the user sees it, or None.

    The user sees their overlay of the card, if they have one. A card in
    the trash (see ``in_trash``) gives None.
    """
    if user.me_card_id is None:
        return None
    card = (
        models.Contact.objects.visible_to(user)
        .filter(Q(pk=user.me_card_id) | Q(overlay_of_id=user.me_card_id, owner=user))
        .effective(user)
        .select_related("overlay_of")
        .first()
    )
    if card is None or in_trash(card):
        return None
    return card


def in_directory(user: models.User, contact: models.Contact) -> bool:
    """Whether *contact* is a row of the organization directory of *user*."""
    return (
        contact.organization_id == user.organization_id
        and contact.scope == Scope.ORGANIZATION.value
        and contact.owner_id is None
    )


def add_me_candidate(
    user: models.User, *, directory_only: bool = False
) -> models.Contact | None:
    """The card that stands for *user*, as the user sees it, or None.

    The card the user set as their own card comes first. Then comes the
    card the user knows under their email address (see ``find``). With
    *directory_only*, only a card of the organization directory fits. A
    card in the trash (see ``in_trash``) does not fit.
    """
    card = me_card(user)
    if card is not None and (
        not directory_only or in_directory(user, card.overlay_of or card)
    ):
        return card
    return find(
        user, user.email, directory_only=directory_only, skip_trashed_parents=True
    )


def resolve_or_create_me_card(
    user: models.User, *, directory_only: bool = False
) -> models.Contact | None:
    """The canonical row of the card that stands for *user*, or None.

    It is the row of ``add_me_candidate``. Without a candidate, a personal
    card is created from the account. No card is created with
    *directory_only*, or when the account has no email address.
    """
    card = add_me_candidate(user, directory_only=directory_only)
    if card is not None:
        return card.overlay_of or card
    if directory_only or not user.email:
        return None
    return models.Contact.objects.create(
        owner=user,
        organization_id=user.organization_id,
        scope=Scope.PERSONAL,
        full_name=user.full_name or "",
        emails=[{"type": "", "value": user.email}],
        created_by=user,
        updated_by=user,
    )


def resolve_or_create(
    user: models.User,
    people: Sequence[tuple[str, str]],
    *,
    directory_only: bool = False,
) -> list[tuple[models.Contact | None, bool]]:
    """The card *user* knows for each of *people*, and if it is new.

    *people* are pairs of an email address and a name. Without a card with
    the address, a personal card is created. Its name is the one given, else
    the name of the correspondent of *user* with this address. The user's
    own address gives the card that stands for them, which becomes their own
    card if they have none. A blank address always creates a card. With
    *directory_only*, only a card of the organization directory fits, and no
    card is created. Call it under the lock of *user* (see
    ``user_transactions``).
    """
    own_address = models.normalize_email(user.email)
    cards = find_many(
        user, [address for address, _ in people], directory_only=directory_only
    )
    names = {}
    if not directory_only:
        names = dict(
            models.Correspondent.objects.filter(
                user=user,
                kind=models.CorrespondentKind.EMAIL,
                value__in={models.normalize_email(address) for address, _ in people}
                - cards.keys(),
            ).values_list("value", "name")
        )
    results: list[tuple[models.Contact | None, bool]] = []
    for address, name in people:
        key = models.normalize_email(address)
        if key and key == own_address:
            results.append(_resolve_or_create_own(user, directory_only=directory_only))
            continue
        created = key not in cards and not directory_only
        card = cards.get(key)
        if created:
            card = models.Contact.objects.create(
                owner=user,
                organization_id=user.organization_id,
                scope=Scope.PERSONAL,
                full_name=name.strip() or names.get(key, ""),
                emails=[{"type": "", "value": address.strip()}] if key else [],
                created_by=user,
                updated_by=user,
            )
            if key:
                cards[key] = card
        results.append((card, created))
    return results


def _resolve_or_create_own(
    user: models.User, *, directory_only: bool
) -> tuple[models.Contact | None, bool]:
    """The card that stands for *user*, and if it is new. They adopt it."""
    user.refresh_from_db(fields=["me_card"])
    known = add_me_candidate(user, directory_only=directory_only)
    card = known or resolve_or_create_me_card(user, directory_only=directory_only)
    if card is not None:
        adopt_if_missing(user, card.overlay_of or card)
    return card, known is None and card is not None


def adopt_if_missing(user: models.User, card: models.Contact) -> None:
    """Make the canonical row *card* the own card of *user* if they have none.

    A card in the trash counts as none. The change applies only if the
    stored card did not change since *user* was read.
    """
    if me_card(user) is not None:
        return
    models.User.objects.filter(pk=user.pk, me_card_id=user.me_card_id).update(
        me_card=card
    )
    user.me_card = card


def in_trash(contact: models.Contact) -> bool:
    """Whether *contact*, or the row it overlays, is in the trash."""
    return contact.deleted_at is not None or (
        contact.overlay_of is not None and contact.overlay_of.deleted_at is not None
    )


def set_me_card(user: models.User, contact_id) -> models.Contact | None:
    """Set the contact *contact_id* as the own card of *user*.

    The contact is read under the user lock, so a share that runs at the
    same time cannot turn it into an overlay before it is stored. The card
    is stored as the canonical row. A card in the trash (see ``in_trash``)
    is not set. Returns the contact as read, or None when the user does not
    see it.
    """
    with user_transactions.serialize_for_user(user):
        contact = (
            models.Contact.objects.visible_to(user)
            .select_related("overlay_of")
            .filter(pk=contact_id)
            .first()
        )
        if contact is None:
            return None
        if not in_trash(contact):
            user.me_card_id = contact.overlay_of_id or contact.pk
            user.save(update_fields=["me_card"])
    return contact
