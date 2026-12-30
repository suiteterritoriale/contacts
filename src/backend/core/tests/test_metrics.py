"""Tests for the Prometheus endpoint and the counters of the worker tasks."""

import logging
import os
import subprocess
import sys
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.db import OperationalError, connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

import pytest
from dramatiq.brokers.redis import RedisBroker
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY
from prometheus_client.parser import text_string_to_metric_families
from redis.exceptions import ConnectionError as RedisConnectionError

from core import factories, models
from core.tasks import IMPORTS, import_contacts_task

from contacts import metrics as endpoint

pytestmark = pytest.mark.django_db

URL = "/api/v1.0/prometheus/metrics"
KEY = "scraper-key"
LATENCY = "django_http_requests_latency_seconds_by_view_method_count"
RESPONSES = "django_http_responses_total_by_status_view_method_total"


@pytest.fixture(name="enabled")
def fixture_enabled(settings):
    """Enable the endpoint with a key."""
    settings.PROMETHEUS_METRICS_ENABLED = True
    settings.PROMETHEUS_API_KEY = KEY


def _scrape(client, authorization=f"Bearer {KEY}"):
    return client.get(URL, HTTP_AUTHORIZATION=authorization)


def _value(response, name, **labels):
    """The value of the sample *name* with *labels*, or None."""
    for family in text_string_to_metric_families(response.content.decode()):
        for sample in family.samples:
            if sample.name == name and sample.labels == labels:
                return sample.value
    return None


def _scrape_queues(client, counts):
    """Scrape with the queues default and import, and a Redis pipeline that
    returns *counts*. Return the response and the pipeline."""
    redis_client = mock.MagicMock()
    pipe = redis_client.pipeline.return_value.__enter__.return_value
    if isinstance(counts, Exception):
        pipe.execute.side_effect = counts
    else:
        pipe.execute.return_value = counts
    broker = RedisBroker(client=mock.MagicMock(), middleware=[])
    broker.declare_queue("import")
    broker.declare_queue("default")
    with (
        mock.patch("dramatiq.get_broker", return_value=broker),
        mock.patch.object(endpoint, "_redis", return_value=redis_client),
        override_settings(DRAMATIQ_BROKER={"OPTIONS": {"url": "redis://redis"}}),
    ):
        return _scrape(client), pipe


def test_the_endpoint_is_off_by_default(client):
    """The address answers 404, as if it did not exist."""
    assert _scrape(client).status_code == 404


@pytest.mark.usefixtures("enabled")
@pytest.mark.parametrize("authorization", ["", KEY, "Bearer wrong", "Bearer é"])
def test_the_endpoint_refuses_a_wrong_key(client, authorization):
    """The scraper must send the key as a bearer token."""
    response = _scrape(client, authorization)
    assert response.status_code == 401
    assert b"contacts_users" not in response.content


def test_the_endpoint_refuses_all_requests_without_a_key(client, settings):
    """The frontend proxy makes the endpoint public, so a missing key does not
    open it."""
    settings.PROMETHEUS_METRICS_ENABLED = True
    settings.PROMETHEUS_API_KEY = None
    assert _scrape(client, "Bearer None").status_code == 401
    assert _scrape(client, "Bearer ").status_code == 401


@pytest.mark.usefixtures("enabled")
def test_the_endpoint_counts_the_users(client):
    """Inactive accounts, and those created ahead, do not count.

    A login counts in each period it is in.
    """
    now = timezone.now()
    factories.UserFactory(last_login=now - timedelta(hours=1))
    factories.UserFactory(last_login=now - timedelta(days=3))
    factories.UserFactory(last_login=now - timedelta(days=60))
    factories.UserFactory(last_login=None)
    factories.UserFactory(last_login=now, is_active=False)
    factories.UserFactory(last_login=None, organization=None)

    response = _scrape(client)

    assert response.status_code == 200
    assert response["Content-Type"] == CONTENT_TYPE_LATEST
    assert _value(response, "contacts_users") == 4
    assert _value(response, "contacts_active_users", period="1d") == 1
    assert _value(response, "contacts_active_users", period="7d") == 2
    assert _value(response, "contacts_active_users", period="30d") == 2


