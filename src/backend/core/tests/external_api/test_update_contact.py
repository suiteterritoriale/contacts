"""PATCH /external_api/v1.0/contacts/{uid}/: change a contact with a partial card."""

import threading
import time

from django.db import connection, transaction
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
    bob = contact(user, full_name="Bob", emails=("bob@example.org",))

    response = _patch(api, bob, {"name": {"full": "Robert Martin"}})

    assert response.status_code == 200
    bob.refresh_from_db()
    assert (bob.full_name, bob.updated_by) == ("Robert Martin", user)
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


def test_a_contact_without_an_address_keeps_a_name(api, user):
    """The name of a contact without an address can't be cleared."""
    bob = contact(user, full_name="Bob", emails=())

    response = _patch(api, bob, {"name": None})

    assert response.status_code == 400
    assert response.json()["errors"] == [
        {
            "attr": "name",
            "code": "invalid",
            "detail": "A contact needs a name or an email address.",
        }
    ]


def test_a_contact_without_a_name_shows_its_first_address(api, user):
    """A cleared name gives the first address as the name."""
    bob = contact(user, full_name="Bob", emails=("bob@example.org",))

    response = _patch(api, bob, {"name": None})

    assert response.status_code == 200
    assert response.json()["name"] == {"full": "bob@example.org"}
    bob.refresh_from_db()
    assert bob.full_name == ""


@pytest.mark.parametrize("stored", ["", "Bob", "old@example.org"])
def test_an_address_as_the_full_name_shows_the_first_address(api, user, stored):
    """An address in name.full is not a name, whatever the stored name."""
    bob = contact(user, full_name=stored, emails=("old@example.org",))
    body = {
        "name": {"full": "old@example.org"},
        "emails": {"e1": {"address": "new@example.org"}},
    }

    for _ in range(2):
        response = _patch(api, bob, body)
        assert response.status_code == 200
        assert response.json()["name"] == {"full": "new@example.org"}
    bob.refresh_from_db()
    assert bob.full_name == ""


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
    assert vendor(response.json(), "scope") == "organization"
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
    """The row is locked before it is changed."""
    bob = contact(user, full_name="Bob")

    with CaptureQueriesContext(connection) as queries:
        assert _patch(api, bob, {"name": {"full": "Robert"}}).status_code == 200

    assert any(
        "FOR NO KEY UPDATE" in query["sql"]
        and models.Contact._meta.db_table in query["sql"]
        for query in queries.captured_queries
    )


def test_the_contact_is_locked_before_the_overlay_is_made(api, user):
    """The shared row is locked before its overlay is made.

    A concurrent trash of the shared row then waits, or the change gets a 404.
    """
    shared = contact(org=user.organization, full_name="Bob")
    table = models.Contact._meta.db_table

    with CaptureQueriesContext(connection) as queries:
        assert _patch(api, shared, {"name": {"full": "Robert"}}).status_code == 200

    sql = [query["sql"] for query in queries.captured_queries]
    insert = next(
        i for i, q in enumerate(sql) if q.startswith(f'INSERT INTO "{table}"')
    )
    locks = [
        i for i, q in enumerate(sql) if shared.pk.hex in q and "FOR NO KEY UPDATE" in q
    ]
    assert locks[0] < insert


def test_the_parent_is_locked_before_the_overlay(api, user):
    """A change by the uid of an overlay locks the parent row first."""
    shared = contact(org=user.organization, full_name="Bob")
    overlay = shared.overlay_for(user)

    with CaptureQueriesContext(connection) as queries:
        assert _patch(api, overlay, {"name": {"full": "Robert"}}).status_code == 200

    locks = [
        query["sql"]
        for query in queries.captured_queries
        if "FOR NO KEY UPDATE" in query["sql"]
        and models.Contact._meta.db_table in query["sql"]
    ]
    assert shared.pk.hex in locks[0]
    assert '"photo"' not in locks[0]
    assert overlay.pk.hex in locks[1]


