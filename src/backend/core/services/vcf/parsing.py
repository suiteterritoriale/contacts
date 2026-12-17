"""Reading of contact and group cards."""

import io
import logging
from dataclasses import dataclass
from typing import Any

import vobject
from vobject.base import ContentLine, VObjectError

from core.models import (
    NAME_PARTS,
    ContactKind,
)
from core.services.vcf.properties import (
    _KIND_NAMES,
    _KINDS,
    _MEMBER_NAMES,
    _MORE,
    _REPEATABLE,
    _SHADOWED,
    _SINGLE,
    _SKIPPED,
    _TEXT,
    _TYPED,
    PARENT_LINES,
    _decode,
    _decode_org,
    _default_full_name,
    _encode,
    _org_components,
    _values,
)
from core.services.vcf.text import (
    _NAME_RE,
    _parts,
    _raw,
    _remove_nul,
    _unescape,
)
from core.utils import decode_text

logger = logging.getLogger(__name__)


class InvalidVCardError(ValueError):
    """Raised when a body is not exactly one readable vCard."""


def _read_components(data):
    """Yield ``(name, lines)`` for each top-level component in *data*.

    Lines keep their encoded values (only quoted-printable is decoded, by
    ``ContentLine``). Unparseable lines are skipped; an unbalanced
    BEGIN/END raises :class:`InvalidVCardError`.

    The value and the parameters of a line hold no NUL character.
    """
    stack, lines = [], []
    stream = io.StringIO(decode_text(data))
    for text, number in vobject.base.getLogicalLines(stream):
        if not text.strip():
            continue
        try:
            line = vobject.base.textLineToContentLine(text, number)
        except VObjectError, LookupError, ValueError:
            continue
        # The quoted-printable decoding can make a NUL character from "=00".
        # Thus the removal comes after the decoding, not before.
        _remove_nul(line)
        name, value = line.name.upper(), str(line.value).strip().upper()
        if name == "BEGIN":
            stack.append(value)
            if len(stack) == 1:
                lines = []
        elif name == "END":
            if not stack or stack.pop() != value:
                raise InvalidVCardError(f"unexpected END:{value} at line {number}")
            if not stack:
                yield value, lines
        elif len(stack) == 1:
            lines.append(line)
    if stack:
        raise InvalidVCardError(f"BEGIN:{stack[0]} is never closed")


def contains_vcard(data):
    """Return True if *data* contains a vCard component.

    Also return True if a BEGIN has no END. The import reports this file
    as an error.
    """
    try:
        return any(name == "VCARD" for name, _lines in _read_components(data))
    except InvalidVCardError:
        return True


def parse_vcf(data):
    """Parse VCF bytes/str into a list of contact field dicts.

    Returns ``(cards, errors)`` where each card is a dict of Contact
    constructor kwargs and ``errors`` counts unparseable components.
    Group cards are left out: they are not contacts.
    """
    cards, _groups, errors = parse_vcf_file(data)
    return cards, errors


def parse_vcf_file(data):
    """Parse VCF bytes/str into ``(cards, groups, errors)``.

    *cards* as ``parse_vcf``; *groups* are the group cards' fields (see
    ``_parse_group``).
    """
    cards, groups = [], []
    errors = 0
    try:
        for name, lines in _read_components(data):
            if name != "VCARD":
                continue
            try:
                if _is_group(lines):
                    groups.append(_parse_group(lines))
                else:
                    cards.append(_parse_card(lines)[0])
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Failed to parse a vCard component")
                errors += 1
    except InvalidVCardError:
        # A truncated card ends the file; the cards before it stand.
        logger.info("Unreadable vCard data", exc_info=True)
        errors += 1
    return cards, groups, errors


def parse_one_card(
    data: bytes | str,
) -> tuple[bool, dict[str, Any], "OrgLines | None"]:
    """Parse a body that must hold exactly one vCard (a CardDAV PUT).

    Returns ``(is_group, fields, org)``: group fields (see
    ``_parse_group``) and no *org* for a group card. For a contact card,
    the Contact kwargs and its ``OrgLines``. Raises
    :class:`InvalidVCardError` for anything else.
    """
    components = list(_read_components(data))
    if len(components) != 1 or components[0][0] != "VCARD":
        raise InvalidVCardError("the body must hold exactly one VCARD")
    lines = components[0][1]
    try:
        if _is_group(lines):
            return True, _parse_group(lines), None
        return False, *_parse_card(lines)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        raise InvalidVCardError(str(exc)) from exc


def _is_group(lines):
    return any(
        line.name.upper() in _KIND_NAMES and str(line.value).strip().lower() == "group"
        for line in lines
    )


def _parse_group(lines):
    """Group fields of a group card: name, member refs, unmodeled lines."""
    fields = {"name": "", "member_refs": [], "vcard_extra": {}}
    family = ""
    for line in lines:
        name = line.name.upper()
        if name in _SKIPPED or name in _KIND_NAMES:
            continue
        if name in _MEMBER_NAMES:
            ref = str(line.value).strip()
            if ref and ref not in fields["member_refs"]:
                fields["member_refs"].append(ref)
        elif name == "FN":
            fields["name"] = fields["name"] or _unescape(line.value).strip()
        elif name == "N":
            family = family or " ".join(_values(_parts(line.value, 1)[0]))
        elif _NAME_RE.fullmatch(name):
            fields["vcard_extra"].setdefault(name, []).append(_raw(line))
    fields["name"] = fields["name"] or family
    return fields


