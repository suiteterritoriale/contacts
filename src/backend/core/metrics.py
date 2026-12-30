"""Increment of the Prometheus counters of the application."""

import logging

from django.conf import settings

from prometheus_client import Counter

logger = logging.getLogger(__name__)


def count(counter: Counter, **labels: object) -> None:
    """Increment *counter* when the metrics are enabled.

    Log a failure, so that it cannot interrupt the operation that it counts.
    """
    if not settings.PROMETHEUS_METRICS_ENABLED:
        return
    try:
        counter.labels(**labels).inc()
    except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        logger.warning("Could not update a metric.", exc_info=True)
