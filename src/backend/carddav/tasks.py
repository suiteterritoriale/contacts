"""Background tasks for the CardDAV application."""

from django.core.management import call_command

from core.task_utils import register_task

from contacts.scheduler import cron


@cron("30 3 * * *")
@register_task(queue="default", store_results=False)
def purge_carddav_changes_task() -> None:
    """Delete the old tombstones of the CardDAV change journal."""
    call_command("purge_carddav_changes")