def test_a_trashed_overlay_is_not_found(api, user):
    """The user does not see a card whose overlay is in the trash."""
    shared = contact(org=user.organization, full_name="Bob")
    overlay = shared.overlay_for(user)
    overlay.deleted_at = timezone.now()
    overlay.save()

    assert _patch(api, shared, {"name": {"full": "Robert"}}).status_code == 404


def test_a_trashed_overlay_hides_the_contact_from_an_administrator(api, admin):
    """An administrator does not change a contact that they do not see."""
    shared = contact(org=admin.organization, full_name="Bob")
    overlay = shared.overlay_for(admin)
    overlay.deleted_at = timezone.now()
    overlay.save()

    assert _patch(api, shared, {"name": {"full": "Robert"}}).status_code == 404
    shared.refresh_from_db()
    assert shared.full_name == "Bob"


def _bob_martin(user, scope):
    """Bob Martin, with a stored full name, in *user*'s book or the organization's."""
    owner = {"org": user.organization} if scope == "organization" else {}
    return contact(
        None if owner else user,
        **owner,
        full_name="Bob Martin",
        given_name="Bob",
        family_name="Martin",
    )


_COMPONENTS = [
    {"kind": "given", "value": "Bob"},
    {"kind": "surname", "value": "Martin"},
]


@pytest.mark.parametrize("scope", ["personal", "organization"])
def test_the_current_name_parts_alone_write_nothing(api, user, scope):
    """The parts give the stored full name: no save and no overlay."""
    bob = _bob_martin(user, scope)
    seq = ContactChange.objects.get(contact_id=bob.pk).seq

    response = _patch(api, bob, {"name": {"components": _COMPONENTS}})

    assert response.status_code == 200
    assert card_id(response.json()) == str(bob.pk)
    assert not models.Contact.objects.filter(overlay_of=bob).exists()
    assert ContactChange.objects.get(contact_id=bob.pk).seq == seq


_ROB = [{"kind": "given", "value": "Rob"}, {"kind": "surname", "value": "Martin"}]


@pytest.mark.parametrize(
    ("scope", "body", "name"),
    [
        ("personal", {"name": {"components": _ROB}}, "Rob Martin"),
        ("organization", {"name": {"components": _ROB}}, "Rob Martin"),
        (
            "derived",
            {"name": {"full": "Bob Martin", "components": _ROB}},
            "Bob Martin",
        ),
        (
            "nameless",
            {
                "name": {"full": "bob@example.org"},
                "emails": {"e1": {"address": "robert@example.org"}},
            },
            "robert@example.org",
        ),
    ],
    ids=["parts", "parts-of-a-copy", "full-name-and-parts", "address"],
)
def test_a_repeated_patch_gives_the_same_name(api, user, scope, body, name):
    """The name depends only on the body. A full name wins over the parts."""
    rows = {"nameless": _nameless, "derived": _org_bob}
    bob = rows[scope](user) if scope in rows else _bob_martin(user, scope)

    for _ in range(2):
        response = _patch(api, bob, body)
        assert response.status_code == 200
        assert response.json()["name"]["full"] == name


def _org_bob(user):
    shared = contact(
        org=user.organization, full_name="", given_name="Bob", family_name="Martin"
    )
    shared.emails = [
        {"type": "other", "value": "bob@example.org"},
        {"type": "Home", "value": "bob@home.example"},
        {"type": "WORK", "value": "bob@work.example"},
    ]
    shared.job_title = "Chef"
    shared.save()
    return shared


def test_a_card_sent_back_writes_only_what_changed(api, user):
    """The overlay overrides only the changed field and keeps the live values."""
    shared = _org_bob(user)
    card = _patch(api, shared, {}).json()
    card["titles"] = {"t1": {"kind": "title", "name": "Directeur"}}

    response = _patch(api, shared, card)

    assert response.status_code == 200
    overlay = models.Contact.objects.get(owner=user, overlay_of=shared)
    assert overlay.overridden_fields == ["job_title"]
    shared.emails = [{"type": "other", "value": "robert@example.org"}]
    shared.save()
    card = _patch(api, overlay, {}).json()
    assert card["emails"] == {"e1": {"address": "robert@example.org", "pref": 1}}
    assert card["titles"]["t1"]["name"] == "Directeur"


