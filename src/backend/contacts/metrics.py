"""Prometheus endpoint of the backend."""

import functools
import logging
import os
from collections.abc import Iterator
from datetime import timedelta
from itertools import batched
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
from prometheus_client.metrics import MetricWrapperBase
from prometheus_client.multiprocess import MultiProcessCollector
from redis.exceptions import RedisError

from core import models

from carddav.views import ALLOWED_METHODS as CARDDAV_METHODS

logger = logging.getLogger(__name__)

ACTIVE_PERIOD_DAYS = (1, 7, 30)

# Limits of the Redis calls (seconds) and of the SQL query (milliseconds) of a
# scrape. Without them, a Redis that does not answer, or a slow query, holds a
# gunicorn worker until its timeout.
REDIS_TIMEOUT = 1
STATEMENT_TIMEOUT = 1000


class PrometheusAfterMiddleware(middleware.PrometheusAfterMiddleware):
    """Count the requests with a known set of methods, and time each one once.

    django-prometheus counts the methods that are not in its own list
    (PROPFIND, REPORT...) as "<invalid method>". The CardDAV methods keep
    their name.
    """

    def _method(self, request: HttpRequest) -> str:
        if request.method in CARDDAV_METHODS:
            return request.method
        return super()._method(request)

    def label_metric(
        self,
        metric: MetricWrapperBase,
        request: HttpRequest,
        response: HttpResponse | None = None,
        **labels: str,
    ) -> MetricWrapperBase:
        """Return *metric* with *labels*. A method label gets the name that
        _method() gives.

        django-prometheus gives the latency histogram the method of the
        request as is, so each new method would add a series.
        """
        if "method" in labels:
            labels["method"] = self._method(request)
        return super().label_metric(metric, request, response, **labels)

    def process_exception(self, request: HttpRequest, exception: Exception) -> None:
        """Count the exception of a view.

        Django turns the exception into a response, and process_response
        records the latency of the request.
        """
        self.label_metric(
            self.metrics.exceptions_by_type, request, type=type(exception).__name__
        ).inc()
        if hasattr(request, "resolver_match"):
            name = request.resolver_match.view_name or "<unnamed view>"
            self.label_metric(self.metrics.exceptions_by_view, request, view=name).inc()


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
        # This collector reads Redis-specific queue data.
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
            "Messages in a queue: ready (they wait for a worker) or dead (rejected).",
            labels=["queue_name", "state"],
        )
        for queue, (ready, dead) in zip(
            queues, batched(counts, 2, strict=True), strict=True
        ):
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
                        for days in ACTIVE_PERIOD_DAYS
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
        for days in ACTIVE_PERIOD_DAYS:
            active.add_metric([f"{days}d"], counts[f"active_{days}"])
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
