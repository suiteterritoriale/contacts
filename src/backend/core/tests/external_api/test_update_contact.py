"""PATCH /external_api/v1.0/contacts/{uid}/: change a contact with a partial card."""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

import pytest

from core import factories, models
from core.entitlements.backends.local import LocalEntitlementsBackend

from carddav.models import ContactChange

from .conftest import card_id, contact, uid, vendor

pytestmark = pytest.mark.django_db


def _error_attrs(response):
    return {error["attr"] for error in response.json()["errors"]}


def _patch(api, row_or_uid, body):
    target = row_or_uid if isinstance(row_or_uid, str) else uid(row_or_uid)
    return api.patch(f"/external_api/v1.0/contacts/{target}/", body, format="json")


@pytest.fixture(name="admin")
def fixture_admin(monkeypatch, user):
    """Make *user* an administrator of their organization."""

    def entitlements(self, user_sub, user_email, user_info=None, force_refresh=False):  # pylint: disable=unused-argument
        return {"can_access": True, "is_admin": user_sub == user.sub}

    monkeypatch.setattr(LocalEntitlementsBackend, "get_user_entitlements", entitlements)
    return user


def test_the_name_is_changed(api, user):
    """A new name replaces the old one, and the merged card comes back."""
    bob = contact(user, full_name="Bob", given_name="Bob", emails=("bob@example.org",))

    response = _patch(api, bob, {"name": {"full": "Robert Martin"}})

    assert response.status_code == 200
    bob.refresh_from_db()
    assert (bob.full_name, bob.given_name, bob.updated_by) == (
        "Robert Martin",
        "",
        user,
    )
    card = response.json()
    assert card["uid"] == uid(bob)
    assert card["name"] == {"full": "Robert Martin"}
    assert card["emails"] == {
        "e1": {"address": "bob@example.org", "contexts": {"work": True}, "pref": 1}
    }


def test_given_properties_replace_and_absent_ones_stay(api, user):
    """A property in the body replaces the old value whole; others stay."""
    bob = contact(user, full_name="Bob", emails=("bob@example.org", "b@example.org"))
    bob.company = "Acme"
    bob.save()

    response = _patch(
        api,
        bob,
        {
            "emails": {"e1": {"address": "new@example.org"}},
            "titles": {"t1": {"name": "Chef"}},
        },
    )

    assert response.status_code == 200
    bob.refresh_from_db()
    assert bob.emails == [{"type": "", "value": "new@example.org"}]
    assert bob.job_title == "Chef"
    assert (bob.full_name, bob.company) == ("Bob", "Acme")


def test_null_clears_a_property(api, user):
    """null clears the property."""
    bob = contact(user, full_name="Bob", job_title="Chef")

    response = _patch(api, bob, {"titles": None, "emails": None})

    assert response.status_code == 200
    bob.refresh_from_db()
    assert (bob.job_title, bob.emails) == ("", [])
    assert "titles" not in response.json()


def test_the_web_api_validation_applies(api, user):
    """Values go through the web API's checks; errors come by property and id."""
    bob = contact(user, full_name="Bob")

    bad_address = _patch(api, bob, {"emails": {"e1": {"address": "not an address"}}})
    bad_label = _patch(
        api,
        bob,
        {
            "emails": {
                "e1": {"address": "a@example.org"},
                "e2": {"address": "b@example.org", "label": "a b"},
            },
        },
    )

    assert (bad_address.status_code, bad_label.status_code) == (400, 400)
    assert _error_attrs(bad_address) == {"emails"}
    assert _error_attrs(bad_label) == {"emails.e2.type"}
    bob.refresh_from_db()
    assert bob.full_name == "Bob"


def test_a_name_is_still_required(api, user):
    """The name can't be cleared."""
    bob = contact(user, full_name="Bob")

    response = _patch(api, bob, {"name": None})

    assert response.status_code == 400
    assert response.json()["errors"] == [
        {"attr": "name", "code": "invalid", "detail": "A name is required."}
    ]


def test_an_unknown_property_is_refused(api, user):
    """A property Contacts doesn't store is a 400, not silently dropped."""
    bob = contact(user, full_name="Bob")

    response = _patch(api, bob, {"anniversaries": {}})

    assert response.status_code == 400
    assert _error_attrs(response) == {"anniversaries"}


@pytest.mark.parametrize(
    "target", ["urn:uuid:7f1e6c3b-9e1d-4a43-9d4e-8a1f8a1f8a1f", "not-a-uid"]
)
def test_an_unknown_uid_is_not_found(api, target):
    """An unknown or malformed uid answers 404."""
    assert _patch(api, target, {"name": {"full": "X"}}).status_code == 404


def test_a_colleagues_contact_is_not_found(api, user):
    """A colleague's personal contact is invisible: 404."""
    colleague = factories.UserFactory(organization=user.organization)
    theirs = contact(colleague, full_name="Bob")

    assert _patch(api, theirs, {"name": {"full": "X"}}).status_code == 404


def test_a_trashed_contact_is_not_found(api, user):
    """A contact in the trash answers 404."""
    bob = contact(user, full_name="Bob")
    bob.deleted_at = timezone.now()
    bob.save()

    assert _patch(api, bob, {"name": {"full": "X"}}).status_code == 404


