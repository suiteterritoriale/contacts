"""Tests for the kind and the form of address of a vCard."""

# pylint: disable=missing-function-docstring

import pytest

from core import factories, models
from core.services.vcf_service import parse_one_card, parse_vcf, serialize_contacts

pytestmark = pytest.mark.django_db


def round_trip(fields):
    """Store *fields* as a contact, serialize it, parse it back."""
    user = factories.UserFactory()
    contact = models.Contact.objects.create(
        owner=user, organization=user.organization, **fields
    )
    output = serialize_contacts([contact])
    (card,), errors = parse_vcf(output)
    assert errors == 0
    return card, output


def _card(*lines):
    body = "".join(f"{line}\r\n" for line in lines)
    return f"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Brigny\r\n{body}END:VCARD\r\n"


@pytest.mark.parametrize(
    "line, kind",
    [
        ("KIND:org", "org"),
        ("KIND:Individual", "individual"),
        ("X-ABShowAs:COMPANY", "org"),
    ],
)
def test_kind_is_read_from_kind_and_apple_show_as(line, kind):
    (card,), _errors = parse_vcf(_card(line))
    assert card["kind"] == kind
    assert card["vcard_extra"] == {}


def test_an_unmodeled_kind_stays_a_raw_line():
    (card,), _errors = parse_vcf(_card("KIND:location"))
    assert card["kind"] == ""
    assert card["vcard_extra"] == {"KIND": ["KIND:location"]}


@pytest.mark.parametrize(
    ("lines", "kind", "kept"),
    [
        ((), None, {}),
        (("X-ABShowAs:PERSON",), "", {"X-ABSHOWAS": ["X-ABSHOWAS:PERSON"]}),
        (
            ("X-ABShowAs:PERSON", "X-ABShowAs:COMPANY"),
            "org",
            {"X-ABSHOWAS": ["X-ABSHOWAS:PERSON"]},
        ),
        (
            ("X-ABShowAs:COMPANY", "X-ABShowAs:PERSON"),
            "org",
            {"X-ABSHOWAS": ["X-ABSHOWAS:PERSON"]},
        ),
        (
            ("X-ABShowAs:COMPANY", "X-ABShowAs:COMPANY"),
            "org",
            {"X-ABSHOWAS": ["X-ABSHOWAS:COMPANY"]},
        ),
        (("KIND:location", "X-ABShowAs:COMPANY"), "", {"KIND": ["KIND:location"]}),
        (("X-ABShowAs:COMPANY", "KIND:individual"), "individual", {}),
        (("KIND:location", "KIND:org"), "", {"KIND": ["KIND:location", "KIND:org"]}),
    ],
)
def test_the_first_kind_line_wins_over_x_abshowas(lines, kind, kept):
    _is_group, fields, org = parse_one_card(_card(*lines))
    assert org.kind == kind
    assert fields["kind"] == (kind or "")
    assert fields["vcard_extra"] == kept


def test_an_org_card_writes_kind_and_apple_show_as():
    card, output = round_trip({"full_name": "Médiathèque de Brigny", "kind": "org"})
    assert "\r\nKIND:org\r\nX-ABShowAs:COMPANY\r\n" in output
    assert card["kind"] == "org"


def test_a_card_with_no_kind_writes_no_kind_line():
    card, output = round_trip({"full_name": "Ada"})
    assert "KIND" not in output
    assert "X-ABShowAs" not in output
    assert card["kind"] == ""


@pytest.mark.parametrize(
    "prefix, form_of_address",
    [
        ("M.", "mr"),
        ("Mme", "ms"),
        ("Mrs", "ms"),
        ("Herr", "mr"),
        ("Frau", "ms"),
        ("De heer", "mr"),
        ("Mevr.", "ms"),
        ("Señora", "ms"),
        ("Srta.", "ms"),
        ("Sig.ra", "ms"),
        ("Senhor", "mr"),
    ],
)
def test_the_honorific_of_n_gives_the_form_of_address(prefix, form_of_address):
    (card,), _errors = parse_vcf(_card(f"N:Lovelace;Ada;;{prefix};"))
    assert card["form_of_address"] == form_of_address
    assert card["honorific_prefix"] == ""


