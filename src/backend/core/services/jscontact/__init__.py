"""Contacts, groups and correspondents as JSContact cards (RFC 9553).

The external API speaks JSContact, the IETF's JSON format for contact data,
so other apps read Contacts with the standard's vocabulary. Only what a
picker needs is written: a card carries no more than its row shows in
Contacts. The conversion lives here, apart from the API, so any later
export can reuse it.

``serialization`` writes the cards. ``patch`` finds what a partial card
changes in a contact.

Conformance notes:

- ``@type`` is written on the card only: RFC 9553 makes it optional on
  nested objects, whose type follows from where they sit.
- Multi-valued properties are id-keyed maps; ids are positions (``e1``,
  ``e2``...), stable for a given card content, not across edits.
- What JSContact has no property for is written as vendor properties,
  prefixed with the ``JSCONTACT_VENDOR_PREFIX`` domain (RFC 9553, 1.8).
"""

from core.services.jscontact.patch import (
    card_errors,
    changed_fields,
    contact_fields,
)
from core.services.jscontact.serialization import (
    GROUP,
    INDIVIDUAL,
    KINDS,
    ORG,
    VERSION,
    card_kind,
    contact_card,
    correspondent_card,
    group_card,
    parse_uid,
    uid,
    vendor,
)

__all__ = [
    "GROUP",
    "INDIVIDUAL",
    "KINDS",
    "ORG",
    "VERSION",
    "card_errors",
    "card_kind",
    "changed_fields",
    "contact_card",
    "contact_fields",
    "correspondent_card",
    "group_card",
    "parse_uid",
    "uid",
    "vendor",
]
