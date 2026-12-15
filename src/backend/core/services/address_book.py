"""The contact a user knows under an email address, and the user's own card.

The books are those of the search (``ContactQuerySet.personal_book`` and
``organization_book``): the cards the user sees, with their overlays in
place of the rows they cover. They have no row in the trash. But an
overlay that is not in the trash can cover a row in the trash. The lookups
of the own card skip such overlays too (see ``in_trash``). An address
matches a card when the card shows it: an overlay shows the addresses it
inherits, or the ones it overrides them with.
"""

from django.db.models import Q

from core import models
from core.enums import Scope
from core.services import user_transactions
from core.utils import fold

# Number of candidates fetched per batch during an email lookup.
CANDIDATE_BATCH_SIZE = 20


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
    personal = models.Contact.objects.personal_book(user)
    if directory_only:
        personal = personal.filter(
            overlay_of__organization_id=user.organization_id,
            overlay_of__scope=Scope.ORGANIZATION.value,
            overlay_of__owner__isnull=True,
        )
    for book in (
        personal.select_related("overlay_of"),
        models.Contact.objects.organization_book(user).select_related("overlay_of"),
    ):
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
            if skip_trashed_parents and in_trash(contact):
                continue
            if address in contact.email_values:
                return contact
    return None


def me(user: models.User) -> models.Contact | None:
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
    card = me(user)
    if card is not None and (
        not directory_only or in_directory(user, card.overlay_of or card)
    ):
        return card
    return find(
        user, user.email, directory_only=directory_only, skip_trashed_parents=True
    )


def resolve_or_create_own_card(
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


def adopt_if_missing(user: models.User, card: models.Contact) -> None:
    """Make the canonical row *card* the own card of *user* if they have none.

    A card in the trash counts as none. The change applies only if the
    stored card did not change since *user* was read.
    """
    if me(user) is not None:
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


def set_me_card(
    user: models.User, contact_id, *, unset: bool = False
) -> models.Contact | None:
    """Set or unset the contact *contact_id* as the own card of *user*.

    The contact is read under the user lock, so a share that runs at the
    same time cannot turn it into an overlay before it is stored. The card
    is stored as the canonical row. A card in the trash (see ``in_trash``)
    is not set. With *unset*, the own card is unset only when it is this
    contact. Returns the contact as read, or None when the user does not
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
        canonical_id = contact.overlay_of_id or contact.pk
        if unset:
            models.User.objects.filter(pk=user.pk, me_card_id=canonical_id).update(
                me_card=None
            )
            user.refresh_from_db(fields=["me_card"])
        elif not in_trash(contact):
            user.me_card_id = canonical_id
            user.save(update_fields=["me_card"])
    return contact
