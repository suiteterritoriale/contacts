"""Unit tests for the Authentication Views."""

from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory
from django.test.utils import override_settings

import pytest
from lasuite.oidc_login.views import OIDCAuthenticationCallbackView
from mozilla_django_oidc.auth import (
    OIDCAuthenticationBackend as MozillaOIDCAuthenticationBackend,
)

from core import factories
from core.authentication.backends import OIDCAuthenticationBackend

pytestmark = pytest.mark.django_db


@override_settings(
    OIDC_OP_AUTHORIZATION_ENDPOINT="https://idp.example/authorize",
    OIDC_REDIRECT_ALLOWED_HOSTS=["testserver"],
    LOGIN_REDIRECT_URL="/auth/success",
    OIDC_AUTH_REQUEST_EXTRA_PARAMS={"acr_values": "eidas1"},
)
@pytest.mark.parametrize("silent", [False, True])
def test_authentication_request_silent_param(client, silent):
    """A silent login asks the IdP for prompt=none, keeping extra params."""
    data = {"returnTo": "/contacts"}
    if silent:
        data["silent"] = "true"

    response = client.get("/api/v1.0/authenticate/", data)

    assert response.status_code == 302
    params = parse_qs(urlparse(response["Location"]).query)
    assert params.get("prompt") == (["none"] if silent else None)
    assert params["acr_values"] == ["eidas1"]
    assert bool(client.session.get("silent")) is silent


@override_settings(
    LOGIN_REDIRECT_URL_FAILURE="/auth/failure",
    LOGIN_REDIRECT_URL="/auth/success",
)
@mock.patch.object(
    MozillaOIDCAuthenticationBackend,
    "get_token",
    return_value={"id_token": "mocked_id_token", "access_token": "mocked_access_token"},
)
@mock.patch.object(
    MozillaOIDCAuthenticationBackend, "verify_token", return_value={"not": "needed"}
)
@mock.patch.object(
    OIDCAuthenticationBackend,
    "get_userinfo",
    return_value={"sub": "mocked_sub", "email": "allowed@example.com"},
)
def test_view_login_callback_authorized_by_default(
    mocked_get_userinfo, mocked_verify_token, mocked_get_token
):
    """By default, all users are authorized to login."""

    user = factories.UserFactory(email="allowed@example.com")

    request = RequestFactory().get(
        "/callback/", data={"state": "mocked_state", "code": "mocked_code"}
    )
    request.user = user

    middleware = SessionMiddleware(get_response=lambda x: x)
    middleware.process_request(request)

    mocked_state = "mocked_state"
    request.session["oidc_states"] = {mocked_state: {"nonce": "mocked_nonce"}}
    request.session.save()

    callback_view = OIDCAuthenticationCallbackView.as_view()

    response = callback_view(request)
    mocked_get_token.assert_called_once()
    mocked_verify_token.assert_called_once()
    mocked_get_userinfo.assert_called_once()
    assert response.status_code == 302
    assert response.url == "/auth/success"
