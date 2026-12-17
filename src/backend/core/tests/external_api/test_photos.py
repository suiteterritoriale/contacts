"""GET /external_api/v1.0/photos/<token>/: the inline photo of a card."""

from unittest import mock

from django.core import signing
from django.test import Client, override_settings
from django.utils import timezone

import pytest

from core import models
from core.enums import Scope
from core.services import jscontact, photos

from .conftest import contact

pytestmark = pytest.mark.django_db

PNG = "data:image/png;base64,iVBORw0KGgo="
PNG_BYTES = b"\x89PNG\r\n\x1a\n"
JPEG = "data:image/jpeg;base64,/9j/4AAQ"
PHOTOS = "/external_api/v1.0/photos/"


def _photo_uri(row):
    card = jscontact.contact_card(row)
    return card["media"]["m1"]["uri"]


def test_the_photo_is_served_without_authentication(user):
    """An <img> element loads it: the signature is the only access control."""
    ada = contact(user, photo=PNG)

    response = Client().get(_photo_uri(ada))

    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert response["ETag"] == f'"{ada.photo_hash}"'


@override_settings(EXTERNAL_API_PHOTO_URL_MAX_AGE=3600)
def test_the_photo_is_cached_while_the_url_is_valid(user):
    """max-age is what is left of the validity of the URL."""
    ada = contact(user, photo=JPEG)
    now = 3600 * 1000
    with mock.patch("time.time", return_value=now):
        uri = _photo_uri(ada)

    with mock.patch("time.time", return_value=now + 100):
        response = Client().get(uri)

    assert response["Content-Type"] == "image/jpeg"
    assert response["Cache-Control"] == "private, max-age=3500"


def test_a_known_etag_gets_a_304(user):
    """The browser keeps its copy when the photo did not change."""
    ada = contact(user, photo=PNG)

    response = Client().get(_photo_uri(ada), HTTP_IF_NONE_MATCH=f'"{ada.photo_hash}"')

    assert response.status_code == 304


@override_settings(EXTERNAL_API_PHOTO_URL_MAX_AGE=3600)
def test_a_card_keeps_its_url_for_a_while(user):
    """The URL changes once per quarter of the validity, not on each request."""
    ada = contact(user, photo=PNG)
    start = 3600 * 1000

    with mock.patch("time.time", return_value=start):
        first = _photo_uri(ada)
    with mock.patch("time.time", return_value=start + 899):
        assert _photo_uri(ada) == first
    with mock.patch("time.time", return_value=start + 900):
        assert _photo_uri(ada) != first


@override_settings(EXTERNAL_API_PHOTO_URL_MAX_AGE=3600)
def test_an_expired_url_gets_a_404(user):
    """A URL works for EXTERNAL_API_PHOTO_URL_MAX_AGE seconds."""
    ada = contact(user, photo=PNG)
    now = 3600 * 1000
    with mock.patch("time.time", return_value=now):
        uri = _photo_uri(ada)

    with mock.patch("time.time", return_value=now + 3600):
        assert Client().get(uri).status_code == 200
    with mock.patch("time.time", return_value=now + 3601):
        assert Client().get(uri).status_code == 404


def test_a_bad_token_gets_a_404(user):
    """A token that this server did not sign for photos does not work."""
    ada = contact(user, photo=PNG)
    token = _photo_uri(ada).split("/")[-2]
    other_salt = signing.TimestampSigner(salt="other").sign_object(
        [str(ada.pk), ada.photo_hash]
    )

    for bad in (token[:-2] + "xx", other_salt, "nothing"):
        assert Client().get(f"{PHOTOS}{bad}/").status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        lambda row: setattr(row, "deleted_at", timezone.now()),
        lambda row: setattr(row, "photo", JPEG),
        lambda row: setattr(row, "photo", ""),
        lambda row: setattr(row, "photo", "https://cdn.example/ada.png"),
    ],
    ids=["trashed", "changed", "removed", "now-a-url"],
)
def test_the_url_stops_working_when_the_photo_goes(user, change):
    """Trashed contact, changed or removed photo: 404."""
    ada = contact(user, photo=PNG)
    uri = _photo_uri(ada)

    change(ada)
    ada.save()

    assert Client().get(uri).status_code == 404