@pytest.mark.parametrize(
    "body",
    [
        {"titles": {"t1": {"name": "Chef"}}},
        {"name": {"full": "Bob Martin"}},
        {
            "name": {
                "full": "Bob Martin",
                "components": [
                    {"kind": "given", "value": "Bob"},
                    {"kind": "surname", "value": "Martin"},
                ],
            }
        },
        {
            "emails": {
                "a": {"address": "bob@example.org"},
                "b": {"address": "bob@home.example", "contexts": {"private": True}},
                "c": {"address": "bob@work.example", "contexts": {"work": True}},
            }
        },
        {
            "emails": {
                "a": {"address": "bob@example.org", "label": "Other"},
                "b": {"address": "bob@home.example", "label": "Home"},
                "c": {"address": "bob@work.example", "label": "WORK"},
            }
        },
        {
            "emails": {
                "a": {"address": "bob@example.org"},
                "b": {"address": "bob@home.example", "label": "private"},
                "c": {"address": "bob@work.example", "label": "work"},
            }
        },
    ],
)
def test_a_body_with_the_current_values_writes_nothing(api, user, body):
    """Values equal to the card's: no overlay and no save."""
    shared = _org_bob(user)
    seq = ContactChange.objects.get(contact_id=shared.pk).seq

    response = _patch(api, shared, body)

    assert response.status_code == 200
    assert card_id(response.json()) == str(shared.pk)
    assert not models.Contact.objects.filter(overlay_of=shared).exists()
    assert ContactChange.objects.get(contact_id=shared.pk).seq == seq


@pytest.mark.parametrize("scope", ["personal", "organization"])
def test_a_full_name_alone_keeps_the_parts(api, user, scope):
    """Only the displayed name changes: the parts and the title stay."""
    bob = _bob_martin(user, scope)
    bob.form_of_address = "mr"
    bob.save()
    components = _patch(api, bob, {}).json()["name"]["components"]
    assert [part["kind"] for part in components] == ["title", "given", "surname"]

    for _ in range(2):
        response = _patch(api, bob, {"name": {"full": "Robert Durand"}})

        assert response.status_code == 200
        assert response.json()["name"] == {
            "full": "Robert Durand",
            "components": components,
        }
    if scope == "organization":
        overlay = models.Contact.objects.get(owner=user, overlay_of=bob)
        assert overlay.overridden_fields == ["full_name"]


@pytest.mark.parametrize("full", ["", "Bob Martin", "bob@example.org"])
def test_a_full_name_alone_can_go_back_to_the_parts(api, user, full):
    """No name, the name of the parts or an address: the parts give the name."""
    bob = _bob_martin(user, "personal")
    bob.full_name = "Bobby"
    bob.save()

    response = _patch(api, bob, {"name": {"full": full}})

    assert response.status_code == 200
    assert response.json()["name"] == {"full": "Bob Martin", "components": _COMPONENTS}


@pytest.mark.parametrize("name", [None, {"full": "Bob", "components": []}])
def test_a_name_without_parts_clears_them(api, user, name):
    """null and an empty list of components clear the parts."""
    bob = contact(
        user,
        full_name="Bob Martin",
        given_name="Bob",
        family_name="Martin",
        form_of_address="mr",
        emails=("bob@example.org",),
    )

    response = _patch(api, bob, {"name": name})

    assert response.status_code == 200
    assert "components" not in response.json()["name"]
    bob.refresh_from_db()
    assert (bob.given_name, bob.family_name, bob.form_of_address) == ("", "", "")


def test_a_changed_part_keeps_the_composed_name_of_an_overlay_live(api, user):
    """The overlay does not store the composed name: later parent changes show."""
    shared = _org_bob(user)

    response = _patch(
        api,
        shared,
        {
            "name": {
                "full": "Robert Martin",
                "components": [
                    {"kind": "given", "value": "Robert"},
                    {"kind": "surname", "value": "Martin"},
                ],
            }
        },
    )

    assert response.status_code == 200
    overlay = models.Contact.objects.get(owner=user, overlay_of=shared)
    assert overlay.overridden_fields == ["given_name"]
    shared.family_name = "Durand"
    shared.save()
    overlay.refresh_from_db()
    assert overlay.display_name == "Robert Durand"


