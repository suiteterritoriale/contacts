"""
Unit tests for the settings validation
"""

import pytest

from core.entitlements.backends.deploycenter import DeployCenterEntitlementsBackend

from contacts.settings import Base

# The path of the real class, so that a move of the class fails these tests.
DEPLOYCENTER = (
    f"{DeployCenterEntitlementsBackend.__module__}."
    f"{DeployCenterEntitlementsBackend.__qualname__}"
)
LOCAL = "core.entitlements.backends.local.LocalEntitlementsBackend"


def test_invalid_settings_oidc_email_configuration():
    """
    The OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION and OIDC_ALLOW_DUPLICATE_EMAILS settings
    should not be both set to True simultaneously.
    """

    class TestSettings(Base):
        """Fake test settings."""

        OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION = True
        OIDC_ALLOW_DUPLICATE_EMAILS = True

    # The validation is performed during post_setup
    with pytest.raises(ValueError) as excinfo:
        TestSettings().post_setup()

    # Check the exception message
    assert str(excinfo.value) == (
        "Both OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION and "
        "OIDC_ALLOW_DUPLICATE_EMAILS cannot be set to True simultaneously. "
    )


@pytest.mark.parametrize("stored_claims", [[], ["email"]])
def test_invalid_settings_entitlement_claim_not_stored(stored_claims):
    """A claim that the entitlements backend sends must be a stored claim."""

    class TestSettings(Base):
        """Fake test settings."""

        ENTITLEMENTS_BACKEND_PARAMETERS = {"oidc_claims": ["siret"]}
        OIDC_STORE_CLAIMS = stored_claims

    with pytest.raises(ValueError, match="^OIDC_STORE_CLAIMS must"):
        TestSettings().post_setup()


@pytest.mark.parametrize(
    "parameters, organization_claim, setting_in_error",
    [
        ({}, "siret", "ENTITLEMENTS_BACKEND_PARAMETERS"),
        ({"oidc_claims": []}, "siret", "ENTITLEMENTS_BACKEND_PARAMETERS"),
        ({"oidc_claims": ["email"]}, "siret", "ENTITLEMENTS_BACKEND_PARAMETERS"),
        ({"oidc_claims": ["siret"]}, "", "OIDC_USERINFO_ORGANIZATION_CLAIM"),
        (
            {"oidc_claims": ["siret", "email"]},
            "email",
            "OIDC_USERINFO_ORGANIZATION_CLAIM",
        ),
    ],
)
def test_invalid_settings_deploycenter(
    parameters, organization_claim, setting_in_error
):
    """
    The DeployCenter backend must send the siret claim.
    The siret must also be the organization claim.
    """

    class TestSettings(Base):
        """Fake test settings."""

        ENTITLEMENTS_BACKEND = DEPLOYCENTER
        ENTITLEMENTS_BACKEND_PARAMETERS = parameters
        OIDC_STORE_CLAIMS = ["siret", "email"]
        OIDC_USERINFO_ORGANIZATION_CLAIM = organization_claim

    with pytest.raises(ValueError, match=f"^{setting_in_error} must"):
        TestSettings().post_setup()


@pytest.mark.parametrize(
    "backend, parameters, stored_claims, organization_claim",
    [
        (DEPLOYCENTER, {"oidc_claims": ["siret"]}, ["siret", "email"], "siret"),
        # The rule on the organization claim is for DeployCenter only.
        (LOCAL, {"oidc_claims": ["siret"]}, ["siret"], ""),
        # A backend that sends no claim puts no rule on the other settings.
        (LOCAL, {}, [], ""),
        (LOCAL, {"oidc_claims": None}, [], "siret"),
    ],
)
def test_valid_settings_entitlement_claims(
    backend, parameters, stored_claims, organization_claim
):
    """Entitlement settings that agree pass the validation."""

    class TestSettings(Base):
        """Fake test settings."""

        ENTITLEMENTS_BACKEND = backend
        ENTITLEMENTS_BACKEND_PARAMETERS = parameters
        OIDC_STORE_CLAIMS = stored_claims
        OIDC_USERINFO_ORGANIZATION_CLAIM = organization_claim

    TestSettings().post_setup()


@pytest.mark.parametrize(
    "logout_endpoint, store_id_token, missing",
    [
        (None, True, "OIDC_OP_LOGOUT_ENDPOINT"),
        ("https://oidc.test/logout", False, "OIDC_STORE_ID_TOKEN"),
        (None, False, "OIDC_OP_LOGOUT_ENDPOINT, OIDC_STORE_ID_TOKEN"),
    ],
)
def test_silent_login_warns_when_logout_keeps_sso(
    caplog, logout_endpoint, store_id_token, missing
):
    """Silent login logs a warning if logout cannot end the SSO session."""

    class TestSettings(Base):
        """Fake test settings."""

        FRONTEND_SILENT_LOGIN_ENABLED = True
        OIDC_OP_LOGOUT_ENDPOINT = logout_endpoint
        OIDC_STORE_ID_TOKEN = store_id_token

    TestSettings().post_setup()

    assert f"settings are not set: {missing}." in caplog.text
    assert "set FRONTEND_SILENT_LOGIN_ENABLED=False" in caplog.text


@pytest.mark.parametrize(
    "silent_login_enabled, logout_endpoint",
    [(True, "https://oidc.test/logout"), (False, None)],
)
def test_silent_login_no_warning(caplog, silent_login_enabled, logout_endpoint):
    """Silent login logs no warning if it is off or logout ends the SSO session."""

    class TestSettings(Base):
        """Fake test settings."""

        FRONTEND_SILENT_LOGIN_ENABLED = silent_login_enabled
        OIDC_OP_LOGOUT_ENDPOINT = logout_endpoint
        OIDC_STORE_ID_TOKEN = True

    TestSettings().post_setup()

    assert "FRONTEND_SILENT_LOGIN_ENABLED" not in caplog.text


def test_prometheus_instruments_the_requests_the_tasks_and_the_database():
    """PROMETHEUS_METRICS_ENABLED adds the middlewares and the database wrapper."""

    class TestSettings(Base):
        """Fake test settings."""

        PROMETHEUS_METRICS_ENABLED = True

    settings = TestSettings()

    assert settings.MIDDLEWARE == [
        "django_prometheus.middleware.PrometheusBeforeMiddleware",
        *Base.MIDDLEWARE,
        "contacts.metrics.PrometheusAfterMiddleware",
    ]
    assert settings.DRAMATIQ_BROKER["MIDDLEWARE"] == [
        "dramatiq.middleware.Prometheus",
        *Base.DRAMATIQ_BROKER["MIDDLEWARE"],
    ]
    assert (
        settings.DATABASES["default"]["ENGINE"]
        == "django_prometheus.db.backends.postgresql"
    )


def test_prometheus_is_off_by_default():
    """Without PROMETHEUS_METRICS_ENABLED, the settings stay as they are."""
    settings = Base()

    assert settings.MIDDLEWARE == Base.MIDDLEWARE
    assert settings.DRAMATIQ_BROKER == Base.DRAMATIQ_BROKER
    assert settings.DATABASES == Base.DATABASES
