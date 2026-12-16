"""Service discovery for CardDAV clients (RFC 6764)."""

from django.conf import settings
from django.http import Http404, HttpResponsePermanentRedirect


def well_known(request):
    """RFC 6764 bootstrap: redirect ``/.well-known/carddav`` to the service.

    Answers every method, not just GET: clients discover by sending the
    request they actually want (usually PROPFIND) to the well-known path
    and following the redirect. It needs no credentials: clients bootstrap
    before they have anywhere to send them, and the response is a fixed
    path that discloses nothing.
    """
    if not settings.FEATURE_CARDDAV:
        raise Http404()
    return HttpResponsePermanentRedirect("/carddav/")
