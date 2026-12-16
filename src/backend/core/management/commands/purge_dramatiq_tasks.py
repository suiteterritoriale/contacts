"""Management command purging the task history of the Django admin.

Deletes the ``django_dramatiq`` task rows created more than ``--days`` days
ago (default 30). Nothing else deletes these rows. The worker runs it each
day.
"""

from argparse import ArgumentParser
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from django_dramatiq.models import Task

SECONDS_PER_DAY = 24 * 60 * 60


class Command(BaseCommand):
    """Delete old django_dramatiq task rows."""

    help = "Delete the django_dramatiq task rows older than --days days."

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add the age option."""
        parser.add_argument(
            "--days",
            type=int,
            default=30,
            help="Delete the rows created more than this number of days ago.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the purge."""
        days = options["days"]
        if days < 0:
            raise CommandError("--days must be 0 or more.")
        Task.tasks.delete_old_tasks(days * SECONDS_PER_DAY)
        self.stdout.write(
            self.style.SUCCESS(f"Purged the tasks older than {days} day(s).")
        )
