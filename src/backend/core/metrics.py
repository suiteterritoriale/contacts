"""Prometheus counters of the application.

Each process counts. The ``/api/<version>/prometheus/metrics`` endpoint
exposes the counts of the web processes, and the dramatiq exporter those of
the worker processes.
"""

import logging

from django.conf import settings

from prometheus_client import Counter

logger = logging.getLogger(__name__)

EXTERNAL_API_REQUESTS = Counter(
    "contacts_external_api_requests_total",
    "Answers of the external API views, by client application, endpoint and status.",
    ["client", "endpoint", "status"],
)

IMPORTS = Counter(
    "contacts_imports_total",
    "Contact file imports, by file format and result.",
    ["format", "result"],
)


def count(counter: Counter, **labels: object) -> None:
    """Add one to *counter*, when ENABLE_PROMETHEUS is set.

    A failure only logs a warning: a count never changes the result of the
    operation that it counts.
    """
    if not settings.ENABLE_PROMETHEUS:
        return
    try:
        counter.labels(**labels).inc()
    except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        logger.warning("Could not update a metric.", exc_info=True)
