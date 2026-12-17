"""Management command purging the contacts corbeille.

Permanently deletes contacts that have been in the trash for more than
``TRASHBIN_CUTOFF_DAYS`` days.
"""

from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import Contact, User

# Each batch commits alone. A purge that stops keeps the batches it
# committed, and the next run goes on.
_BATCH_SIZE = 500


@transaction.atomic
def _purge_batch(cutoff: datetime) -> int | None:
    """Delete up to _BATCH_SIZE contacts trashed before *cutoff*.

    Return None when no expired contact is left. Return 0 when other
    transactions restored or deleted all the contacts of the batch before
    the lock. Other expired contacts can then still be left.

    The locked read checks ``deleted_at`` again, so the purge keeps a
    contact that a user restored.
    """
    expired = Contact.objects.filter(deleted_at__lt=cutoff)
    ids = list(expired.order_by("pk").values_list("pk", flat=True)[:_BATCH_SIZE])
    if not ids:
        return None
    # Users before contacts, the lock order of the permanent delete.
    User.objects.lock_with_me_card(ids)
    locked = list(
        expired.filter(pk__in=ids)
        .select_for_update()
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    Contact.objects.filter(pk__in=locked).delete()
    return len(locked)


class Command(BaseCommand):
    """Hard-delete contacts trashed longer than the retention policy."""

    help = "Permanently delete contacts trashed for more than TRASHBIN_CUTOFF_DAYS."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the purge."""
        cutoff = timezone.now() - timedelta(days=int(settings.TRASHBIN_CUTOFF_DAYS))
        purged = 0
        while (deleted := _purge_batch(cutoff)) is not None:
            purged += deleted
        self.stdout.write(self.style.SUCCESS(f"Purged {purged} contact(s)."))
