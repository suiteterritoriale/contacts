"""Tests for the counters of the external API answers and their client labels."""

from unittest import mock

import pytest
import responses
from prometheus_client import REGISTRY
from rest_framework.test import APIClient

from core import factories, models
from core.external_api.views import EXTERNAL_API_REQUESTS

from .conftest import contact, mock_introspection

pytestmark = pytest.mark.django_db

SEARCH = "/external_api/v1.0/search/"
INTERACTIONS = "/external_api/v1.0/interactions/"


@pytest.fixture(autouse=True)
def fixture_enabled(settings):
    """Turn the metrics on."""
    settings.PROMETHEUS_METRICS_ENABLED = True


def _count(client, endpoint, status):
    labels = {"client": client, "endpoint": endpoint, "status": str(status)}
    return (
        REGISTRY.get_sample_value("contacts_external_api_requests_total", labels) or 0
    )


def _report(channel, user):
    return APIClient().post(
        INTERACTIONS,
        {
            "kind": "email_received",
            "on_behalf_of": user.email,
            "items": [{"email": "bob@example.org"}],
        },
        format="json",
        HTTP_X_CHANNEL_ID=str(channel.pk),
        HTTP_X_API_KEY=channel.raw_api_key,
    )


def test_a_token_counts_for_its_application(messages_api):
    """The client of a token is its audience."""
    before = _count("messages", "external-search", 200)

    response = messages_api.get(SEARCH, {"q": "bob"})

    assert response.status_code == 200
    assert _count("messages", "external-search", 200) == before + 1


def test_a_view_that_crashes_counts_as_a_server_error(messages_api):
    """An unexpected exception counts for the application that sent the request."""
    messages_api.raise_request_exception = False
    before = _count("messages", "external-search", 500)

    with mock.patch(
        "core.external_api.views.search_service.search", side_effect=RuntimeError
    ):
        response = messages_api.get(SEARCH, {"q": "bob"})

    assert response.status_code == 500
    assert _count("messages", "external-search", 500) == before + 1


@responses.activate
def test_an_application_that_is_not_allowed_counts_as_unknown(user):
    """The audience of a refused token is not a label: any app can send one."""
    mock_introspection(user, audience="mallory")
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION="Bearer mallory-access-token")
    before = _count("unknown", "external-search", 403)

    response = api.get(SEARCH, {"q": "bob"})

    assert response.status_code == 403
    assert _count("unknown", "external-search", 403) == before + 1
    assert _count("mallory", "external-search", 403) == 0


def test_a_service_channel_counts_with_its_name(user):
    """The operator names the channels of the services."""
    channel = factories.ChannelFactory(
        name="calendars",
        user=None,
        organization=user.organization,
        scope_level="organization",
        settings={"scopes": ["interactions:write"]},
    )
    before = _count("channel:calendars", "external-interactions", 204)

    response = _report(channel, user)

    assert response.status_code == 204
    assert _count("channel:calendars", "external-interactions", 204) == before + 1


def test_the_channels_of_users_share_one_client(user):
    """A user names their own channel: the name is not a label."""
    channel = factories.ChannelFactory(
        name="my phone", user=user, settings={"scopes": ["interactions:write"]}
    )
    before = _count("channel", "external-interactions", 204)

    response = _report(channel, user)

    assert response.status_code == 204
    assert _count("channel", "external-interactions", 204) == before + 1
    assert _count("channel:my phone", "external-interactions", 204) == 0


def test_a_count_that_fails_keeps_the_answer(user):
    """The interaction is saved: a metrics failure does not change the answer."""
    contact(user, full_name="Bob", emails=("bob@example.org",))
    channel = factories.ChannelFactory(
        user=user, settings={"scopes": ["interactions:write"]}
    )

    with mock.patch.object(
        EXTERNAL_API_REQUESTS,
        "labels",
        side_effect=OSError("No space left on device"),
    ):
        response = _report(channel, user)

    assert response.status_code == 204
    assert models.Interaction.objects.filter(user=user).exists()