def _set_aside(name, line, fields, seen):
    """Handle a line that fills no column itself; False for one that does.

    Skipped, CATEGORIES (label names), a later instance of a one-column
    property, or a property without a column (kept verbatim).
    """
    extra = fields["vcard_extra"]
    if name in _SKIPPED:
        return True
    if name == "CATEGORIES":
        label_names = fields.setdefault("label_names", [])
        for label_name in _values(line.value):
            if label_name not in label_names:
                label_names.append(label_name)
        return True
    if name in _SINGLE and name in seen:
        if name in _REPEATABLE:
            extra.setdefault(_MORE, []).append(_raw(line))
        return True
    seen.add(name)
    if name not in _SHADOWED and name != "PHOTO":
        if _NAME_RE.fullmatch(name):
            extra.setdefault(name, []).append(_raw(line))
        return True
    return False


def _read_kind(name, line, stated):
    """Record the kind that a kind line gives. Return True if the line is used.

    An empty kind in *stated* means that the property has no value that we
    model. A KIND wins over X-ABShowAs, also when we do not model its
    value. Only the first KIND counts, and the first X-ABShowAs:COMPANY.
    The lines that we do not use stay in ``vcard_extra``.
    """
    if name in _KIND_NAMES:
        if "KIND" in stated:
            return False
        value = _unescape(line.value).strip().lower()
        stated["KIND"] = value if value in _KINDS else ""
        return bool(stated["KIND"])
    if name != "X-ABSHOWAS" or stated.get(name):
        return False
    if _unescape(line.value).strip().lower() != "company":
        stated.setdefault(name, "")
        return False
    stated[name] = ContactKind.ORG.value
    return True


@dataclass(frozen=True)
class OrgLines:
    """The organization lines of a card, before the import or update rules."""

    kind: str | None
    """The kind. None if the card has no kind line, "" if we do not model it."""
    fn: str | None
    """The FN, or None if the card has no FN."""
    org: list[str] | None
    """The decoded ORG components, or None if the card has no ORG."""
    parents: dict[str, str]
    """The value of the first parent line of each column. No key, no line."""


def _read_org(fields: dict[str, Any], org: OrgLines, line: ContentLine | None) -> str:
    """Fill kind, company and department as a standalone card gives them.

    Return the name of the organization that ORG gives, or "". The ORG of
    an organization starts with its name when the first component is the
    FN, or when the card has no FN. Else ORG holds the company and the
    department, as for a person. A parent line of an organization
    replaces its column, also when it is empty. The parent lines of a
    person stay in ``vcard_extra``.
    """
    fields["kind"] = org.kind or ""
    is_org = fields["kind"] == ContactKind.ORG
    name = ""
    if org.org is not None and line is not None:
        name_first = is_org and (org.fn or "") in ("", org.org[0])
        value = _decode_org(org.org, name_first)
        fields["company"] = value["company"]
        fields["department"] = value["department"]
        if any(value.values()) and _raw(line) != _encode("ORG", value):
            fields["vcard_extra"].setdefault("ORG", []).append(_raw(line))
        name = value.get("full_name", "")
    if is_org:
        fields.update(org.parents)
        for parent_line in PARENT_LINES:
            fields["vcard_extra"].pop(parent_line, None)
    return name


def _parse_card(lines: list[ContentLine]) -> tuple[dict[str, Any], OrgLines]:
    """Parse one VCARD into standalone fields and its organization lines.

    ``label_names`` holds the CATEGORIES values. A card without
    CATEGORIES has no ``label_names`` key. ``OrgLines`` tells which lines
    the card has, for the update rules of CardDAV.
    """
    fields = {
        "full_name": "",
        "kind": "",
        "form_of_address": "",
        "honorific_prefix": "",
        "given_name": "",
        "middle_name": "",
        "family_name": "",
        "honorific_suffix": "",
        "nickname": "",
        "emails": [],
        "phones": [],
        "addresses": [],
        "urls": [],
        "company": "",
        "department": "",
        "job_title": "",
        "notes": "",
        "photo": "",
        "vcard_extra": {},
    }
    extra = fields["vcard_extra"]
    seen = set()
    full_name = None
    stated = {}
    org_line = None
    parents = {}

    for line in lines:
        name = line.name.upper()
        if name in PARENT_LINES:
            parents.setdefault(PARENT_LINES[name], _unescape(line.value).strip())
        if _read_kind(name, line, stated) or _set_aside(name, line, fields, seen):
            continue
        if name == "ORG":
            org_line = line
            continue

        value = _decode(name, line)
        if name in _TYPED:
            used = bool(value["value"])
            if used:
                fields[_TYPED[name]].append(value)
        elif name == "N":
            used = True
            fields.update(value)
        elif name == "FN":
            used = bool(value)
            full_name = value
        else:
            used = bool(value)
            fields[_TEXT.get(name, "photo")] = value
        # Only a line serialization will write again can be a shadow.
        if used and name in _SHADOWED and _raw(line) != _encode(name, value):
            extra.setdefault(name, []).append(_raw(line))

    org = OrgLines(
        kind=stated.get("KIND", stated.get("X-ABSHOWAS")),
        fn=full_name,
        org=_org_components(org_line.value) if org_line else None,
        parents=parents,
    )
    org_name = _read_org(fields, org, org_line)
    # An empty FN reads as what serialization would write in its place,
    # so a second round trip gives the same full_name.
    fields["full_name"] = (
        full_name
        or org_name
        or _default_full_name([fields[part] for part in NAME_PARTS], fields["emails"])
    )
    return fields, org
