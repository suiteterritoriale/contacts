"""Prometheus endpoint of the backend."""

import functools
import logging
import os
from collections.abc import Iterator
from datetime import timedelta
from secrets import compare_digest

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import Count, Q
from django.http import Http404, HttpRequest, HttpResponse
from django.utils import timezone

import dramatiq
import redis
from django_prometheus import middleware
from dramatiq.brokers.redis import RedisBroker
from dramatiq.common import xq_name
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    CollectorRegistry,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.multiprocess import MultiProcessCollector
from redis.exceptions import RedisError

from core import models

from carddav.views import ALLOWED_METHODS as CARDDAV_METHODS

logger = logging.getLogger(__name__)

# The label of each period of contacts_active_users, and its length in days.
ACTIVE_PERIODS = {"1d": 1, "7d": 7, "30d": 30}

# Limits of the Redis calls (seconds) and of the SQL query (milliseconds) of a
# scrape. Without them, a Redis or a database that does not answer holds a
# gunicorn worker until its timeout.
REDIS_TIMEOUT = 1
STATEMENT_TIMEOUT = 1000


class PrometheusAfterMiddleware(middleware.PrometheusAfterMiddleware):
    """Count the CardDAV requests under the name of their method.

    django-prometheus counts the methods that HTTP does not define (PROPFIND,
    REPORT...) as "<invalid method>".
    """

    def _method(self, request: HttpRequest) -> str:
        if request.method in CARDDAV_METHODS:
            return request.method
        return super()._method(request)


@functools.cache
def _redis() -> redis.Redis:
    """Return a client of the broker Redis, with short timeouts."""
    return redis.Redis.from_url(
        settings.DRAMATIQ_BROKER["OPTIONS"]["url"],
        socket_timeout=REDIS_TIMEOUT,
        socket_connect_timeout=REDIS_TIMEOUT,
    )


class QueueCollector:
    """Count the messages in the dramatiq queues at each scrape."""

    def collect(self) -> Iterator[GaugeMetricFamily]:
        """Yield the number of messages that wait for a worker, and of dead ones."""
        broker = dramatiq.get_broker()
        # The eager broker of the tests has no queue.
        if not isinstance(broker, RedisBroker):
            return
        queues = sorted(broker.get_declared_queues())
        try:
            with _redis().pipeline(transaction=False) as pipe:
                for queue in queues:
                    pipe.llen(f"{broker.namespace}:{queue}")
                    pipe.zcard(f"{broker.namespace}:{xq_name(queue)}")
                counts = pipe.execute()
        except RedisError:
            logger.warning("Could not count the queued messages.", exc_info=True)
            return
        gauge = GaugeMetricFamily(
            "dramatiq_queue_messages",
            "Messages in a queue: ready (they wait for a worker) or dead "
            "(rejected, kept for a week).",
            labels=["queue_name", "state"],
        )
        for queue, ready, dead in zip(queues, counts[::2], counts[1::2], strict=True):
            gauge.add_metric([queue, "ready"], ready)
            gauge.add_metric([queue, "dead"], dead)
        yield gauge


class UsersCollector:
    """Count the users at each scrape."""

    def collect(self) -> Iterator[GaugeMetricFamily]:
        """Yield the number of users, and of users who logged in recently."""
        now = timezone.now()
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    # SET LOCAL ends with the transaction.
                    cursor.execute(
                        "SET LOCAL statement_timeout = %s", [STATEMENT_TIMEOUT]
                    )
                counts = models.User.objects.filter(is_active=True).aggregate(
                    total=Count("pk"),
                    **{
                        f"active_{days}": Count(
                            "pk", filter=Q(last_login__gte=now - timedelta(days=days))
                        )
                        for days in ACTIVE_PERIODS.values()
                    },
                )
        except DatabaseError:
            logger.warning("Could not count the users.", exc_info=True)
            return
        yield GaugeMetricFamily(
            "contacts_users", "Active user accounts.", value=counts["total"]
        )
        active = GaugeMetricFamily(
            "contacts_active_users",
            "Users who logged in to Contacts during the period.",
            labels=["period"],
        )
        for period, days in ACTIVE_PERIODS.items():
            active.add_metric([period], counts[f"active_{days}"])
        yield active


# Collected at each scrape, in one process.
_COLLECTORS = CollectorRegistry()
_COLLECTORS.register(QueueCollector())
_COLLECTORS.register(UsersCollector())


def metrics(request: HttpRequest) -> HttpResponse:
    """Return the metrics of the web processes, the queues and the users.

    The scraper sends ``Authorization: Bearer <PROMETHEUS_API_KEY>``.
    """
    if not settings.ENABLE_PROMETHEUS:
        raise Http404
    key = settings.PROMETHEUS_API_KEY
    given = request.headers.get("Authorization", "")
    if not key or not compare_digest(given.encode(), f"Bearer {key}".encode()):
        return HttpResponse("Unauthorized", status=401)

    if "PROMETHEUS_MULTIPROC_DIR" in os.environ:
        registry = CollectorRegistry()
        MultiProcessCollector(registry)
    else:
        registry = REGISTRY
    output = generate_latest(registry) + generate_latest(_COLLECTORS)
    return HttpResponse(output, content_type=CONTENT_TYPE_LATEST)
