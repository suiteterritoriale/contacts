"""Multiprocess mode of prometheus_client, for gunicorn and the worker.

gunicorn and dramatiq run several processes. In multiprocess mode, each
process writes its metrics to files in METRICS_DIR, and the exporter adds
them up. prometheus_client selects the mode at its first import, so the
entry points call ``enable()`` before they load Django.

This module imports neither Django nor prometheus_client.
"""

import os
import tempfile
from pathlib import Path

# The application owns this directory, and removes the metric files in it.
METRICS_DIR = Path(tempfile.gettempdir()) / "contacts-prometheus"


def is_enabled() -> bool:
    """Read PROMETHEUS_METRICS_ENABLED as the settings do."""
    value = os.environ.get("PROMETHEUS_METRICS_ENABLED", "")
    return value.strip().lower() in ("yes", "y", "true", "1")


def enable() -> None:
    """Select the multiprocess mode, for this process and its children.

    The dramatiq exporter reads the same directory.
    """
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = str(METRICS_DIR)
    os.environ["dramatiq_prom_db"] = str(METRICS_DIR)


def clear() -> None:
    """Create METRICS_DIR, or remove the metric files of the previous run."""
    METRICS_DIR.mkdir(exist_ok=True)
    for path in METRICS_DIR.glob("*.db"):
        path.unlink()
