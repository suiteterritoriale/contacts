"""A user another app created, without an organization, until their first visit."""

from django.core.exceptions import SuspiciousOperation, ValidationError
from django.utils import timezone

import pytest
import responses
from rest_framework.test import APIClient

from core import factories, models
from core.authentication import channel as channel_auth
from core.authentication.backends import OIDCAuthenticationBackend
from core.services import search

from .conftest import TOKEN, contact, mock_introspection

pytestmark = pytest.mark.django_db

SEARCH = "/external_api/v1.0/search/"
LIVE = "/external_api/v1.0/interactions/"
HISTORY = "/external_api/v1.0/interactions/history/"
USERINFO_URL = "https://oidc.test/realms/test/userinfo"
SUB = "never-logged-in"
EMAIL = "alice@brigny.example"
SIRET = "21590350100017"


@pytest.fixture(autouse=True)
def fixture_identity_provider(settings):
    """Organizations come from a siret, and only the sub finds a user."""
    settings.OIDC_RS_CREATE_USER = True
    settings.OIDC_OP_USER_ENDPOINT = USERINFO_URL
    settings.OIDC_USERINFO_ORGANIZATION_CLAIM = "siret"
    settings.OIDC_STORE_CLAIMS = ["siret"]
    settings.OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION = False


def _channel(*scopes, **fields):
    return factories.ChannelFactory(
        settings={
            "scopes": list(scopes or ("interactions:write", "interactions:create_user"))
        },
        **{
            "user": None,
            "organization": None,
            "scope_level": "global",
            **fields,
        },
    )


def _post(url, channel, *emails, kind="email_sent", **body):
    """Report one event, or the history of one event, with each of *emails*."""
    now = timezone.now().isoformat()
    past = {"count": 1, "last_at": now} if url == HISTORY else {}
    return APIClient().post(
        url,
        {
            "kind": kind,
            "on_behalf_of": EMAIL,
            "sub": SUB,
            "items": [{"email": email, **past} for email in emails],
            **body,
        },
        format="json",
        HTTP_X_CHANNEL_ID=str(channel.pk),
        HTTP_X_API_KEY=channel.raw_api_key,
    )


def _refused(response):
    """Whether *response* tells that the user is unknown."""
    return (response.status_code, response.json()["errors"][0]["code"]) == (
        403,
        "unknown_user",
    )


@pytest.fixture(name="ahead", params=[HISTORY, LIVE])
def fixture_ahead(request):
    """A user created by a report, whose organization knows Bob."""
    organization = factories.OrganizationFactory(external_id=SIRET)
    contact(org=organization, full_name="Bob Orga", emails=("bob@example.org",))

    response = _post(request.param, _channel(), "bob@example.org", "carla@example.org")

    assert response.status_code == 204, response.content
    user = models.User.objects.get()
    assert (user.sub, user.email, user.organization) == (SUB, EMAIL, None)
    assert not user.has_usable_password()
    # They see no directory: Bob is an address like any other.
    assert {row.value for _kind, row in search.search(user, "")} == {
        "bob@example.org",
        "carla@example.org",
    }
    return user


@pytest.mark.parametrize("url", [HISTORY, LIVE])
def test_a_user_that_a_concurrent_report_creates_is_known(url, monkeypatch):
    """The report that loses the race counts for the user of the other one."""
    create_ahead = channel_auth._create_ahead  # pylint: disable=protected-access

    def lose_the_race(*args):
        factories.UserFactory(sub=SUB, email=EMAIL, organization=None)
        return create_ahead(*args)

    monkeypatch.setattr(channel_auth, "_create_ahead", lose_the_race)

    assert _post(url, _channel(), "carla@example.org").status_code == 204
    assert models.User.objects.get().interactions.count() == 1


def _check_completed(user):
    """The same account now has all that a first visit gives, and its history."""
    user.refresh_from_db()
    assert models.User.objects.count() == 1
    assert user.organization.external_id == SIRET
    assert user.claims == {"siret": SIRET}
    assert user.contact_labels.count() == len(models.DEFAULT_LABELS)
    assert {
        (row.contact.full_name if row.contact else row.correspondent.value, row.count)
        for row in user.interactions.all()
    } == {("Bob Orga", 1), ("carla@example.org", 1)}


