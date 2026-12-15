"""Partial JSContact cards to contact fields (core.services.jscontact_patch)."""

from django.core.exceptions import ValidationError

import pytest

from core import factories, models
from core.services import jscontact, jscontact_patch
from core.services.exports import form_of_address_abbreviation

pytestmark = pytest.mark.django_db


def _card(contact, **kwargs):
    return jscontact.contact_card(
        contact, absolute_uri=lambda path: f"https://contacts.example{path}", **kwargs
    )


def _round_trip(card):
    """*card* written on a new contact, then read again as a card."""
    contact = factories.ContactFactory(emails=[])
    for field, value in jscontact_patch.contact_fields(card).items():
        setattr(contact, field, value)
    contact.save()
    return _card(models.Contact.objects.get(pk=contact.pk), detailed=True)


def _without_identity(card):
    return {
        key: value
        for key, value in card.items()
        if key not in ("@type", "version", "uid", "kind")
        and not key.endswith((":isOrg", ":source"))
    }


def test_a_full_card_comes_back_the_same():
    """card -> contact -> card gives the same card."""
    card = {
        "name": {
            "full": "Dr Ada King Lovelace",
            "components": [
                {"kind": "title", "value": form_of_address_abbreviation("ms")},
                {"kind": "title", "value": "Dr"},
                {"kind": "given", "value": "Ada"},
                {"kind": "given2", "value": "King"},
                {"kind": "surname", "value": "Lovelace"},
                {"kind": "credential", "value": "PhD"},
            ],
        },
        "nicknames": {"k1": {"name": "Countess"}},
        "emails": {
            "e1": {
                "address": "ada@work.example",
                "contexts": {"work": True},
                "pref": 1,
            },
            "e2": {"address": "ada@home.example", "contexts": {"private": True}},
            "e3": {"address": "ada@school.example", "label": "school"},
            "e4": {"address": "ada@other.example"},
        },
        "phones": {
            "p1": {
                "number": "+33 6 12 34 56 78",
                "features": {"mobile": True},
                "pref": 1,
            },
            "p2": {"number": "+33 1 23 45 67 89", "contexts": {"work": True}},
        },
        "addresses": {
            "a1": {
                "full": "1 rue de la Paix\n75002 Paris",
                "contexts": {"private": True},
                "pref": 1,
            }
        },
        "links": {"l1": {"uri": "https://ada.example.org", "label": "blog", "pref": 1}},
        "organizations": {
            "o1": {"name": "Analytical Engines", "units": [{"name": "R&D"}]}
        },
        "titles": {"t1": {"kind": "title", "name": "Mathematician"}},
        "numerique.gouv.fr:formOfAddress": "ms",
    }

    assert _without_identity(_round_trip(card)) == card


def test_a_contact_comes_back_the_same():
    """contact -> card -> contact keeps the fields the card shows."""
    contact = factories.ContactFactory(
        full_name="Ada Lovelace",
        given_name="Ada",
        family_name="Lovelace",
        form_of_address="ms",
        emails=[{"type": "work", "value": "ada@example.org"}],
        phones=[{"type": "cell", "value": "+33 6"}, {"type": "home", "value": "+33 1"}],
        urls=[{"type": "", "value": "ada.example.org"}],
        company="Engines",
        job_title="Analyst",
    )

    fields = jscontact_patch.contact_fields(_card(contact, detailed=True))

    for field, value in fields.items():
        assert getattr(contact, field) == value, field


def test_the_preferred_entry_comes_first():
    """Entries go in pref order; entries without pref come last, in map order."""
    fields = jscontact_patch.contact_fields(
        {
            "emails": {
                "x": {"address": "c@example.org"},
                "y": {"address": "b@example.org", "pref": 2},
                "z": {"address": "a@example.org", "pref": 1},
            }
        }
    )

    assert [entry["value"] for entry in fields["emails"]] == [
        "a@example.org",
        "b@example.org",
        "c@example.org",
    ]


def test_null_clears_a_property():
    """null gives the empty value of the fields of the property."""
    fields = jscontact_patch.contact_fields(
        {"phones": None, "organizations": None, "titles": None, "nicknames": None}
    )

    assert fields == {
        "phones": [],
        "company": "",
        "department": "",
        "job_title": "",
        "nickname": "",
    }


def test_the_vendor_form_of_address_wins_over_the_name():
    """formOfAddress sets the form of address, whatever the name title says."""
    fields = jscontact_patch.contact_fields(
        {
            "numerique.gouv.fr:formOfAddress": "mr",
            "name": {"full": "Ada", "components": [{"kind": "title", "value": "Mme"}]},
        }
    )

    assert fields["form_of_address"] == "mr"
    assert fields["honorific_prefix"] == ""


def test_read_only_properties_are_ignored():
    """A card read before can be sent back: its read-only properties are ignored."""
    contact = factories.ContactFactory(full_name="Ada")

    fields = jscontact_patch.contact_fields(_card(contact))

    assert "uid" not in fields
    assert fields["full_name"] == "Ada"


@pytest.mark.parametrize(
    ("patch", "errors"),
    [
        ({"notes": {}}, {"notes": ["Contacts does not store this property."]}),
        ({"emails": []}, {"emails": ["Must be an object of objects, keyed by id."]}),
        (
            {"titles": {"t1": {"name": "A"}, "t2": {"name": "B"}}},
            {"titles": ["Contacts keeps only one."]},
        ),
        (
            {"emails": {"e1": {"address": "a@example.org", "pref": "1"}}},
            {"emails": ["pref must be an integer."]},
        ),
        (
            {"numerique.gouv.fr:formOfAddress": "dr"},
            {"numerique.gouv.fr:formOfAddress": ["Use one of: mr, ms; or null."]},
        ),
    ],
)
def test_a_card_of_the_wrong_shape_is_refused(patch, errors):
    """Errors come by card property."""
    with pytest.raises(ValidationError) as exc:
        jscontact_patch.contact_fields(patch)

    assert exc.value.message_dict == errors


def test_serializer_errors_go_under_the_card_property_and_entry_id():
    """A field error of the contact serializer goes under the property and id."""
    patch = {
        "emails": {"a": {"address": "x", "pref": 2}, "b": {"address": "", "pref": 1}}
    }

    errors = jscontact_patch.card_errors(
        {"emails": [{"value": ["blank"]}, {}], "full_name": ["A name is required."]},
        patch,
    )

    assert errors == {
        "emails": {"b": {"value": ["blank"]}},
        "name": ["A name is required."],
    }