def _nameless(user):
    return contact(user, full_name="", emails=("bob@example.org",))


def test_a_nameless_card_sent_back_writes_nothing(api, user):
    """The address shown as the name does not become the name."""
    bob = _nameless(user)
    seq = ContactChange.objects.get(contact_id=bob.pk).seq
    card = _patch(api, bob, {}).json()
    assert card["name"] == {"full": "bob@example.org"}

    assert _patch(api, bob, card).status_code == 200

    bob.refresh_from_db()
    assert bob.full_name == ""
    assert ContactChange.objects.get(contact_id=bob.pk).seq == seq


@pytest.mark.parametrize(
    ("scope", "emails"),
    [
        ("personal", ("bob@example.org",)),
        ("organization", ("bob@example.org",)),
        ("personal", ()),
    ],
    ids=["personal", "organization", "no-address"],
)
def test_an_address_stored_as_the_name_sent_back_writes_nothing(
    api, user, scope, emails
):
    """The stored full name sent back unchanged is kept, also an address."""
    owner = {"org": user.organization} if scope == "organization" else {}
    bob = contact(
        None if owner else user, **owner, full_name="bob@example.org", emails=emails
    )
    seq = ContactChange.objects.get(contact_id=bob.pk).seq
    card = _patch(api, bob, {}).json()

    response = _patch(api, bob, card)

    assert response.status_code == 200
    assert card_id(response.json()) == str(bob.pk)
    assert response.json()["name"] == {"full": "bob@example.org"}
    assert not models.Contact.objects.filter(overlay_of=bob).exists()
    bob.refresh_from_db()
    assert bob.full_name == "bob@example.org"
    assert ContactChange.objects.get(contact_id=bob.pk).seq == seq


def test_a_nameless_contact_shows_its_new_address(api, user):
    """A card sent back with a new address shows this address as the name."""
    bob = _nameless(user)
    card = _patch(api, bob, {}).json()
    card["emails"] = {"e1": {"address": "robert@example.org"}}

    response = _patch(api, bob, card)

    assert response.status_code == 200
    assert response.json()["name"] == {"full": "robert@example.org"}
    bob.refresh_from_db()
    assert bob.full_name == ""


@pytest.mark.parametrize("address", ["robert@example.org", "Robert@Example.org"])
def test_a_nameless_contact_takes_its_new_address_as_name(api, user, address):
    """The new address, sent as the name with it, stays a derived name."""
    bob = _nameless(user)

    response = _patch(
        api,
        bob,
        {
            "name": {"full": "robert@example.org"},
            "emails": {"e1": {"address": address}},
        },
    )

    assert response.status_code == 200
    bob.refresh_from_db()
    assert bob.full_name == ""
    _patch(api, bob, {"emails": {"e1": {"address": "rob@example.org"}}})
    bob.refresh_from_db()
    assert bob.display_name == "rob@example.org"


def test_an_address_that_replaces_the_parts_is_not_stored(api, user):
    """Without the parts, an address as the full name shows the first address."""
    bob = contact(user, full_name="", given_name="Bob", emails=("bob@example.org",))

    response = _patch(api, bob, {"name": {"full": "bob@example.org", "components": []}})

    assert response.status_code == 200
    bob.refresh_from_db()
    assert (bob.full_name, bob.given_name) == ("", "")
    assert bob.display_name == "bob@example.org"


def test_a_nameless_contact_keeps_its_last_address(api, user):
    """Without a name and an address, a contact would show its id."""
    bob = _nameless(user)

    response = _patch(api, bob, {"emails": None})

    assert response.status_code == 400
    assert _error_attrs(response) == {"emails"}
    bob.refresh_from_db()
    assert bob.email_values == ["bob@example.org"]


