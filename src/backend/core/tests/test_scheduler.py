"""Tests for the periodic task schedule."""

import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, NoReturn
from unittest import mock

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from dramatiq.brokers.redis import RedisBroker
from redis.exceptions import TimeoutError as RedisTimeoutError

import core.tasks

import carddav.tasks
from contacts import scheduler

# pylint: disable=protected-access,no-member


class StalledLock:
    """Lock whose renewal hangs, then fails like a Redis read timeout."""

    def __init__(self, stall: float) -> None:
        self.stall = stall

    def extend(self, *_args: object, **_kwargs: object) -> NoReturn:
        """Hang, then fail."""
        time.sleep(self.stall)
        raise RedisTimeoutError("Timeout reading from socket")

    def release(self) -> None:
        """Release nothing."""


@pytest.mark.parametrize(
    ("name", "crontab"),
    [
        ("purge_trashed_contacts_task", "0 3 * * *"),
        ("purge_carddav_changes_task", "30 3 * * *"),
        ("purge_dramatiq_tasks_task", "0 4 * * *"),
    ],
)
def test_purge_schedule(name: str, crontab: str) -> None:
    """Each purge has the expected daily cron schedule, in UTC."""
    (trigger,) = (
        trigger for trigger, actor in scheduler._JOBS if actor.actor_name == name
    )

    assert str(trigger.timezone) == "UTC"
    assert str(trigger) == str(CronTrigger.from_crontab(crontab))


@pytest.mark.parametrize(
    "schedule", ["0 3 * * 1", "0 3 * * Mon-5", "0 3 * *", "", "  ", "0 3 * * * *"]
)
def test_cron_rejects_a_bad_schedule(schedule: str) -> None:
    """A bad schedule or a day of week as a number fails when the module loads."""
    with pytest.raises(ValueError):
        scheduler.cron(schedule)


def test_cron_accepts_a_day_name() -> None:
    """The day of week can be a name."""
    trigger = CronTrigger.from_crontab("0 3 * * Mon")
    actor = mock.Mock(actor_name="weekly_task", fn=lambda: None)
    with mock.patch.object(scheduler, "_JOBS", []) as jobs:
        assert scheduler.cron("0 3 * * Mon")(actor) is actor

    ((registered, registered_actor),) = jobs
    assert str(registered) == str(trigger)
    assert registered_actor is actor


def test_cron_rejects_a_second_schedule() -> None:
    """An actor can have one schedule only."""
    actor = mock.Mock(actor_name="daily_task", fn=lambda: None)
    with mock.patch.object(scheduler, "_JOBS", []) as jobs:
        scheduler.cron("0 3 * * *")(actor)
        with pytest.raises(ValueError):
            scheduler.cron("0 4 * * *")(actor)

    assert len(jobs) == 1


@pytest.mark.parametrize(
    ("task", "command"),
    [
        (core.tasks.purge_trashed_contacts_task, "purge_trashed_contacts"),
        (carddav.tasks.purge_carddav_changes_task, "purge_carddav_changes"),
        (core.tasks.purge_dramatiq_tasks_task, "purge_dramatiq_tasks"),
    ],
)
def test_purge_task_calls_its_command(task: Any, command: str) -> None:
    """Each purge task calls its management command."""
    with mock.patch(f"{task.fn.__module__}.call_command") as call_command:
        task.fn()

    call_command.assert_called_once_with(command)


@pytest.fixture(name="paused_scheduler")
def fixture_paused_scheduler() -> Iterator[BackgroundScheduler]:
    """A paused scheduler with the cron jobs."""
    sched = scheduler._build_scheduler()
    try:
        yield sched
    finally:
        sched.shutdown(wait=False)


def test_misfire_grace_time(paused_scheduler: BackgroundScheduler) -> None:
    """The scheduler can send each task up to 5 minutes late."""
    jobs = paused_scheduler.get_jobs()

    assert jobs
    assert all(job.misfire_grace_time == 300 for job in jobs)


def test_resume_skips_a_run_of_the_past(
    paused_scheduler: BackgroundScheduler,
) -> None:
    """A new holder of the lock does not send a run that is already late."""
    now = datetime.now(paused_scheduler.timezone)
    for job in paused_scheduler.get_jobs():
        job.modify(next_run_time=now - timedelta(milliseconds=500))

    scheduler._resume(paused_scheduler)

    assert paused_scheduler.get_jobs()
    for job in paused_scheduler.get_jobs():
        assert job.next_run_time > now


def test_no_task_is_sent_after_the_lease_expires() -> None:
    """A stalled renewal does not let the scheduler send after the lease.

    Another worker can take the lock when its TTL expires. The stalled worker
    must not send tasks from that time on.
    """
    ttl = 0.3
    sent = []
    lease = scheduler._Lease(ttl)
    sched = BackgroundScheduler()
    sched.add_job(
        scheduler._when_held(lambda: sent.append(time.monotonic()), lease),
        IntervalTrigger(seconds=0.02),
    )
    sched.start(paused=True)
    try:
        since = time.monotonic()
        lease.start(since)
        scheduler._hold(StalledLock(stall=1.0), sched, lease, refresh=0.1)
        stopped = time.monotonic()
    finally:
        sched.shutdown(wait=False)

    assert stopped - since > 1.0
    assert sent
    assert max(sent) < since + ttl


def test_lock_client_sets_socket_timeouts() -> None:
    """The Redis client of the lock sets its connection and socket timeouts."""
    lock = scheduler._make_lock("redis://redis:6379/0", ttl=10)

    options = lock.redis.connection_pool.connection_kwargs
    assert options["socket_timeout"] == scheduler._REDIS_TIMEOUT
    assert options["socket_connect_timeout"] == scheduler._REDIS_TIMEOUT


def test_broker_client_gets_socket_timeouts() -> None:
    """The scheduler sets the socket timeouts of the broker client."""
    broker = RedisBroker(url="redis://redis:6379/0")
    with mock.patch("dramatiq.get_broker", return_value=broker):
        scheduler._set_broker_timeouts()

    options = broker.client.connection_pool.connection_kwargs
    assert options["socket_timeout"] == scheduler._REDIS_TIMEOUT
    assert options["socket_connect_timeout"] == scheduler._REDIS_TIMEOUT


def test_refresh_interval_leaves_room_for_socket_timeout() -> None:
    """The refresh interval and one socket timeout are less than the lock TTL."""
    assert (
        scheduler._LOCK_REFRESH_INTERVAL + scheduler._REDIS_TIMEOUT
        < scheduler._LOCK_TIMEOUT
    )