def _login(monkeypatch, **claims):
    monkeypatch.setattr(
        OIDCAuthenticationBackend,
        "get_userinfo",
        lambda *args: {"sub": SUB, "email": EMAIL, **claims},
    )
    return OIDCAuthenticationBackend().get_or_create_user(
        access_token="test-token", id_token=None, payload=None
    )


def _search_with_a_token():
    # A refusal can fire got_request_exception, which the test client would
    # re-raise instead of returning the response.
    client = APIClient(raise_request_exception=False)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
    return client.get(SEARCH)


# -- The first visit --


def test_a_first_login_completes_the_user(
    ahead, monkeypatch, django_capture_on_commit_callbacks
):
    """The login finds the user by sub, and completes them."""
    with django_capture_on_commit_callbacks(execute=True):
        assert _login(monkeypatch, siret=SIRET) == ahead

    _check_completed(ahead)


@responses.activate
def test_a_first_token_completes_the_user(ahead, django_capture_on_commit_callbacks):
    """The first call of another app reads the userinfo once."""
    mock_introspection(ahead)
    userinfo = {"sub": SUB, "email": EMAIL, "siret": SIRET}
    responses.add(responses.GET, USERINFO_URL, json=userinfo)

    with django_capture_on_commit_callbacks(execute=True):
        assert _search_with_a_token().status_code == 200
    assert _search_with_a_token().status_code == 200

    responses.assert_call_count(USERINFO_URL, 1)
    _check_completed(ahead)


def test_a_login_without_an_organization_is_refused(ahead, monkeypatch):
    """Without a siret, the user does not enter."""
    with pytest.raises(SuspiciousOperation, match="without an organization"):
        _login(monkeypatch)

    ahead.refresh_from_db()
    assert ahead.organization is None


@responses.activate
def test_a_token_without_an_organization_is_refused(ahead):
    """Without a siret at userinfo, the token gets the answer of a new user."""
    mock_introspection(ahead)
    responses.add(responses.GET, USERINFO_URL, json={"sub": SUB, "email": EMAIL})

    ahead_status = _search_with_a_token().status_code
    models.User.objects.all().delete()
    new_status = _search_with_a_token().status_code

    assert ahead_status == new_status == 401


@responses.activate
def test_a_token_that_may_not_create_users_stays_unknown(ahead, settings):
    """Without OIDC_RS_CREATE_USER, the user must log in to Contacts first."""
    settings.OIDC_RS_CREATE_USER = False
    mock_introspection(ahead)

    assert _search_with_a_token().status_code == 401


# -- Who is created --


@pytest.mark.parametrize("url", [HISTORY, LIVE])
def test_a_kind_that_does_not_collect_creates_no_user(url):
    """Anyone can send an email: receiving one creates no account."""
    response = _post(url, _channel(), "spam@example.org", kind="email_received")

    assert _refused(response)
    assert not models.User.objects.exists()


def test_a_call_without_a_sub_creates_no_user():
    """The email alone is not enough to create a user."""
    channel = _channel()
    body = {"kind": "email_sent", "on_behalf_of": EMAIL}
    body["items"] = [{"email": "bob@example.org"}]

    response = APIClient().post(
        LIVE,
        body,
        format="json",
        HTTP_X_CHANNEL_ID=str(channel.pk),
        HTTP_X_API_KEY=channel.raw_api_key,
    )

    assert _refused(response)
    assert not models.User.objects.exists()


@pytest.mark.parametrize("body", [{"sub": "é é"}, {"on_behalf_of": "not-an-email"}])
def test_an_invalid_identity_creates_no_user(body):
    """A new user needs a valid sub and a valid email."""
    assert _refused(_post(HISTORY, _channel(), "bob@example.org", **body))
    assert not models.User.objects.exists()


def test_a_channel_without_create_user_creates_no_user():
    """interactions:write alone creates nobody."""
    response = _post(HISTORY, _channel("interactions:write"), "bob@example.org")

    assert _refused(response)
    assert not models.User.objects.exists()


def test_an_organization_channel_creates_no_user():
    """The organization of the new user is not known."""
    channel = _channel(
        "interactions:write",
        scope_level="organization",
        organization=factories.OrganizationFactory(),
    )
    # The model refuses this scope here. update() does not validate.
    models.Channel.objects.update(
        settings={"scopes": ["interactions:write", "interactions:create_user"]}
    )

    assert _refused(_post(HISTORY, channel, "bob@example.org"))
    assert not models.User.objects.exists()