@pytest.mark.usefixtures("enabled")
def test_the_endpoint_counts_the_queued_messages(client):
    """The ready messages are in a list, the dead ones in a sorted set."""
    response, pipe = _scrape_queues(client, [3, 1, 0, 2])

    assert response.status_code == 200
    labels = {"queue_name": "default"}
    assert _value(response, "dramatiq_queue_messages", **labels, state="ready") == 3
    assert _value(response, "dramatiq_queue_messages", **labels, state="dead") == 1
    labels = {"queue_name": "import"}
    assert _value(response, "dramatiq_queue_messages", **labels, state="ready") == 0
    assert _value(response, "dramatiq_queue_messages", **labels, state="dead") == 2
    assert pipe.llen.call_args_list == [
        mock.call("dramatiq:default"),
        mock.call("dramatiq:import"),
    ]
    assert pipe.zcard.call_args_list == [
        mock.call("dramatiq:default.XQ"),
        mock.call("dramatiq:import.XQ"),
    ]


@pytest.mark.usefixtures("enabled")
def test_the_endpoint_answers_when_redis_does_not(client):
    """Without Redis, the endpoint gives the other metrics."""
    response, _pipe = _scrape_queues(client, RedisConnectionError("down"))

    assert response.status_code == 200
    assert b"dramatiq_queue_messages" not in response.content
    assert _value(response, "contacts_users") == 0


def test_the_queue_client_has_one_second_timeouts():
    """The Redis client uses one-second connection and socket timeouts."""
    client = endpoint._redis("redis://redis:6379/0")  # pylint: disable=protected-access
    options = client.connection_pool.connection_kwargs
    assert options["socket_timeout"] == endpoint.REDIS_TIMEOUT == 1
    assert options["socket_connect_timeout"] == endpoint.REDIS_TIMEOUT


@pytest.mark.usefixtures("enabled")
def test_the_user_query_has_a_time_limit(client):
    """The user count query runs with a local statement timeout."""
    with CaptureQueriesContext(connection) as queries:
        _scrape(client)

    sql = [query["sql"] for query in queries]
    limit = sql.index(f"SET LOCAL statement_timeout = {endpoint.STATEMENT_TIMEOUT}")
    assert sql[limit + 1].startswith("SELECT COUNT(")


@pytest.mark.usefixtures("enabled")
def test_the_endpoint_answers_when_the_database_does_not(client):
    """When the user query fails (a timeout), the endpoint gives the other
    metrics."""
    with mock.patch.object(
        models.User.objects, "filter", side_effect=OperationalError("timeout")
    ):
        response = _scrape(client)

    assert response.status_code == 200
    assert b"contacts_users" not in response.content


@pytest.mark.usefixtures("enabled")
def test_the_endpoint_adds_up_the_files_of_the_processes(client, monkeypatch, tmp_path):
    """In multiprocess mode, the endpoint adds up the counters of all the
    processes, and leaves out the collectors that are local to one process
    (python_info)."""
    for _ in range(2):
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from prometheus_client import Counter; "
                "Counter('increments', 'One increment by each process.').inc()",
            ],
            env={**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path)},
            check=True,
        )
    assert len(list(tmp_path.glob("counter_*.db"))) == 2

    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    response = _scrape(client)

    assert response.status_code == 200
    assert _value(response, "increments_total") == 2
    assert b"python_info" not in response.content
    assert _value(response, "contacts_users") == 0


@pytest.fixture(name="instrumented")
def fixture_instrumented(settings):
    """Add the request middlewares of django-prometheus."""
    settings.MIDDLEWARE = [
        "django_prometheus.middleware.PrometheusBeforeMiddleware",
        *settings.MIDDLEWARE,
        "contacts.metrics.PrometheusAfterMiddleware",
    ]


