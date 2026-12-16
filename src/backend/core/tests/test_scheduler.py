"""Tests for the periodic task schedule."""

import time
from datetime import datetime, timedelta
from typing import Any, NoReturn
from unittest import mock

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from dramatiq_crontab import scheduler as registry
from dramatiq_crontab.conf import get_settings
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
def test_purges_run_daily(name: str, crontab: str) -> None:
    """The scheduler sends each purge once a day."""
    jobs = {job.name: job for job in registry.get_jobs()}

    expected = CronTrigger.from_crontab(crontab, timezone=jobs[name].trigger.timezone)
    assert str(jobs[name].trigger) == str(expected)


@pytest.mark.parametrize(
    ("task", "command"),
    [
        (core.tasks.purge_trashed_contacts_task, "purge_trashed_contacts"),
        (carddav.tasks.purge_carddav_changes_task, "purge_carddav_changes"),
        (core.tasks.purge_dramatiq_tasks_task, "purge_dramatiq_tasks"),
    ],
)
def test_purge_task_runs_its_command(task: Any, command: str) -> None:
    """Each purge task runs the management command of the same name."""
    with mock.patch(f"{task.fn.__module__}.call_command") as call_command:
        task.fn()

    call_command.assert_called_once_with(command)


def test_a_late_run_still_starts() -> None:
    """A job that starts some minutes late still runs."""
    sched = scheduler._build_scheduler()
    try:
        assert sched.get_jobs()
        for job in sched.get_jobs():
            assert job.misfire_grace_time == scheduler.MISFIRE_GRACE_TIME
    finally:
        sched.shutdown(wait=False)


def test_resume_skips_a_run_of_the_past() -> None:
    """A new holder of the lock does not send a run that is already late."""
    sched = scheduler._build_scheduler()
    try:
        now = datetime.now(sched.timezone)
        for job in sched.get_jobs():
            job.modify(next_run_time=now - timedelta(milliseconds=500))

        scheduler._resume(sched)

        assert sched.get_jobs()
        for job in sched.get_jobs():
            assert job.next_run_time > now
    finally:
        sched.shutdown(wait=False)


def test_no_task_is_sent_after_the_lease_expires() -> None:
    """A stalled renewal does not let the scheduler send after the lease.

    Another worker can take the lock when its TTL expires. The stalled worker
    must not send tasks from that time on.
    """
    ttl = 0.3
    sent = []
    lease = scheduler.Lease()
    sched = BackgroundScheduler()
    sched.add_job(
        scheduler._when_held(lambda: sent.append(time.monotonic()), lease),
        IntervalTrigger(seconds=0.02),
    )
    sched.start(paused=True)
    try:
        since = time.monotonic()
        lease.confirm(since, ttl)
        scheduler._hold(StalledLock(stall=1.0), sched, lease, refresh=0.1, ttl=ttl)
        stopped = time.monotonic()
    finally:
        sched.shutdown(wait=False)

    assert stopped - since > 1.0
    assert sent
    assert max(sent) < since + ttl


def test_lock_client_has_bounded_timeouts() -> None:
    """A Redis call of the lock cannot hang longer than REDIS_TIMEOUT."""
    lock = scheduler._make_lock("redis://redis:6379/0", ttl=10)

    options = lock.redis.connection_pool.connection_kwargs
    assert options["socket_timeout"] == scheduler.REDIS_TIMEOUT
    assert options["socket_connect_timeout"] == scheduler.REDIS_TIMEOUT


def test_renewal_ends_before_the_lock_expires() -> None:
    """A renewal that times out ends before the lock expires in Redis."""
    conf = get_settings()

    assert conf.LOCK_REFRESH_INTERVAL + scheduler.REDIS_TIMEOUT < conf.LOCK_TIMEOUT
