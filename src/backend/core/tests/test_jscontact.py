"""Contacts and groups as JSContact cards (core.services.jscontact)."""

from django.conf import settings
from django.test import override_settings

import pytest

from core import factories, models
from core.enums import Scope
from core.services import jscontact, photos

pytestmark = pytest.mark.django_db


def _contact(**fields):
    fields.setdefault("emails", [{"type": "work", "value": "ada@example.org"}])
    return factories.ContactFactory(**fields)


def test_a_card_has_the_required_properties():
    """@type, version and uid are always there; kind says what it is."""
    contact = _contact(full_name="Ada Lovelace")

    card = jscontact.contact_card(contact)

    assert card["@type"] == "Card"
    assert card["version"] == "1.0"
    assert card["uid"] == f"urn:uuid:{contact.pk}"
    assert card["kind"] == "individual"


@pytest.mark.parametrize(
    ("kind", "card_kind"),
    [("org", "org"), ("individual", "individual"), ("", "individual")],
)
def test_the_card_kind_is_the_contact_kind(kind, card_kind):
    """A structure is of kind org; any other contact is of kind individual."""
    card = jscontact.contact_card(_contact(full_name="Médiathèque", kind=kind))

    assert card["kind"] == card_kind


@pytest.mark.parametrize(
    ("parent_kind", "overlay_kind", "overridden", "card_kind"),
    [
        ("org", "", [], "org"),
        ("org", "individual", ["kind"], "individual"),
        ("", "org", ["kind"], "org"),
    ],
)
def test_an_overlay_card_has_the_kind_the_user_sees(
    parent_kind, overlay_kind, overridden, card_kind
):
    """An overlay reads the kind of its parent, unless it overrides it."""
    user = factories.UserFactory()
    synced = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        scope=Scope.ORGANIZATION,
        full_name="Médiathèque",
        kind=parent_kind,
        source="ldap",
        external_id="1",
    )
    overlay = models.Contact(
        owner=user,
        organization=user.organization,
        overlay_of=synced,
        full_name="Médiathèque",
        kind=overlay_kind,
        overridden_fields=overridden,
    )
    overlay.save()

    assert jscontact.contact_card(overlay)["kind"] == card_kind


def test_a_correspondent_card_is_of_kind_individual():
    """A collected address is of kind individual."""
    user = factories.UserFactory()
    correspondent = models.Correspondent.objects.create(
        user=user, value="mediatheque@brigny.example"
    )

    assert jscontact.correspondent_card(correspondent)["kind"] == "individual"


def test_the_name_has_its_full_form_and_its_parts():
    """name.full is the displayed name; the stored parts are components."""
    contact = _contact(
        full_name="Dr Ada King Lovelace",
        honorific_prefix="Dr",
        given_name="Ada",
        middle_name="King",
        family_name="Lovelace",
        honorific_suffix="PhD",
        nickname="Countess",
        form_of_address="ms",
    )

    card = jscontact.contact_card(contact)

    assert card["name"] == {
        "full": "Dr Ada King Lovelace",
        "components": [
            {"kind": "title", "value": "Ms"},
            {"kind": "title", "value": "Dr"},
            {"kind": "given", "value": "Ada"},
            {"kind": "given2", "value": "King"},
            {"kind": "surname", "value": "Lovelace"},
            {"kind": "credential", "value": "PhD"},
        ],
    }
    assert card["nicknames"] == {"k1": {"name": "Countess"}}
    assert card["numerique.gouv.fr:formOfAddress"] == "ms"
    # The form of address gives no grammatical gender.
    assert "speakToAs" not in card


def test_emails_are_keyed_with_contexts_labels_and_a_preferred_one():
    """work and home become contexts, other types labels; the first is pref 1."""
    contact = _contact(
        emails=[
            {"type": "work", "value": "ada@work.example"},
            {"type": "home", "value": "ada@home.example"},
            {"type": "other", "value": "ada@other.example"},
            {"type": "school", "value": "ada@school.example"},
            {"type": "", "value": ""},
        ]
    )

    assert jscontact.contact_card(contact)["emails"] == {
        "e1": {"address": "ada@work.example", "contexts": {"work": True}, "pref": 1},
        "e2": {"address": "ada@home.example", "contexts": {"private": True}},
        "e3": {"address": "ada@other.example"},
        "e4": {"address": "ada@school.example", "label": "school"},
    }


def test_company_department_title_and_photo():
    """Organization with its unit, job title, and an https photo."""
    contact = _contact(
        company="Mairie de Brigny",
        department="Service technique",
        job_title="Directrice",
        photo="https://cdn.example/ada.png",
    )

    card = jscontact.contact_card(contact)

    assert card["organizations"] == {
        "o1": {"name": "Mairie de Brigny", "units": [{"name": "Service technique"}]}
    }
    assert card["titles"] == {"t1": {"kind": "title", "name": "Directrice"}}
    assert card["media"] == {
        "m1": {"kind": "photo", "uri": "https://cdn.example/ada.png"}
    }


def test_an_inline_photo_gets_a_signed_url():
    """A photo stored in Contacts links to the photo endpoint."""
    contact = _contact(photo="data:image/png;base64,iVBORw0KGgo=")

    uri = jscontact.contact_card(contact)["media"]["m1"]["uri"]

    prefix = f"{settings.APP_URL}/external_api/v1.0/photos/"
    assert uri.startswith(prefix)
    grant = photos.unsign(uri.removeprefix(prefix).removesuffix("/"))
    assert (grant.contact_id, grant.photo_hash) == (str(contact.pk), contact.photo_hash)