def _increase(client, request, *samples):
    """Send *request*, and return the increase of each of the *samples*: a
    name and its labels."""
    before = _scrape(client)
    request()
    after = _scrape(client)
    return [
        (_value(after, name, **labels) or 0) - (_value(before, name, **labels) or 0)
        for name, labels in samples
    ]


@pytest.mark.usefixtures("enabled", "instrumented")
@pytest.mark.parametrize(
    ("method", "label"),
    [
        ("PROPFIND", "PROPFIND"),
        ("REPORT", "REPORT"),
        ("GET", "GET"),
        ("FOO", "<invalid method>"),
    ],
)
def test_the_request_metrics_name_the_method(client, method, label):
    """django-prometheus counts the methods that are not in its own list as
    "<invalid method>". The CardDAV methods keep their name. The latency
    histogram has the same names, so an unknown method adds no series."""
    increases = _increase(
        client,
        lambda: client.generic(method, "/carddav/"),
        (LATENCY, {"view": "carddav", "method": label}),
    )

    assert increases == [1]
    assert b'method="FOO"' not in _scrape(client).content


@pytest.mark.usefixtures("enabled", "instrumented")
def test_an_exception_of_a_view_is_timed_once(client):
    """Django turns the exception of a view into a response. The request
    has one latency, and the exception is counted."""
    increases = _increase(
        client,
        lambda: client.get("/external_api/v1.0/photos/bad-token/"),
        (LATENCY, {"view": "external-photo", "method": "GET"}),
        (RESPONSES, {"view": "external-photo", "method": "GET", "status": "404"}),
        ("django_http_exceptions_total_by_view_total", {"view": "external-photo"}),
    )

    assert increases == [1, 1, 1]


def _imports(result):
    return (
        REGISTRY.get_sample_value(
            "contacts_imports_total", {"format": "csv", "result": result}
        )
        or 0
    )


SAMPLE_CSV = b"Name,Email\nAda Lovelace,ada@example.org\n"


@pytest.mark.parametrize(
    ("data", "result"),
    [
        (None, "expired"),
        (SAMPLE_CSV, "success"),
        (b"foo,bar\n1,2\n", "no_known_column"),
    ],
)
@pytest.mark.usefixtures("enabled")
def test_the_import_task_counts_its_result(data, result):
    """Each run counts once, under the result that the user sees."""
    user = factories.UserFactory()
    if data is not None:
        cache.set("import-file", data)
    before = _imports(result)

    import_contacts_task(str(user.pk), "csv", "import-file")

    assert _imports(result) == before + 1


@pytest.mark.usefixtures("enabled")
def test_a_parser_error_counts_as_an_unreadable_file():
    """An error of the parser counts as an unreadable file."""
    user = factories.UserFactory()
    cache.set("import-file", SAMPLE_CSV)
    before = _imports("unreadable")

    with mock.patch(
        "core.services.csv_service.parse_csv_file", side_effect=ValueError("bad")
    ):
        result = import_contacts_task(str(user.pk), "csv", "import-file")

    assert result["status"] == "FAILURE"
    assert _imports("unreadable") == before + 1


def test_nothing_counts_when_the_metrics_are_off():
    """Disabled metrics leave existing counter values unchanged."""
    user = factories.UserFactory()
    cache.set("import-file", SAMPLE_CSV)
    before = _imports("success")

    import_contacts_task(str(user.pk), "csv", "import-file")

    assert _imports("success") == before


@pytest.mark.usefixtures("enabled")
def test_a_count_that_fails_keeps_the_result_of_the_import(caplog, monkeypatch):
    """The contacts are saved: a metrics failure does not fail the task."""
    # The "core" logger does not propagate to the handler of caplog.
    monkeypatch.setattr(logging.getLogger("core"), "propagate", True)
    user = factories.UserFactory()
    cache.set("import-file", SAMPLE_CSV)

    with mock.patch.object(
        IMPORTS, "labels", side_effect=OSError("No space left on device")
    ):
        result = import_contacts_task(str(user.pk), "csv", "import-file")

    assert result["status"] == "SUCCESS"
    assert models.Contact.objects.filter(owner=user).count() == 1
    assert "Could not update a metric." in caplog.text
