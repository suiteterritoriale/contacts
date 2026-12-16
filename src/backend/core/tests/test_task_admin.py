"""Tests for the task history of the Django admin and its purge."""

# pylint: disable=missing-function-docstring

from datetime import timedelta

from django.core.management import CommandError, call_command
from django.utils import timezone

import pytest
from django_dramatiq.models import Task
from dramatiq import Message

from contacts import health
from contacts.settings import Base
from contacts.task_admin import TaskAdminMiddleware

pytestmark = pytest.mark.django_db


def run_hooks(actor_name: str) -> Message:
    message = Message(
        queue_name="default", actor_name=actor_name, args=(), kwargs={}, options={}
    )
    middleware = TaskAdminMiddleware()
    middleware.after_enqueue(None, message, None)
    middleware.before_process_message(None, message)
    middleware.after_process_message(None, message, result="pong")
    middleware.after_skip_message(None, message)
    return message


def test_settings_use_the_task_admin_middleware():
    middleware = Base.DRAMATIQ_BROKER["MIDDLEWARE"]
    assert "contacts.task_admin.TaskAdminMiddleware" in middleware
    assert "django_dramatiq.middleware.AdminMiddleware" not in middleware


def test_ping_writes_no_task():
    run_hooks(health.ping.actor_name)

    assert not Task.tasks.exists()


def test_other_actor_writes_a_task():
    message = run_hooks("import_contacts_task")

    task = Task.tasks.get(id=message.message_id)
    assert task.actor_name == "import_contacts_task"
    assert task.status == Task.STATUS_SKIPPED


def test_purge_deletes_the_tasks_older_than_the_age():
    old = Task.tasks.create_or_update_from_message(
        Message(queue_name="default", actor_name="a", args=(), kwargs={}, options={})
    )
    recent = Task.tasks.create_or_update_from_message(
        Message(queue_name="default", actor_name="b", args=(), kwargs={}, options={})
    )
    Task.tasks.filter(id=old.id).update(created_at=timezone.now() - timedelta(days=8))
    Task.tasks.filter(id=recent.id).update(
        created_at=timezone.now() - timedelta(days=6)
    )

    call_command("purge_dramatiq_tasks", days=7)

    assert [str(pk) for pk in Task.tasks.values_list("id", flat=True)] == [recent.id]


def test_purge_keeps_30_days_by_default():
    task = Task.tasks.create_or_update_from_message(
        Message(queue_name="default", actor_name="a", args=(), kwargs={}, options={})
    )
    Task.tasks.filter(id=task.id).update(created_at=timezone.now() - timedelta(days=29))

    call_command("purge_dramatiq_tasks")

    assert Task.tasks.exists()


def test_purge_with_0_days_deletes_all_the_tasks():
    Task.tasks.create_or_update_from_message(
        Message(queue_name="default", actor_name="a", args=(), kwargs={}, options={})
    )

    call_command("purge_dramatiq_tasks", days=0)

    assert not Task.tasks.exists()


def test_purge_refuses_a_negative_age():
    Task.tasks.create_or_update_from_message(
        Message(queue_name="default", actor_name="a", args=(), kwargs={}, options={})
    )

    with pytest.raises(CommandError, match="--days"):
        call_command("purge_dramatiq_tasks", days=-1)

    assert Task.tasks.exists()