def test_new_components_replace_an_imported_honorific(api, user):
    """A prefix that the card shows as a form of address goes with the parts."""
    bob = contact(user, full_name="Bob", honorific_prefix="Mr")

    response = _patch(api, bob, {"name": {"full": "Robert", "components": []}})

    assert response.status_code == 200
    assert response.json()["name"] == {"full": "Robert"}
    bob.refresh_from_db()
    assert (bob.honorific_prefix, bob.form_of_address) == ("", "")


def test_an_honorific_sent_back_writes_nothing(api, user):
    """A card sent back unchanged keeps the imported prefix as it is."""
    bob = contact(user, full_name="Bob", honorific_prefix="Mr")
    seq = ContactChange.objects.get(contact_id=bob.pk).seq

    assert _patch(api, bob, _patch(api, bob, {}).json()).status_code == 200

    bob.refresh_from_db()
    assert (bob.honorific_prefix, bob.form_of_address) == ("Mr", "")
    assert ContactChange.objects.get(contact_id=bob.pk).seq == seq


@pytest.mark.parametrize(
    ("body", "prop"),
    [
        ({"name": {}}, "name"),
        ({"name": {"Full": "Bob"}}, "name"),
        ({"name": {"full": "Bob", "components": {}}}, "name"),
        ({"name": {"full": "Bob", "components": None}}, "name"),
        (
            {
                "name": {
                    "full": "Bob",
                    "components": [{"kind": "surname2", "value": "B"}],
                }
            },
            "name",
        ),
        ({"organizations": {"o1": {"name": "Acme", "units": {}}}}, "organizations"),
        ({"titles": {"t1": {"kind": "title"}}}, "titles"),
        ({"titles": {"t1": {}}}, "titles"),
        ({"organizations": {"o1": {"name": "Acme", "units": [{}]}}}, "organizations"),
        ({"organizations": {"o1": {}}}, "organizations"),
        (
            {
                "emails": {
                    "e1": {"address": "bob@example.org", "contexts": {"work": "false"}}
                }
            },
            "emails",
        ),
        (
            {"emails": {"e1": {"address": "bob@example.org", "contexts": []}}},
            "emails",
        ),
        ({"emails": {"e1": {"address": "bob@example.org", "pref": 0}}}, "emails"),
        ({"emails": {"e1": {"address": "bob@example.org", "pref": 101}}}, "emails"),
    ],
)
def test_a_malformed_value_is_refused(api, user, body, prop):
    """A value of the wrong shape is a 400, not an empty value."""
    bob = contact(user, full_name="Bob", given_name="Bob")
    bob.department = "Ventes"
    bob.job_title = "Chef"
    bob.save()

    response = _patch(api, bob, body)

    assert response.status_code == 400
    assert _error_attrs(response) == {prop}
    bob.refresh_from_db()
    assert (bob.given_name, bob.department, bob.job_title) == ("Bob", "Ventes", "Chef")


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


def _wait_for_a_blocked_query():
    """Return when another connection waits for a lock of this one."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks WHERE NOT granted"
                " AND pg_backend_pid() = ANY(pg_blocking_pids(pid))"
            )
            if cursor.fetchone()[0]:
                return
        time.sleep(0.02)
    pytest.fail("The change does not wait for the other transaction.")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("write", ["membership", "overlay"])
def test_a_change_during_an_insert_that_refers_to_the_contact(api, user, write):
    """The change waits for the other transaction, without a deadlock."""
    bob = _bob_martin(user, "organization")
    group = factories.ContactGroupFactory(owner=user)
    statuses = []

    def change():
        try:
            response = _patch(api, bob, {"name": {"full": "Bobby"}})
            statuses.append(response.status_code)
        finally:
            connection.close()

    thread = threading.Thread(target=change)
    with transaction.atomic():
        if write == "membership":
            models.ContactGroupMembership.objects.create(group=group, contact=bob)
        else:
            bob.overlay_for(user)
        thread.start()
        _wait_for_a_blocked_query()
    thread.join(10)

    assert statuses == [200]
    assert models.Contact.objects.get(overlay_of=bob).display_name == "Bobby"
