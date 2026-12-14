"""The contact a user knows under an email address.

The books are those of the search (``ContactQuerySet.personal_book`` and
``organization_book``): the cards the user sees, with their overlays in
place of the rows they cover, and no trash. An address matches a card when
the card shows it: an overlay shows the addresses it inherits, or the ones
it overrides them with.
"""

from core import models
from core.utils import fold

# How many candidates one query reads to check for an exact email match.
CANDIDATE_BATCH_SIZE = 20


def find(user: models.User, address: str | None) -> models.Contact | None:
    """The card *user* knows under the email *address*, or None.

    A card of the user's own book comes before one of the organization's.
    In a book, the oldest card comes first, then the smallest id.
    """
    address = models.normalize_email(address)
    if not address:
        return None
    for book in (
        models.Contact.objects.personal_book(user).select_related("overlay_of"),
        models.Contact.objects.organization_book(user),
    ):
        # Every address the card shows is a word of its search_text (an
        # overlay's includes what it inherits), so the trigram index finds
        # the candidates. The filter also matches a longer address
        # (bob@example.org.uk) or the address typed in another field: the
        # exact address is checked on each candidate, one batch at a time.
        candidates = book.filter(search_text__contains=f" {fold(address)}").order_by(
            "created_at", "pk"
        )
        if (contact := _first_with_address(candidates, address)) is not None:
            return contact
    return None


def _first_with_address(
    candidates: models.ContactQuerySet, address: str
) -> models.Contact | None:
    """The first of the ordered *candidates* that shows *address*, or None."""
    start = 0
    while True:
        batch = list(candidates[start : start + CANDIDATE_BATCH_SIZE])
        for contact in batch:
            if address in contact.email_values:
                return contact
        if len(batch) < CANDIDATE_BATCH_SIZE:
            return None
        start += CANDIDATE_BATCH_SIZE
