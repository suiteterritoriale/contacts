"""Gunicorn configuration for the Contacts backend."""

from gunicorn.arbiter import Arbiter
from gunicorn.workers.base import Worker

from contacts import multiprocess_metrics

# pylint: disable=invalid-name
bind = ["0.0.0.0:8000"]
name = "contacts"
python_path = "/app"

# Run
graceful_timeout = 90
timeout = 90
workers = 3
# Gunicorn creates its control socket (for gunicornc) in the working
# directory. The container user cannot write to /app, so gunicorn logs an
# error at each start. We do not use gunicornc.
control_socket_disable = True

# Logging
# Using '-' for the access log file makes gunicorn log accesses to stdout
accesslog = "-"
# Using '-' for the error log file makes gunicorn log errors to stderr
errorlog = "-"
loglevel = "info"

# The workers inherit the multiprocess mode. gunicorn puts its working
# directory (/app) on the Python path before it loads this file.
if multiprocess_metrics.is_enabled():
    multiprocess_metrics.enable()


def on_starting(_server: Arbiter) -> None:
    """Remove the metric files of the previous run."""
    if multiprocess_metrics.is_enabled():
        multiprocess_metrics.clear()


def child_exit(_server: Arbiter, worker: Worker) -> None:
    """Remove the live gauges of a worker that stopped."""
    if not multiprocess_metrics.is_enabled():
        return
    from prometheus_client import (  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
        multiprocess,
    )

    multiprocess.mark_process_dead(worker.pid)