@pytest.mark.parametrize("given_as", [list, iter])
def test_a_save_of_the_photo_alone_saves_its_hash(user, given_as):
    """A save with update_fields also writes the hash and the URL."""
    ada = contact(user, photo=PNG)
    uri = _photo_uri(ada)

    ada.photo = JPEG
    ada.save(update_fields=given_as(["photo", "updated_at"]))

    ada.refresh_from_db()
    assert (ada.photo, ada.photo_hash) == (JPEG, photos.photo_hash(JPEG))
    assert Client().get(uri).status_code == 404


def test_an_https_url_in_capitals_is_kept(user):
    """The scheme of a URL is case-insensitive."""
    ada = contact(user, photo="HTTPS://cdn.example.org/ada.png")

    assert _photo_uri(ada) == "HTTPS://cdn.example.org/ada.png"


def test_a_null_photo_is_no_photo(user):
    """A null photo clears the photo, its hash and its URL."""
    ada = contact(user, photo=PNG)

    ada.photo = None
    ada.save()

    ada.refresh_from_db()
    assert (ada.photo, ada.photo_hash, ada.photo_url) == ("", "", "")


def test_a_photo_with_a_stale_hash_is_not_served(user):
    """The endpoint checks the hash of the stored photo, not the stored hash."""
    ada = contact(user, photo=PNG)
    uri = _photo_uri(ada)

    models.Contact.objects.filter(pk=ada.pk).update(photo=JPEG)

    assert Client().get(uri).status_code == 404


def test_a_deleted_contact_gets_a_404(user):
    """The row is gone: so is its photo."""
    ada = contact(user, photo=PNG)
    uri = _photo_uri(ada)

    ada.delete()

    assert Client().get(uri).status_code == 404


def _overlay(user, **fields):
    synced = contact(org=user.organization, source="ldap", external_id="1", photo=PNG)
    overlay = models.Contact(
        owner=user,
        organization=user.organization,
        scope=Scope.PERSONAL,
        overlay_of=synced,
        **fields,
    )
    overlay.save()
    return synced, overlay


def test_an_overlay_shows_the_photo_of_its_parent(user):
    """The URL names the overlay, and serves the photo of its parent."""
    synced, overlay = _overlay(user, full_name="Ada", overridden_fields=["full_name"])

    grant = photos.unsign(_photo_uri(overlay).split("/")[-2])

    assert grant.contact_id == str(overlay.pk)
    assert grant.photo_hash == synced.photo_hash
    assert Client().get(_photo_uri(overlay)).content == PNG_BYTES


def test_an_overlay_shows_the_photo_of_a_trashed_parent(user):
    """The overlay stays visible when its parent is in the trash."""
    synced, overlay = _overlay(user, full_name="Ada", overridden_fields=["full_name"])
    synced.deleted_at = timezone.now()
    synced.save()
    overlay.refresh_from_db()

    assert Client().get(_photo_uri(overlay)).content == PNG_BYTES


def test_a_new_photo_of_the_parent_ends_the_url_of_the_overlay(user):
    """The URL of an overlay is for the photo of the parent it was signed for."""
    synced, overlay = _overlay(user, full_name="Ada", overridden_fields=["full_name"])
    uri = _photo_uri(overlay)
    synced.photo = JPEG
    synced.save()

    assert Client().get(uri).status_code == 404


def test_an_overlay_shows_its_own_photo(user):
    """An overlay that overrides the photo links to its own."""
    _synced, overlay = _overlay(user, photo=JPEG, overridden_fields=["photo"])

    grant = photos.unsign(_photo_uri(overlay).split("/")[-2])

    assert grant.contact_id == str(overlay.pk)
    assert Client().get(_photo_uri(overlay))["Content-Type"] == "image/jpeg"


def test_an_overlay_that_removes_the_photo_shows_none(user):
    """An overridden empty photo hides the photo of the parent."""
    _synced, overlay = _overlay(user, photo="", overridden_fields=["photo"])

    assert "media" not in jscontact.contact_card(overlay)
