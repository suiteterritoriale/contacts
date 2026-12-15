"""The contact a user knows under an email address.

The books are those of the search (``ContactQuerySet.personal_book`` and
``organization_book``): the cards the user sees, with their overlays in
place of the rows they cover, and no trash. An address matches a card when
the card shows it: an overlay shows the addresses it inherits, or the ones
it overrides them with.
"""

from core import models
from core.enums import Scope
from core.utils import fold

# Number of candidates fetched per batch during an email lookup.
CANDIDATE_BATCH_SIZE = 20


def find(
    user: models.User, address: str | None, *, directory_only: bool = False
) -> models.Contact | None:
    """The card *user* knows under the email *address*, or None.

    A card of the user's own book comes before one of the organization's.
    In a book, the oldest card comes first, then the smallest id. With
    *directory_only*, the own book gives only the overlays of directory
    cards.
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
        models.Contact.objects.organization_book(user),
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
            if address in contact.email_values:
                return contact
    return None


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

    It is the card the user knows under their email address (see
    ``find``). With *directory_only*, only a card of the organization
    directory fits.
    """
    return find(user, user.email, directory_only=directory_only)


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