@pytest.mark.parametrize(
    "prefix, form_of_address, honorific_prefix",
    [
        ("Ms Dr", "ms", "Dr"),
        ("Ms,Dr", "ms", "Dr"),
        ("Ms\\,Dr", "ms", "Dr"),
        ("Ms\\, Dr", "ms", "Dr"),
        ("Ms", "ms", ""),
        ("Dr", "", "Dr"),
        ("Mme Dr", "ms", "Dr"),
        ("M. Dr", "mr", "Dr"),
        ("Mevr. Dr", "ms", "Dr"),
        ("Dhr. Prof. Dr", "mr", "Prof. Dr"),
        ("De heer Dr", "mr", "Dr"),
        ("Mrs. Dr", "ms", "Dr"),
        ("Dr Ms", "", "Dr Ms"),
        ("Dr,Ms", "ms", "Dr"),
        ("Maître", "", "Maître"),
        ("M.Dr", "", "M.Dr"),
    ],
)
def test_the_start_of_the_n_prefix_gives_the_form_of_address(
    prefix, form_of_address, honorific_prefix
):
    (card,), _errors = parse_vcf(_card(f"N:Lovelace;Ada;;{prefix};"))
    assert card["form_of_address"] == form_of_address
    assert card["honorific_prefix"] == honorific_prefix


def test_an_alias_that_str_lower_does_not_find_stays_a_honorific_prefix():
    """The regex matches "SİG." (dotted I), but its lower case is no alias."""
    (card,), errors = parse_vcf(_card("N:Rossi;Mario;;SİG. Dr;"))
    assert errors == 0
    assert card["form_of_address"] == ""
    assert card["honorific_prefix"] == "SİG. Dr"


@pytest.mark.parametrize(
    "line",
    [
        "N:de La Tour;Hélène;Marie;Ms,Dr;",
        "N:de La Tour;Hélène;Marie;Ms\\,Dr;",
        "N:de La Tour;Hélène;Marie;Ms Dr;",
    ],
)
def test_an_imported_n_prefix_is_exported_as_one_value(line):
    (fields,), _errors = parse_vcf(_card(line))
    user = factories.UserFactory()
    contact = models.Contact.objects.create(
        owner=user, organization=user.organization, **fields
    )
    output = serialize_contacts([contact])
    assert "\r\nN:de La Tour;Hélène;Marie;Ms Dr;\r\n" in output


def test_an_n_shadow_keeps_its_lists_and_writes_the_prefix_as_one_value():
    (fields,), _errors = parse_vcf(_card("item1.N:Curie;Marie,Anne;;Ms,Dr;"))
    assert fields["vcard_extra"]["N"]
    user = factories.UserFactory()
    contact = models.Contact.objects.create(
        owner=user, organization=user.organization, **fields
    )
    output = serialize_contacts([contact])
    assert "\r\nitem1.N:Curie;Marie,Anne;;Ms Dr;\r\n" in output


@pytest.mark.parametrize("prefix", ["Fr.", "Sr."])
def test_an_ambiguous_abbreviation_stays_a_honorific_prefix(prefix):
    """Fr. (Frau, Father) and Sr. (Señor, Sister) are not read."""
    (card,), _errors = parse_vcf(_card(f"N:Smith;Mary;;{prefix};"))
    assert card["form_of_address"] == ""
    assert card["honorific_prefix"] == prefix


def test_gramgender_does_not_give_a_form_of_address():
    (card,), _errors = parse_vcf(_card("N:Lovelace;Ada;;;", "GRAMGENDER:feminine"))
    assert card["form_of_address"] == ""
    assert card["vcard_extra"] == {"GRAMGENDER": ["GRAMGENDER:feminine"]}


@pytest.mark.parametrize(
    "form_of_address, n_line",
    [
        ("ms", "N:Lovelace;Ada;;Ms;"),
        ("mr", "N:Lovelace;Ada;;Mr;"),
        ("", "N:Lovelace;Ada;;;"),
    ],
)
def test_the_form_of_address_writes_an_honorific_only(form_of_address, n_line):
    card, output = round_trip(
        {
            "full_name": "Ada",
            "given_name": "Ada",
            "family_name": "Lovelace",
            "form_of_address": form_of_address,
        }
    )
    assert f"\r\n{n_line}\r\n" in output
    assert "GRAMGENDER" not in output
    assert card["form_of_address"] == form_of_address


def test_a_stored_gramgender_line_is_written_back_as_it_is():
    contact = factories.ContactFactory(
        full_name="Ada",
        family_name="Lovelace",
        form_of_address="ms",
        vcard_extra={"GRAMGENDER": ["GRAMGENDER:neuter"]},
    )
    output = serialize_contacts([contact])
    assert "\r\nN:Lovelace;;;Ms;\r\n" in output
    assert output.count("GRAMGENDER:") == 1
    assert "\r\nGRAMGENDER:neuter\r\n" in output


def test_stored_kind_lines_are_not_written_twice():
    contact = factories.ContactFactory(
        full_name="Brigny",
        kind="org",
        vcard_extra={
            "KIND": ["KIND:org"],
            "X-ABSHOWAS": ["X-ABShowAs:COMPANY"],
        },
    )
    output = serialize_contacts([contact])
    assert output.count("KIND:") == 1
    assert output.count("X-ABShowAs:") == 1