def test_an_organization_contact_is_changed_in_an_overlay(api, user):
    """A user who is not an administrator changes their own copy."""
    shared = contact(
        org=user.organization, full_name="Bob", emails=("bob@example.org",)
    )

    response = _patch(api, shared, {"name": {"full": "Bobby"}})

    assert response.status_code == 200
    overlay = models.Contact.objects.get(owner=user, overlay_of=shared)
    assert card_id(response.json()) == str(overlay.pk)
    assert response.json()["name"] == {"full": "Bobby"}
    # Fields the patch didn't give still come from the shared row.
    assert overlay.overridden_fields == ["full_name"]
    assert response.json()["emails"]["e1"]["address"] == "bob@example.org"
    shared.refresh_from_db()
    assert shared.full_name == "Bob"

    # The same uid again changes the same overlay.
    assert _patch(api, shared, {"nicknames": {"k1": {"name": "B"}}}).status_code == 200
    assert models.Contact.objects.filter(overlay_of=shared).count() == 1


def test_an_administrator_changes_the_organization_contact(api, admin):
    """An administrator changes the organization's row itself."""
    shared = contact(org=admin.organization, full_name="Bob")

    response = _patch(api, shared, {"name": {"full": "Bobby"}})

    assert response.status_code == 200
    assert card_id(response.json()) == str(shared.pk)
    assert vendor(response.json(), "isOrg") is True
    shared.refresh_from_db()
    assert shared.full_name == "Bobby"
    assert not models.Contact.objects.filter(overlay_of=shared).exists()


def test_a_synced_contact_is_changed_in_an_overlay(api, user):
    """A synced row is read-only: the change goes in the user's overlay."""
    synced = contact(
        org=user.organization, full_name="Bob", source="directory", external_id="b"
    )

    response = _patch(api, synced, {"titles": {"t1": {"name": "Chef"}}})

    assert response.status_code == 200
    overlay = models.Contact.objects.get(owner=user, overlay_of=synced)
    assert overlay.job_title == "Chef"
    synced.refresh_from_db()
    assert synced.job_title == ""


def test_a_refused_change_creates_no_overlay(api, user):
    """An invalid body leaves no overlay behind."""
    shared = contact(org=user.organization, full_name="Bob")

    response = _patch(api, shared, {"emails": {"e1": {"address": "nope"}}})

    assert response.status_code == 400
    assert not models.Contact.objects.filter(overlay_of=shared).exists()


def test_a_change_moves_the_carddav_journal(api, user):
    """CardDAV clients see the change, as for a change in the web app."""
    bob = contact(user, full_name="Bob")
    seq = ContactChange.objects.get(contact_id=bob.pk).seq

    assert _patch(api, bob, {"name": {"full": "Robert"}}).status_code == 200

    assert ContactChange.objects.get(contact_id=bob.pk).seq > seq


def test_the_written_row_is_locked(api, user):
    """The row is read again under a lock before the write."""
    bob = contact(user, full_name="Bob")

    with CaptureQueriesContext(connection) as queries:
        assert _patch(api, bob, {"name": {"full": "Robert"}}).status_code == 200

    assert any(
        "FOR UPDATE" in query["sql"] and models.Contact._meta.db_table in query["sql"]
        for query in queries.captured_queries
    )


def test_a_contact_trashed_before_the_lock_is_not_found(api, user, monkeypatch):
    """A trash between the read and the lock gives 404.

    The trash runs in the request transaction here, so the 404 rolls it back.
    """
    bob = contact(user, full_name="Bob")
    is_writable = models.Contact.is_writable

    def trash_then_check(self, acting_user):
        models.Contact.objects.filter(pk=self.pk).update(deleted_at=timezone.now())
        return is_writable(self, acting_user)

    monkeypatch.setattr(models.Contact, "is_writable", trash_then_check)

    assert _patch(api, bob, {"name": {"full": "Robert"}}).status_code == 404
    bob.refresh_from_db()
    assert bob.full_name == "Bob"


@pytest.mark.parametrize("body", [{}, {"media": {}, "uid": "x"}])
def test_a_body_that_changes_nothing_writes_nothing(api, user, body):
    """No mapped property: no overlay, no save, the current card comes back."""
    shared = contact(org=user.organization, full_name="Bob")
    seq = ContactChange.objects.get(contact_id=shared.pk).seq

    response = _patch(api, shared, body)

    assert response.status_code == 200
    assert card_id(response.json()) == str(shared.pk)
    assert not models.Contact.objects.filter(overlay_of=shared).exists()
    assert ContactChange.objects.get(contact_id=shared.pk).seq == seq


def test_a_body_that_changes_nothing_shows_the_overlay(api, user):
    """With an overlay already there, the card of the overlay comes back."""
    shared = contact(org=user.organization, full_name="Bob")
    overlay = shared.overlay_for(user)

    response = _patch(api, shared, {})

    assert card_id(response.json()) == str(overlay.pk)


@pytest.mark.parametrize("kind", [["given"], {"a": 1}, 3])
def test_a_name_component_kind_that_is_not_text_is_refused(api, user, kind):
    """A kind that is not a string gives a 400 on name."""
    bob = contact(user, full_name="Bob")

    response = _patch(
        api, bob, {"name": {"full": "B", "components": [{"kind": kind, "value": "B"}]}}
    )

    assert response.status_code == 400
    assert _error_attrs(response) == {"name"}


@pytest.mark.parametrize("prop", ["phones", "addresses", "links"])
def test_phones_addresses_and_links_are_refused(api, user, prop):
    """This endpoint does not change them yet: a 400, and nothing changes."""
    bob = contact(user, full_name="Bob")

    response = _patch(api, bob, {"name": {"full": "Robert"}, prop: None})

    assert response.status_code == 400
    assert _error_attrs(response) == {prop}
    bob.refresh_from_db()
    assert bob.full_name == "Bob"
