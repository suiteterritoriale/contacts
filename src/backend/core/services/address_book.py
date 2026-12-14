"""The contact a user knows under an email address.

The books are those of the search (``ContactQuerySet.personal_book`` and
``organization_book``): the cards the user sees, with their overlays in
place of the rows they cover, and no trash. An address matches a card when
the card shows it: an overlay shows the addresses it inherits, or the ones
it overrides them with.
"""

from core import models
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
        personal = personal.filter(overlay_of__isnull=False)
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