def test_an_org_card_keeps_its_parent_on_lines_of_their_own():
    """Apple devices show the first ORG unit as the title of a company card."""
    card, output = round_trip(
        {
            "full_name": "Médiathèque de Brigny",
            "kind": "org",
            "company": "Mairie de Brigny",
            "department": "Direction culture",
        }
    )
    assert "\r\nORG:Médiathèque de Brigny\r\n" in output
    assert "\r\nX-LS-PARENT-ORG:Mairie de Brigny\r\n" in output
    assert "\r\nX-LS-PARENT-DEPARTMENT:Direction culture\r\n" in output
    assert card["full_name"] == "Médiathèque de Brigny"
    assert card["company"] == "Mairie de Brigny"
    assert card["department"] == "Direction culture"
    assert "ORG" not in card["vcard_extra"]
    assert "X-LS-PARENT-ORG" not in card["vcard_extra"]
    assert "X-LS-PARENT-DEPARTMENT" not in card["vcard_extra"]


def test_an_org_card_without_a_parent_has_no_parent_line():
    _card, output = round_trip({"full_name": "Mairie de Brigny", "kind": "org"})
    assert "X-LS-PARENT-ORG" not in output


def test_the_units_after_the_name_of_an_org_are_its_department():
    """RFC 6350: the units after the organization name are its units."""
    (card,), _errors = parse_vcf(
        _card("KIND:org", "ORG:Brigny;Direction culture;Médiathèque")
    )
    assert card["full_name"] == "Brigny"
    assert card["company"] == ""
    assert card["department"] == "Direction culture, Médiathèque"


def test_an_org_card_without_fn_takes_its_name_from_org():
    vcard = (
        "BEGIN:VCARD\r\nVERSION:3.0\r\nX-ABShowAs:COMPANY\r\n"
        "ORG:Médiathèque de Brigny;Mairie de Brigny\r\nEND:VCARD\r\n"
    )
    (card,), _errors = parse_vcf(vcard)
    assert card["full_name"] == "Médiathèque de Brigny"
    assert card["company"] == ""
    assert card["department"] == "Mairie de Brigny"


def test_an_org_card_whose_org_does_not_start_with_fn_reads_org_as_parent():
    """RFC 6350 shows an organization whose ORG is its full path."""
    (card,), _errors = parse_vcf(
        _card("KIND:org", "ORG:Mairie de Brigny;Direction culture;Médiathèque")
    )
    assert card["full_name"] == "Brigny"
    assert card["company"] == "Mairie de Brigny"
    assert card["department"] == "Direction culture, Médiathèque"


def test_each_parent_line_replaces_its_column_alone():
    (card,), _errors = parse_vcf(
        _card("KIND:org", "ORG:Brigny;Culture", "X-LS-PARENT-ORG:Mairie\\, Brigny")
    )
    assert card["company"] == "Mairie, Brigny"
    assert card["department"] == "Culture"


def test_an_empty_parent_line_clears_its_column():
    (card,), _errors = parse_vcf(
        _card("KIND:org", "ORG:Brigny;Culture", "X-LS-PARENT-DEPARTMENT:")
    )
    assert card["department"] == ""


def test_the_parent_lines_of_a_person_card_are_kept_as_they_are():
    card, output = round_trip(
        {
            "full_name": "Hélène Durand",
            "company": "Brigny",
            "vcard_extra": {"X-LS-PARENT-ORG": ["X-LS-PARENT-ORG:Mairie"]},
        }
    )
    assert "\r\nX-LS-PARENT-ORG:Mairie\r\n" in output
    assert card["company"] == "Brigny"


def test_a_parent_line_is_unescaped_and_unfolded():
    (card,), _errors = parse_vcf(
        _card(
            "KIND:org",
            "X-LS-PARENT-ORG:Mairie\\, Brigny\\; Loire \\\\ Nord",
            "X-LS-PARENT-DEPARTMENT:Direction de la culture, du patrimoine\r\n  et des"
            " bibliothèques",
        )
    )
    assert card["company"] == "Mairie, Brigny; Loire \\ Nord"
    assert card["department"] == (
        "Direction de la culture, du patrimoine et des bibliothèques"
    )
    assert card["vcard_extra"] == {}


def test_repeated_parent_lines_of_a_person_card_keep_their_order():
    (card,), _errors = parse_vcf(_card("X-LS-PARENT-ORG:A", "X-LS-PARENT-ORG:B"))
    assert card["vcard_extra"]["X-LS-PARENT-ORG"] == [
        "X-LS-PARENT-ORG:A",
        "X-LS-PARENT-ORG:B",
    ]


def test_a_person_card_reads_org_as_company_and_department():
    (card,), _errors = parse_vcf(_card("ORG:Brigny;Culture"))
    assert card["company"] == "Brigny"
    assert card["department"] == "Culture"
