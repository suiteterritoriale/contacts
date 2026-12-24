"""Tests for the Prometheus endpoint and the counters of the worker tasks."""

from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.utils import timezone

import pytest
from dramatiq.brokers.redis import RedisBroker
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY
from prometheus_client.parser import text_string_to_metric_families
from redis.exceptions import ConnectionError as RedisConnectionError

from core import factories
from core.tasks import import_contacts_task

pytestmark = pytest.mark.django_db

URL = "/api/v1.0/prometheus/metrics"
KEY = "scraper-key"


@pytest.fixture(name="enabled")
def fixture_enabled(settings):
    """Enable the endpoint with a key."""
    settings.ENABLE_PROMETHEUS = True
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


def _redis_broker(counts):
    """A Redis broker with the queues default and import, whose pipeline
    returns *counts*."""
    client = mock.MagicMock()
    pipe = client.pipeline.return_value.__enter__.return_value
    if isinstance(counts, Exception):
        pipe.execute.side_effect = counts
    else:
        pipe.execute.return_value = counts
    broker = RedisBroker(client=client, middleware=[])
    broker.declare_queue("import")
    broker.declare_queue("default")
    return broker, pipe


def test_the_endpoint_is_off_by_default(client):
    """Without ENABLE_PROMETHEUS, the endpoint does not exist."""
    assert _scrape(client).status_code == 404


@pytest.mark.usefixtures("enabled")
@pytest.mark.parametrize("authorization", ["", KEY, "Bearer wrong", "Bearer é"])
def test_the_endpoint_refuses_a_wrong_key(client, authorization):
    """The scraper must send the key as a bearer token."""
    response = _scrape(client, authorization)
    assert response.status_code == 401
    assert b"contacts_users" not in response.content


def test_the_endpoint_refuses_all_requests_without_a_key(client, settings):
    """Without PROMETHEUS_API_KEY, no key opens the endpoint."""
    settings.ENABLE_PROMETHEUS = True
    settings.PROMETHEUS_API_KEY = None
    assert _scrape(client, "Bearer None").status_code == 401
    assert _scrape(client, "Bearer ").status_code == 401


@pytest.mark.usefixtures("enabled")
def test_the_endpoint_counts_the_users(client):
    """Inactive accounts do not count. A login counts in each period it is in."""
    now = timezone.now()
    factories.UserFactory(last_login=now - timedelta(hours=1))
    factories.UserFactory(last_login=now - timedelta(days=3))
    factories.UserFactory(last_login=now - timedelta(days=60))
    factories.UserFactory(last_login=None)
    factories.UserFactory(last_login=now, is_active=False)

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
    broker, pipe = _redis_broker([3, 1, 0, 2])

    with mock.patch("dramatiq.get_broker", return_value=broker):
        response = _scrape(client)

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
    broker, _pipe = _redis_broker(RedisConnectionError("down"))

    with mock.patch("dramatiq.get_broker", return_value=broker):
        response = _scrape(client)

    assert response.status_code == 200
    assert b"dramatiq_queue_messages" not in response.content
    assert _value(response, "contacts_users") == 0


@pytest.mark.usefixtures("enabled")
def test_the_endpoint_adds_up_the_files_of_the_processes(client, monkeypatch, tmp_path):
    """In multiprocess mode, the endpoint reads the metric files, not the
    metrics of the process that answers."""
    assert b"python_info" in _scrape(client).content

    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    response = _scrape(client)

    assert response.status_code == 200
    assert b"python_info" not in response.content
    assert _value(response, "contacts_users") == 0


def _imports(result):
    return (
        REGISTRY.get_sample_value(
            "contacts_imports_total", {"format": "csv", "result": result}
        )
        or 0
    )


@pytest.mark.parametrize(
    ("data", "result"),
    [
        (None, "expired"),
        (b"Name,Email\nAda Lovelace,ada@example.org\n", "success"),
        (b"foo,bar\n1,2\n", "no_known_column"),
    ],
)
def test_the_import_task_counts_its_result(data, result):
    """Each run of the import task counts once, with its result."""
    user = factories.UserFactory()
    if data is not None:
        cache.set("import-file", data)
    before = _imports(result)

    import_contacts_task(str(user.pk), "csv", "import-file")

    assert _imports(result) == before + 1
