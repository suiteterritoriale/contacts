"""Prometheus counters of the application.

Each process counts. The ``/api/<version>/prometheus/metrics`` endpoint
exposes the counts of the web processes, and the dramatiq exporter those of
the worker processes.
"""

from prometheus_client import Counter

EXTERNAL_API_REQUESTS = Counter(
    "contacts_external_api_requests_total",
    "Requests to the external API, by client application, endpoint and status.",
    ["client", "endpoint", "status"],
)

IMPORTS = Counter(
    "contacts_imports_total",
    "Contact file imports, by file format and result.",
    ["format", "result"],
)
