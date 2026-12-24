"""Multiprocess mode of prometheus_client, for gunicorn and the worker.

gunicorn and dramatiq run several processes. In multiprocess mode, each
process writes its metrics to files in METRICS_DIR, and the exporter adds
them up. prometheus_client selects the mode at its first import, so the
entry points call ``enable()`` before they load Django.

This module imports neither Django nor prometheus_client.
"""

import glob
import os
import tempfile

# The application owns this directory, and removes the metric files in it.
METRICS_DIR = os.path.join(tempfile.gettempdir(), "contacts-prometheus")


def is_enabled() -> bool:
    """Read ENABLE_PROMETHEUS as the settings do."""
    value = os.environ.get("ENABLE_PROMETHEUS", "")
    return value.strip().lower() in ("yes", "y", "true", "1")


def enable() -> None:
    """Select the multiprocess mode, for this process and its children.

    The dramatiq exporter reads the same directory.
    """
    os.environ["PROMETHEUS_MULTIPROC_DIR"] = METRICS_DIR
    os.environ["dramatiq_prom_db"] = METRICS_DIR


def clear() -> None:
    """Create METRICS_DIR, or remove the metric files of the previous run."""
    os.makedirs(METRICS_DIR, exist_ok=True)
    for path in glob.glob(os.path.join(METRICS_DIR, "*.db")):
        os.remove(path)
