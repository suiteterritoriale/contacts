"""Check the settings that silent login needs."""

SILENT_LOGIN_PREREQUISITES = ("OIDC_OP_LOGOUT_ENDPOINT", "OIDC_STORE_ID_TOKEN")


def get_silent_login_blockers(config):
    """
    Return the names of the unset settings that silent login needs.

    Logout ends the SSO session only if it sends the stored ID token to the
    OIDC logout endpoint. If logout keeps the SSO session, silent login logs
    the user in again.

    The config is any object that has these settings as attributes, for
    example Django settings or a settings class.
    """
    return [name for name in SILENT_LOGIN_PREREQUISITES if not getattr(config, name)]