@override_settings(APP_URL="")
def test_without_app_url_an_inline_photo_is_left_out():
    """A photo stored in Contacts has no URL without APP_URL."""
    inline = _contact(photo="data:image/png;base64,iVBORw0KGgo=")
    linked = _contact(photo="https://cdn.example/ada.png")

    assert "media" not in jscontact.contact_card(inline)
    assert (
        jscontact.contact_card(linked)["media"]["m1"]["uri"]
        == "https://cdn.example/ada.png"
    )


def test_empty_properties_are_left_out():
    """A property with nothing to say is absent."""
    contact = _contact(full_name="Ada")

    card = jscontact.contact_card(contact)

    for absent in (
        "nicknames",
        "numerique.gouv.fr:formOfAddress",
        "organizations",
        "titles",
        "media",
    ):
        assert absent not in card
    assert "components" not in card["name"]


def test_vendor_properties_say_whose_book_and_where_from():
    """scope and source, with the configured prefix."""
    user = factories.UserFactory()
    shared = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        scope=Scope.ORGANIZATION,
        source="ldap",
        external_id="1",
        emails=[{"type": "work", "value": "ada@example.org"}],
    )

    card = jscontact.contact_card(shared)

    assert card["numerique.gouv.fr:scope"] == "organization"
    assert card["numerique.gouv.fr:source"] == "ldap"


def test_a_personal_contact_has_the_personal_scope():
    """A contact in the user's own address book has the scope personal."""
    card = jscontact.contact_card(_contact())

    assert card["numerique.gouv.fr:scope"] == "personal"


@override_settings(JSCONTACT_VENDOR_PREFIX="suite.example")
def test_the_vendor_prefix_comes_from_the_settings():
    """JSCONTACT_VENDOR_PREFIX names every vendor property."""
    card = jscontact.contact_card(_contact())

    assert card["suite.example:scope"] == "personal"
    assert not [key for key in card if key.startswith("numerique.gouv.fr:")]


def test_an_overlay_shows_merged_under_its_own_uid():
    """An overlay's card reads the fields it doesn't override from its parent."""
    user = factories.UserFactory()
    synced = factories.ContactFactory(
        owner=None,
        organization=user.organization,
        scope=Scope.ORGANIZATION,
        full_name="Claire Dubois",
        job_title="Agent",
        source="ldap",
        external_id="1",
        emails=[{"type": "work", "value": "claire@brigny.example"}],
    )
    overlay = models.Contact(
        owner=user,
        organization=user.organization,
        overlay_of=synced,
        full_name="Claire D.",
        overridden_fields=["full_name"],
    )
    overlay.save()

    card = jscontact.contact_card(overlay)

    assert card["uid"] == f"urn:uuid:{overlay.pk}"
    assert card["name"]["full"] == "Claire D."
    assert card["emails"]["e1"]["address"] == "claire@brigny.example"
    assert card["titles"]["t1"]["name"] == "Agent"


@pytest.mark.parametrize(
    ("owned", "scope"),
    [(False, Scope.ORGANIZATION), (True, Scope.PERSONAL)],
    ids=["organization-contact", "synced-personal-contact"],
)
def test_an_overlay_has_the_scope_of_its_parent(owned, scope):
    """An overlay is in the address book of the contact that it overlays."""
    user = factories.UserFactory()
    synced = factories.ContactFactory(
        owner=user if owned else None,
        organization=user.organization,
        scope=scope,
        source="ldap",
        external_id="1",
    )
    overlay = models.Contact(
        owner=user,
        organization=user.organization,
        overlay_of=synced,
        full_name="Claire D.",
        overridden_fields=["full_name"],
    )
    overlay.save()

    card = jscontact.contact_card(overlay)

    assert card["numerique.gouv.fr:scope"] == scope


def test_a_group_card():
    """A group: kind group, its address if any, its members counted."""
    group = factories.ContactGroupFactory(name="Team", email="team@example.org")
    group.members_count = 4

    assert jscontact.group_card(group) == {
        "@type": "Card",
        "version": "1.0",
        "uid": f"urn:uuid:{group.pk}",
        "kind": "group",
        "name": {"full": "Team"},
        "emails": {"e1": {"address": "team@example.org", "pref": 1}},
        "numerique.gouv.fr:scope": "personal",
        "numerique.gouv.fr:source": "",
        "numerique.gouv.fr:membersCount": 4,
    }


def test_an_organization_group_has_the_organization_scope():
    """A group shared with the organization has the scope organization."""
    user = factories.UserFactory()
    group = factories.ContactGroupFactory(
        owner=None, organization=user.organization, scope=Scope.ORGANIZATION
    )

    card = jscontact.group_card(group)

    assert card["numerique.gouv.fr:scope"] == "organization"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            "urn:uuid:79aa8714-94af-4ea5-8fc3-55673153af3e",
            "79aa8714-94af-4ea5-8fc3-55673153af3e",
        ),
        (
            "URN:UUID:79aa8714-94af-4ea5-8fc3-55673153af3e",
            "79aa8714-94af-4ea5-8fc3-55673153af3e",
        ),
        (
            "79aa8714-94af-4ea5-8fc3-55673153af3e",
            "79aa8714-94af-4ea5-8fc3-55673153af3e",
        ),
        ("", ""),
    ],
)
def test_a_uid_parses_back_to_the_row_id(value, expected):
    """A card uid gives back the row id (a bare UUID is accepted too)."""
    assert jscontact.parse_uid(value) == expected
