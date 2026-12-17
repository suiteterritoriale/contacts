"""Periodic task scheduler in a dramatiq fork process.

By default, each worker starts a scheduler. The schedulers try to get one
Redis lock. The holder sends the tasks that ``@cron`` declares.

dramatiq does not restart the scheduler process when it stops. Thus the
scheduler tries again after a Redis error, until the process gets a signal.
"""

import functools
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from typing import Any, NoReturn

from django.utils import timezone

import dramatiq
import redis
from apscheduler.schedulers.background import BackgroundScheduler
from dramatiq_crontab import scheduler as registry
from dramatiq_crontab.conf import get_settings
from redis.exceptions import LockError, RedisError
from redis.lock import Lock

logger = logging.getLogger(__name__)

# The prefix keeps this lock apart from the lock of another Suite app that uses
# the same Redis.
LOCK_NAME = "contacts:dramatiq-scheduler"

# How late in seconds the scheduler can send a task. APScheduler skips a run
# that is later than this, and the next run of a daily job is one day later.
# The worker can run the task later still, when the queue is busy.
MISFIRE_GRACE_TIME = 5 * 60

# Limit in seconds of each Redis connection and socket wait. A renewal can
# still take longer than the lock TTL. Thus the scheduler also checks a local
# lease before it sends a task.
REDIS_TIMEOUT = 2


class Lease:
    """Local time limit to send tasks, after the worker gets or renews the lock.

    The lease starts when the worker sends the Redis request, not when Redis
    answers. Thus the wait for the answer counts against the lease. The lease
    does not prove that this worker holds the lock: Redis can lose the lock
    before its TTL ends, for example after a restart.
    """

    def __init__(self, ttl: float) -> None:
        self.ttl = ttl
        self._deadline = 0.0

    def confirm(self, since: float) -> None:
        """Extend the lease to ``ttl`` seconds after the ``since`` monotonic time."""
        self._deadline = since + self.ttl

    def end(self) -> None:
        """End the lease."""
        self._deadline = 0.0

    @property
    def held(self) -> bool:
        """True while the lease is valid."""
        return time.monotonic() < self._deadline


def _when_held(func: Callable[..., Any], lease: Lease) -> Callable[..., Any]:
    """Wrap ``func`` so that it skips a run when ``lease`` has ended.

    The check occurs before the run. The lease can end while ``func`` runs.
    A Redis call can hang until the lock expires. Another worker then takes the
    lock, but the scheduler thread of this worker continues to run the jobs.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if not lease.held:
            logger.warning("The scheduler lease expired: skip this run.")
            return None
        return func(*args, **kwargs)

    return wrapper


def _build_scheduler(lease: Lease | None = None) -> BackgroundScheduler:
    """Return a paused scheduler with the ``@cron`` jobs.

    The ``@cron`` decorators add the jobs to the scheduler of dramatiq-crontab,
    which never starts. This function copies the jobs to a scheduler that can
    pause and resume when the lock changes hands. With a ``lease``, the
    scheduler checks the lease before it sends each task.
    """
    sched = BackgroundScheduler(timezone=timezone.get_default_timezone())
    for job in registry.get_jobs():
        sched.add_job(
            _when_held(job.func, lease) if lease else job.func,
            trigger=job.trigger,
            args=job.args,
            kwargs=job.kwargs,
            id=job.id,
            name=job.name,
            misfire_grace_time=MISFIRE_GRACE_TIME,
        )
    sched.start(paused=True)
    return sched


def _make_lock(url: str, ttl: float) -> Lock:
    """Return the scheduler lock, on a Redis client with bounded timeouts."""
    client = redis.Redis.from_url(
        url, socket_timeout=REDIS_TIMEOUT, socket_connect_timeout=REDIS_TIMEOUT
    )
    return client.lock(LOCK_NAME, timeout=ttl, thread_local=False)


def _set_broker_timeouts() -> None:
    """Set the socket timeouts of the broker client in this process.

    Without a timeout, a send to a Redis that does not answer waits for ever.
    APScheduler then skips the next runs of this job. The scheduler process
    has its own copy of the connection pool, so the worker processes keep
    their settings.
    """
    client = getattr(dramatiq.get_broker(), "client", None)
    if client is None:
        return
    client.connection_pool.connection_kwargs.update(
        socket_timeout=REDIS_TIMEOUT, socket_connect_timeout=REDIS_TIMEOUT
    )


def _resume(sched: BackgroundScheduler) -> None:
    """Resume the scheduler, without the runs of the past.

    APScheduler sends a late run when it is in the misfire grace time. The
    previous holder of the lock possibly sent this run already.
    """
    now = datetime.now(sched.timezone)
    for job in sched.get_jobs():
        job.modify(next_run_time=job.trigger.get_next_fire_time(None, now))
    sched.resume()


def _hold(lock: Lock, sched: BackgroundScheduler, lease: Lease, refresh: float) -> None:
    """Run the scheduler and renew the lock, until this worker loses the lock."""
    logger.info("This worker holds the scheduler lock.")
    try:
        _resume(sched)
        while True:
            time.sleep(refresh)
            since = time.monotonic()
            lock.extend(lease.ttl, replace_ttl=True)
            lease.confirm(since)
    except LockError:
        # extend() raises LockError when the lock has another owner, for
        # example after its TTL expired during a Redis outage.
        logger.warning("This worker lost the scheduler lock.")
    except RedisError:
        # The worker cannot know if it still holds the lock: it stops
        # scheduling to be safe.
        logger.exception("Cannot reach Redis to extend the scheduler lock.")
    finally:
        lease.end()
        sched.pause()
        with suppress(RedisError):
            lock.release()


def _run_without_lock(refresh: float) -> NoReturn:
    """Run the scheduler with no lock.

    This occurs when no Redis URL is set. Then each worker sends the tasks.
    """
    logger.warning(
        "No Redis URL for the scheduler lock. Run one worker only, "
        "or the periodic tasks run more than once."
    )
    sched = _build_scheduler()
    try:
        sched.resume()
        while True:
            time.sleep(refresh)
    finally:
        sched.shutdown(wait=False)


def run_scheduler() -> NoReturn:
    """Get the scheduler lock and send the periodic tasks while it is held.

    On SIGTERM, dramatiq raises ``SystemExit`` in this process. The ``finally``
    blocks then try to release the lock. They ignore a Redis error.
    """
    _set_broker_timeouts()
    conf = get_settings()
    refresh = conf.LOCK_REFRESH_INTERVAL  # pylint: disable=no-member
    ttl = conf.LOCK_TIMEOUT  # pylint: disable=no-member

    if not conf.REDIS_URL:  # pylint: disable=no-member
        _run_without_lock(refresh)

    lease = Lease(ttl)
    lock = _make_lock(conf.REDIS_URL, ttl)  # pylint: disable=no-member
    sched = _build_scheduler(lease)
    logger.info("Scheduler ready with %d job(s).", len(sched.get_jobs()))

    try:
        while True:
            since = time.monotonic()
            try:
                acquired = lock.acquire(blocking=False)
            except RedisError:
                logger.exception("Cannot reach Redis to get the scheduler lock.")
                acquired = False
            if not acquired:
                time.sleep(refresh)
                continue
            lease.confirm(since)
            _hold(lock, sched, lease, refresh)
    finally:
        sched.shutdown(wait=False)
