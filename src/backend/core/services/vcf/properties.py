"""Decoding and encoding of vCard properties, and the property names we know."""

import base64
import binascii
import re
from typing import Any

from django.core.exceptions import ValidationError

import vobject
from vobject.base import ContentLine

from core.models import (
    FORM_OF_ADDRESS_ALIASES,
    ContactKind,
    compose_name,
)
from core.services.exports import form_of_address_abbreviation
from core.services.vcf.text import (
    _escape,
    _line_from_text,
    _parts,
    _raw,
    _split,
    _unescape,
)
from core.validators import validate_photo

# Dropped on parse: VERSION and PRODID describe the file, REV is rewritten.
_SKIPPED = frozenset({"VERSION", "PRODID", "REV"})
_SINGLE = frozenset({"FN", "N", "NICKNAME", "ORG", "TITLE", "NOTE", "PHOTO"})
# The lines of the parent of an organization, and their columns. Each
# column has a line of its own: Apple devices keep only the text before
# the first ";" of a property they do not know.
PARENT_LINES = {"X-LS-PARENT-ORG": "company", "X-LS-PARENT-DEPARTMENT": "department"}
# Only the first instance of a _SINGLE property fills its column. Later
# ones are kept verbatim under this key (not a property name) and written
# after the modeled lines. A second N is dropped: both vCard 3 and 4 allow
# one at most.
_MORE = "+"
_REPEATABLE = _SINGLE - {"N"}
_TYPED = {"EMAIL": "emails", "TEL": "phones", "ADR": "addresses", "URL": "urls"}
_DEFAULT_TYPE = {"EMAIL": "other", "TEL": "other", "ADR": "other", "URL": ""}
_TEXT = {"TITLE": "job_title", "NOTE": "notes", "NICKNAME": "nickname"}
# Modeled properties whose original line may be kept as a shadow.
_SHADOWED = frozenset({"FN", "N", "ORG", *_TEXT, *_TYPED})

_IGNORED_TYPES = frozenset({"internet", "pref", "voice"})
_TYPE_RE = re.compile(r"[A-Za-z0-9-]{1,32}")
_PHOTO_URI_RE = re.compile(
    r"^data:image/(png|jpeg|gif|webp);base64,([A-Za-z0-9+/]*={0,2})$"
)
_PHOTO_MAGIC = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF8", "gif"),
)

_KINDS = frozenset(ContactKind.values) - {""}
_ALIAS_PATTERN = "|".join(
    re.escape(alias) for alias in sorted(FORM_OF_ADDRESS_ALIASES, key=len, reverse=True)
)
# A form of address alias at the start of an N prefix value, then the
# separators after it.
_FORM_OF_ADDRESS_RE = re.compile(rf"({_ALIAS_PATTERN})(?:[\s,]+|$)", re.IGNORECASE)


def _types(line):
    types = list(line.singletonparams)
    for value in line.params.get("TYPE", []):
        types += value.split(",")
    return types


def _type_param(line, default=""):
    """The first meaningful TYPE, lowercased ("work", "home", "cell"...)."""
    for raw_type in _types(line):
        type_value = raw_type.strip().lower()
        if type_value not in _IGNORED_TYPES and _TYPE_RE.fullmatch(type_value):
            return type_value
    return default


def _type_suffix(type_value):
    """``;TYPE=X`` for a safe type, "" otherwise (no parameter injection)."""
    if type_value and _TYPE_RE.fullmatch(type_value):
        return f";TYPE={type_value.upper()}"
    return ""


def _format_address(parts):
    box, extended, street, locality, region, code, country = (
        part.strip() for part in parts
    )
    city = " ".join(part for part in (code, locality) if part)
    return "\n".join(
        part for part in (box, extended, street, city, region, country) if part
    )


