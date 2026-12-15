"""Contacts, groups and correspondents as JSContact cards (RFC 9553).

The external API speaks JSContact, the IETF's JSON format for contact data,
so other apps read Contacts with the standard's vocabulary. Only what a
picker needs is written: a card carries no more than its row shows in
Contacts. The conversion lives here, apart from the API, so any later
export can reuse it.

Conformance notes:

- ``@type`` is written on the card only: RFC 9553 makes it optional on
  nested objects, whose type follows from where they sit.
- Multi-valued properties are id-keyed maps; ids are positions (``e1``,
  ``e2``...), stable for a given card content, not across edits.
- What JSContact has no property for is written as vendor properties,
  prefixed with the ``JSCONTACT_VENDOR_PREFIX`` domain (RFC 9553, 1.8).
"""

from collections.abc import Callable

from django.conf import settings
from django.urls import reverse

from core.enums import Scope
from core.services import photos
from core.services.exports import form_of_address_abbreviation

VERSION = "1.0"

INDIVIDUAL = "individual"
GROUP = "group"
KINDS = (INDIVIDUAL, GROUP)

UID_PREFIX = "urn:uuid:"

# Contacts' email types to JSContact contexts. "home" is JSContact's
# "private"; anything else is kept as a free-text label.
_CONTEXTS = {"work": "work", "home": "private", "private": "private"}
# Contacts' name parts to JSContact name component kinds (RFC 9553, 2.2.1).
# The honorific suffix is free text. All of it goes in "credential". The map
# does not find a generation marker, such as Jr., in it.
NAME_COMPONENTS = (
    ("honorific_prefix", "title"),
    ("given_name", "given"),
    ("middle_name", "given2"),
    ("family_name", "surname"),
    ("honorific_suffix", "credential"),
)
# Multi-valued card properties: the contact field each one comes from, the
# prefix of its ids and the property of an entry that holds the value.
TYPED_PROPERTIES = {
    "emails": ("emails", "e", "address"),
    "phones": ("phones", "p", "number"),
    "addresses": ("addresses", "a", "full"),
    "links": ("urls", "l", "uri"),
}
# Phone types that are JSContact phone features (RFC 9553, 2.3.3).
PHONE_FEATURES = {"cell": "mobile"}


def vendor(name):
    """The vendor property *name*, prefixed: ``numerique.gouv.fr:name``."""
    return f"{settings.JSCONTACT_VENDOR_PREFIX}:{name}"


def uid(pk):
    """The card uid of a row: its id as a ``urn:uuid:`` URI."""
    return f"{UID_PREFIX}{pk}"


def parse_uid(value):
    """The row id in a card uid (``urn:uuid:…`` or a bare UUID), as text."""
    value = (value or "").strip()
    if value.lower().startswith(UID_PREFIX):
        return value[len(UID_PREFIX) :]
    return value


def _card(pk, kind):
    return {"@type": "Card", "version": VERSION, "uid": uid(pk), "kind": kind}


def _typed_map(items, prefix, key, features=None):
    """Typed value list to a JSContact map, the first entry preferred.

    *key* is the property that holds the value (``address``, ``number``...).
    *features* maps Contacts' types to JSContact features, for phones.
    """
    entries = {}
    for item in items or []:
        if not isinstance(item, dict) or not item.get("value"):
            continue
        entry = {key: item["value"]}
        item_type = (item.get("type") or "").strip()
        if context := _CONTEXTS.get(item_type.lower()):
            entry["contexts"] = {context: True}
        elif feature := (features or {}).get(item_type.lower()):
            entry["features"] = {feature: True}
        elif item_type and item_type.lower() != "other":
            entry["label"] = item_type
        if not entries:
            entry["pref"] = 1
        entries[f"{prefix}{len(entries) + 1}"] = entry
    return entries


def _photo_uri(contact, absolute_uri):
    """The URL of the photo of the card, or "".

    An inline photo gets a signed, short-lived URL to the photo endpoint.
    The card reads the stored hash and URL only, never the image.
    """
    source = contact.photo_source
    if not source.photo_hash:
        return source.photo_url
    token = photos.sign(source.pk, source.photo_hash)
    return absolute_uri(reverse("external-photo", args=[token]))


def _name(contact):
    """The JSContact ``name`` of *contact*, with its components."""
    value = contact.merged_value
    name = {"full": contact.display_name}
    components = [
        {"kind": kind, "value": value(field)}
        for field, kind in NAME_COMPONENTS
        if value(field)
    ]
    if honorific := form_of_address_abbreviation(value("form_of_address")):
        # The form of address comes before the honorific prefix, as in a vCard N.
        components.insert(0, {"kind": "title", "value": honorific})
    if components:
        name["components"] = components
    return name


def contact_card(
    contact, *, absolute_uri: Callable[[str], str], detailed: bool = False
):
    """*contact* as a JSContact card (merged, for an overlay).

    *absolute_uri* turns a path into an absolute URL, such as
    ``request.build_absolute_uri``. A picker needs only the emails. A
    *detailed* card also has the phones, the addresses and the links.
    """
    value = contact.merged_value
    card = _card(contact.pk, INDIVIDUAL)
    card["name"] = _name(contact)
    form_of_address = value("form_of_address")

    if nickname := value("nickname"):
        card["nicknames"] = {"k1": {"name": nickname}}
    for prop, (field, prefix, key) in TYPED_PROPERTIES.items():
        if prop != "emails" and not detailed:
            continue
        features = PHONE_FEATURES if prop == "phones" else None
        if entries := _typed_map(value(field), prefix, key, features):
            card[prop] = entries

    company, department = value("company"), value("department")
    if company or department:
        organization = {"name": company} if company else {}
        if department:
            organization["units"] = [{"name": department}]
        card["organizations"] = {"o1": organization}
    if job_title := value("job_title"):
        card["titles"] = {"t1": {"kind": "title", "name": job_title}}
    if photo := _photo_uri(contact, absolute_uri):
        card["media"] = {"m1": {"kind": "photo", "uri": photo}}

    if form_of_address:
        card[vendor("formOfAddress")] = form_of_address
    card[vendor("isOrg")] = contact.scope == Scope.ORGANIZATION
    card[vendor("source")] = contact.source
    return card


def correspondent_card(correspondent):
    """*correspondent* as a JSContact card of an individual.

    ``isCollected`` tells it apart from a contact.
    """
    card = _card(correspondent.pk, INDIVIDUAL)
    card["name"] = {"full": correspondent.display_name}
    card["emails"] = {"e1": {"address": correspondent.value, "pref": 1}}
    card[vendor("isOrg")] = False
    card[vendor("source")] = ""
    card[vendor("isCollected")] = True
    return card


def group_card(group):
    """*group* as a JSContact card of kind "group".

    Its members are not listed (``members`` would hold every one of them):
    their count is, and the group members endpoint lists them.
    """
    card = _card(group.pk, GROUP)
    card["name"] = {"full": group.name}
    if group.email:
        card["emails"] = {"e1": {"address": group.email, "pref": 1}}
    card[vendor("isOrg")] = group.scope == Scope.ORGANIZATION
    card[vendor("source")] = group.source
    if hasattr(group, "members_count"):
        card[vendor("membersCount")] = group.members_count
    return card
