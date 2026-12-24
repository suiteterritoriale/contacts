"""Gunicorn configuration for the Contacts backend."""

import glob
import os
import tempfile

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

# prometheus_client uses its multiprocess mode when this variable is set at
# its first import. Each worker then writes its metrics to files in this
# directory, and the metrics endpoint adds them up. The workers inherit the
# variable.
os.environ.setdefault(
    "PROMETHEUS_MULTIPROC_DIR", os.path.join(tempfile.gettempdir(), "prometheus")
)


def on_starting(_server):
    """Remove the metric files of the previous run."""
    directory = os.environ["PROMETHEUS_MULTIPROC_DIR"]
    os.makedirs(directory, exist_ok=True)
    for path in glob.glob(os.path.join(directory, "*.db")):
        os.remove(path)


def child_exit(_server, worker):
    """Remove the live gauges of a worker that stopped."""
    from prometheus_client import (  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
        multiprocess,
    )

    multiprocess.mark_process_dead(worker.pid)