def _decode_photo(line):
    """A PHOTO line as a value ``validate_photo`` accepts, or ""."""
    value = line.value.strip()
    encodings = {v.lower() for v in line.params.get("ENCODING", [])}
    encodings |= {p.lower() for p in line.singletonparams}
    if encodings & {"b", "base64"}:
        try:
            data = base64.b64decode("".join(value.split()), validate=True)
        except binascii.Error, ValueError:
            return ""
        subtype = next(
            (sub for magic, sub in _PHOTO_MAGIC if data.startswith(magic)), ""
        )
        if not subtype and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            subtype = "webp"
        if not subtype:
            declared = (line.params.get("TYPE") or [""])[0].lower()
            subtype = declared.removeprefix("image/")
        value = f"data:image/{subtype};base64,{base64.b64encode(data).decode()}"
    try:
        validate_photo(value)
    except ValidationError:
        return ""
    return value


def _values(component):
    """The unescaped, non-empty values of a comma-separated list."""
    values = (_unescape(part).strip() for part in _split(component, ","))
    return [value for value in values if value]


def _split_n_prefix(component: str) -> tuple[str, str, list[str]]:
    """Split an N prefix component.

    Gives the form of address alias as it is written, the form of address
    and the other values. Only the first value that starts with an alias
    gives the form of address.
    """
    spelling, form_of_address, prefixes = "", "", []
    for item in _values(component):
        match = None if form_of_address else _FORM_OF_ADDRESS_RE.match(item)
        # The regex and str.lower() fold some letters differently, such as
        # the Turkish dotted I.
        alias = match and FORM_OF_ADDRESS_ALIASES.get(match.group(1).lower())
        if not alias:
            prefixes.append(item)
            continue
        spelling, form_of_address = match.group(1), alias
        if rest := item[match.end() :]:
            prefixes.append(rest)
    return spelling, form_of_address, prefixes


def _decode_n(value):
    """Split N into its columns.

    The first value of the prefix that starts with a form of address alias
    gives the form of address. The rest of the prefix, such as Dr, stays in
    the honorific prefix. Thus "Ms Dr", "Ms,Dr" (a list) and "Ms\\,Dr" (one
    value) all give the form of address "ms" and the honorific prefix "Dr".
    """
    family, given, middle, prefix, suffix = _parts(value, 5)
    _spelling, form_of_address, prefixes = _split_n_prefix(prefix)
    return {
        "family_name": " ".join(_values(family)),
        "given_name": " ".join(_values(given)),
        "middle_name": " ".join(_values(middle)),
        "form_of_address": form_of_address,
        "honorific_prefix": " ".join(prefixes),
        "honorific_suffix": " ".join(_values(suffix)),
    }


def _decode(name: str, line: ContentLine, name_first: bool = False) -> Any:  # pylint: disable=too-many-return-statements
    """The column value(s) one modeled line stands for (see ``_decode_org``)."""
    value = line.value
    if name in ("FN", "TITLE", "NOTE"):
        return _unescape(value).strip()
    if name == "NICKNAME":
        return ", ".join(_values(value))
    if name == "N":
        return _decode_n(value)
    if name == "ORG":
        return _decode_org(_org_components(value), name_first)
    if name == "PHOTO":
        return _decode_photo(line)
    if name == "ADR":
        text = _format_address([_unescape(p) for p in _parts(value, 7)])
    else:
        text = _unescape(value).strip()
        if name == "TEL" and text.lower().startswith("tel:"):
            text = text[4:]
    return {"type": _type_param(line, _DEFAULT_TYPE[name]), "value": text}


def _org_components(value: str) -> list[str]:
    """Decode an ORG value into one or more components."""
    return [_unescape(part).strip() for part in _split(value, ";")]


def _decode_org(components: list[str], name_first: bool) -> dict[str, str]:
    """The contact columns of the ORG *components*.

    RFC 6350 lets ORG hold the name of an organization, then its units.
    The first component is the name of the organization with
    *name_first*. Else it is the company. The components after it become
    one department, with a comma between them. This join is a choice of
    the application.
    """
    first, *units = components
    item = {
        "company": "" if name_first else first,
        "department": ", ".join(unit for unit in units if unit),
    }
    if name_first:
        item["full_name"] = first
    return item