@pytest.mark.parametrize("level", ["user", "organization"])
def test_create_user_needs_a_global_channel(level):
    """Only a global channel can have the interactions:create_user scope."""
    user = factories.UserFactory()
    target = {"organization": user.organization}
    if level == "user":
        target["user"] = user

    with pytest.raises(ValidationError, match="interactions:create_user needs"):
        _channel(scope_level=level, **target)


def test_create_user_needs_interactions_write():
    """The scope has no effect without the reports."""
    with pytest.raises(ValidationError, match="interactions:create_user needs"):
        _channel("interactions:create_user")


def test_a_user_cannot_give_create_user_to_their_own_channel():
    """The API refuses the scope with a 400, at the creation and at a change."""
    client = APIClient()
    client.force_login(factories.UserFactory())
    body = {"name": "mine", "type": "api_key", "scopes": ["interactions:write"]}
    created = client.post("/api/v1.0/channels/", body, format="json")
    assert created.status_code == 201, created.content
    refused = {"scopes": ["interactions:write", "interactions:create_user"]}

    creation = client.post("/api/v1.0/channels/", {**body, **refused}, format="json")
    change = client.patch(
        f"/api/v1.0/channels/{created.json()['id']}/", refused, format="json"
    )

    assert (creation.status_code, change.status_code) == (400, 400)
    assert models.Channel.objects.get().scopes == ["interactions:write"]


def test_the_identity_can_come_from_the_query_string():
    """on_behalf_of and sub can be query parameters."""
    now = timezone.now().isoformat()
    channel = _channel()

    response = APIClient().post(
        f"{HISTORY}?on_behalf_of={EMAIL}&sub={SUB}",
        {
            "kind": "email_sent",
            "items": [{"email": "bob@example.org", "count": 1, "last_at": now}],
        },
        format="json",
        HTTP_X_CHANNEL_ID=str(channel.pk),
        HTTP_X_API_KEY=channel.raw_api_key,
    )

    assert response.status_code == 204
    assert models.User.objects.get().sub == SUB


# -- Who is known --


@pytest.mark.parametrize(
    "known",
    [
        {"sub": SUB, "email": "old@brigny.example"},
        {"sub": "other", "email": EMAIL.upper()},
    ],
    ids=["sub", "email"],
)
@pytest.mark.parametrize("active", [True, False])
def test_a_known_user_is_never_doubled(known, active):
    """A user known by sub or by email, even inactive, is not created again."""
    user = factories.UserFactory(is_active=active, **known)

    response = _post(HISTORY, _channel(), "bob@example.org")

    assert response.status_code == 204 if active else _refused(response)
    assert models.User.objects.get() == user
    assert user.interactions.count() == int(active)


@pytest.mark.parametrize("active", [True, False])
def test_the_sub_comes_before_the_email(active):
    """An email that passed to someone else does not give them the history."""
    former = factories.UserFactory(sub="former", email=EMAIL)
    user = factories.UserFactory(sub=SUB, email="a@brigny.example", is_active=active)

    response = _post(HISTORY, _channel(), "bob@example.org")

    assert response.status_code == 204 if active else _refused(response)
    assert user.interactions.count() == int(active)
    assert not former.interactions.exists()


@pytest.mark.parametrize("url", [HISTORY, LIVE])
def test_a_shared_email_does_not_name_the_user_of_another_sub(settings, url):
    """When users can share an email, an unknown sub is not the known user."""
    settings.OIDC_ALLOW_DUPLICATE_EMAILS = True
    other = factories.UserFactory(sub="other", email=EMAIL)

    assert _refused(_post(url, _channel(), "bob@example.org"))
    assert models.User.objects.get() == other
    assert not other.interactions.exists()


@pytest.mark.parametrize("url", [HISTORY, LIVE])
def test_a_new_email_creates_the_user_when_emails_can_be_shared(settings, url):
    """An unknown sub with an unknown email still creates the user."""
    settings.OIDC_ALLOW_DUPLICATE_EMAILS = True

    assert _post(url, _channel(), "bob@example.org").status_code == 204
    user = models.User.objects.get()
    assert (user.sub, user.email) == (SUB, EMAIL)
    assert user.interactions.count() == 1