def _n_prefix(item: dict[str, str]) -> str:
    """The N prefix of a structured name, as one value.

    Some clients show a list of values with its commas.
    """
    return " ".join(
        part
        for part in (
            form_of_address_abbreviation(item["form_of_address"]),
            item["honorific_prefix"],
        )
        if part
    )


def _with_one_n_prefix(line: vobject.base.ContentLine) -> str:
    """The raw N *line* with its prefix values joined into one value.

    The form of address keeps its spelling.
    """
    parts = _split(line.value, ";")
    parts += [""] * (4 - len(parts))
    spelling, _form_of_address, prefixes = _split_n_prefix(parts[3])
    parts[3] = _escape(" ".join(part for part in (spelling, *prefixes) if part))
    line.value = ";".join(parts)
    return _raw(line)


def _encode(name, item):
    """The content line text written for a modeled value."""
    if name in ("FN", "NICKNAME", "TITLE", "NOTE"):
        return f"{name}:{_escape(item)}"
    if name == "N":
        components = (
            item["family_name"],
            item["given_name"],
            item["middle_name"],
            _n_prefix(item),
            item["honorific_suffix"],
        )
        return "N:" + ";".join(_escape(part) for part in components)
    if name == "ORG":
        first = item.get("full_name", item["company"])
        department = item["department"]
        suffix = f";{_escape(department)}" if department else ""
        return f"ORG:{_escape(first)}{suffix}"
    if name == "ADR":
        return f"ADR{_type_suffix(item['type'])}:;;{_escape(item['value'])};;;;"
    return f"{name}{_type_suffix(item['type'])}:{_escape(item['value'])}"


def _encode_photo(photo):
    try:
        validate_photo(photo)
    except ValidationError:
        return None
    if match := _PHOTO_URI_RE.match(photo or ""):
        return f"PHOTO;ENCODING=b;TYPE={match.group(1).upper()}:{match.group(2)}"
    if photo:
        return f"PHOTO;VALUE=uri:{photo}"
    return None


def _default_full_name(name_parts, emails):
    """What FN falls back to when the card has no full name of its own.

    vCard requires FN, so a card without any name gets its first email.
    """
    if composed := compose_name(*name_parts):
        return composed
    for email in emails or []:
        if email.get("value"):
            return email["value"]
    return ""


# Group cards use Apple's form, which vCard 3 clients (iOS, macOS, DAVx5
# set to "groups are separate vCards") read and write: a card marked
# X-ADDRESSBOOKSERVER-KIND:group listing its members' UIDs as
# X-ADDRESSBOOKSERVER-MEMBER:urn:uuid:<UID>. The vCard 4 KIND and MEMBER
# are read too.
_KIND_NAMES = frozenset({"KIND", "X-ADDRESSBOOKSERVER-KIND"})
_KIND_LINES = _KIND_NAMES | {"X-ABSHOWAS"}
_MEMBER_NAMES = frozenset({"MEMBER", "X-ADDRESSBOOKSERVER-MEMBER"})
# Where a group keeps the member lines that name no known card yet.
PENDING_MEMBERS = "X-ADDRESSBOOKSERVER-MEMBER"


def member_ref(uid):
    """The MEMBER value naming the card whose UID is *uid*."""
    return uid if uid.lower().startswith("urn:") else f"urn:uuid:{uid}"


def ref_uids(ref):
    """The UIDs a MEMBER value may name: itself, and without ``urn:uuid:``."""
    uids = {ref}
    if ref.lower().startswith("urn:uuid:"):
        uids.add(ref[len("urn:uuid:") :])
    return uids


def card_uid(card):
    """The UID written on the card of a contact (merged) or a group."""
    merged = getattr(card, "merged_value", None)
    extra = (merged("vcard_extra") if merged else card.vcard_extra) or {}
    return stored_uid(extra) or str(card.pk)


def stored_uid(extra):
    """The UID kept in a ``vcard_extra``, or "" when there is none."""
    for text in extra.get("UID", []):
        line = _line_from_text("UID", text)
        if line is not None and (uid := _unescape(line.value).strip()):
            return uid
    return ""
