"""Writing of contact and group cards."""

import re

from core.models import (
    NAME_PARTS,
    Contact,
    ContactKind,
)
from core.services.exports import export_language
from core.services.vcf.properties import (
    _KIND_LINES,
    _MORE,
    _REPEATABLE,
    _SHADOWED,
    _SKIPPED,
    _TYPED,
    PARENT_LINES,
    PENDING_MEMBERS,
    _decode,
    _default_full_name,
    _encode,
    _encode_photo,
    _with_one_n_prefix,
    member_ref,
)
from core.services.vcf.text import (
    _NAME_RE,
    _escape,
    _fold,
    _line_from_text,
    _raw,
    _split,
    _unescape,
)

# The version of the vCard text of the contact and group cards. Increase it
# when the text of an unchanged card changes. Then the CardDAV ETags and
# sync tokens change, and the clients download all the cards again.
CARD_FORMAT_VERSION = 1


def card_format():
    """The version of the card text, such as ``1.fr``.

    It holds CARD_FORMAT_VERSION and the export language. Two settings that
    give the same text, such as ``fr`` and ``fr-fr``, give the same value.
    """
    return f"{CARD_FORMAT_VERSION}.{export_language()}"


def serialize_group(group, member_uids):
    """Serialize a ContactGroup to a vCard 3.0 group card.

    *member_uids* are the UIDs of the member cards in the same book. The
    group's pending member lines (members not known yet) follow them.
    """
    extra = group.vcard_extra or {}
    name = _escape(group.name)
    lines = ["VERSION:3.0", f"FN:{name}", f"N:{name};;;;"]
    lines.append("X-ADDRESSBOOKSERVER-KIND:group")
    refs = [member_ref(uid) for uid in sorted(member_uids)]
    for text in extra.get(PENDING_MEMBERS, []):
        line = _line_from_text(PENDING_MEMBERS, text)
        if line is not None and (ref := str(line.value).strip()) not in refs:
            refs.append(ref)
    lines += [f"X-ADDRESSBOOKSERVER-MEMBER:{ref}" for ref in refs]
    if "UID" not in extra:
        lines.append(f"UID:{group.pk}")
    lines += _unmodeled_lines(extra, {PENDING_MEMBERS})
    body = "".join(_fold(line) for line in lines)
    return f"BEGIN:VCARD\r\n{body}END:VCARD\r\n"


def formatted_name(contact):
    """The FN written for *contact* (merged for overlays)."""
    merged = contact.merged_value
    return merged("full_name") or _default_full_name(
        [merged(part) or "" for part in NAME_PARTS], merged("emails")
    )


def structured_name(contact):
    """The N columns of *contact* (merged for overlays)."""
    merged = contact.merged_value
    return {
        field: merged(field) or ""
        for field in ("form_of_address", "honorific_prefix", *NAME_PARTS)
    }


def structured_name_text(contact):
    """The N value written for *contact*, unescaped, components ";"-joined."""
    encoded = _encode("N", structured_name(contact)).removeprefix("N:")
    return ";".join(_unescape(part) for part in _split(encoded, ";"))


def serialize_contact(contact):
    """Serialize one Contact row to a vCard 3.0 string.

    Every field is read through ``Contact.merged_value`` so a personal
    overlay exports the card the user actually sees: its own overridden
    fields plus everything else inherited live from the read-only parent.
    """
    merged = contact.merged_value
    extra = merged("vcard_extra") or {}
    shadows = {
        name: [
            line
            for line in (_line_from_text(name, text) for text in extra.get(name, []))
            if line is not None
        ]
        for name in _SHADOWED
    }
    lines = ["VERSION:3.0"]

    def emit(name, item):
        name_first = name == "ORG" and "full_name" in item
        for line in shadows[name]:
            if _decode(name, line, name_first) == item:
                shadows[name].remove(line)
                lines.append(_with_one_n_prefix(line) if name == "N" else _raw(line))
                return
        lines.append(_encode(name, item))

    full_name = formatted_name(contact)
    emit("FN", full_name)
    emit("N", structured_name(contact))
    lines += _kind_lines(merged("kind"))
    if nickname := merged("nickname"):
        emit("NICKNAME", nickname)
    for name, field in _TYPED.items():
        for entry in merged(field) or []:
            if isinstance(entry, dict) and entry.get("value"):
                item = {"type": entry.get("type") or "", "value": entry["value"]}
                emit(name, item)
    if org := _org_item(contact, full_name):
        emit("ORG", org)
    lines += _parent_lines(contact)
    if job_title := merged("job_title"):
        emit("TITLE", job_title)
    if notes := merged("notes"):
        emit("NOTE", notes)
    if label_names := contact_label_names(contact):
        lines.append("CATEGORIES:" + ",".join(_escape(name) for name in label_names))
    if photo := _encode_photo(merged("photo")):
        lines.append(photo)
    lines += _repeated_lines(extra)

    if "UID" not in extra:
        lines.append(f"UID:{contact.pk}")
    # An owned row's CATEGORIES are its labels, written above.
    skipped = {"CATEGORIES"} if contact.owner_id else set()
    # A raw kind line could disagree with the kind column.
    if merged("kind"):
        skipped |= _KIND_LINES
    if merged("kind") == ContactKind.ORG:
        skipped.update(PARENT_LINES)
    lines += _unmodeled_lines(extra, skipped)

    body = "".join(_fold(line) for line in lines)
    return f"BEGIN:VCARD\r\n{body}END:VCARD\r\n"


def _org_item(contact: Contact, full_name: str) -> dict[str, str] | None:
    """The ORG columns of *contact*, or None for no ORG line.

    The ORG of an organization holds only its name, *full_name*. Apple Contacts shows
    this name as the title of the card. DAVx5 can make a new FN from the
    ORG. The parent columns go on separate lines.
    """
    merged = contact.merged_value
    if merged("kind") == ContactKind.ORG:
        if not full_name:
            return None
        return {"full_name": full_name, "company": "", "department": ""}
    item = {
        "company": merged("company") or "",
        "department": merged("department") or "",
    }
    return item if any(item.values()) else None


def _parent_lines(contact: Contact) -> list[str]:
    """The parent lines of an organization."""
    merged = contact.merged_value
    if merged("kind") != ContactKind.ORG:
        return []
    return [
        f"{name}:{_escape(value)}"
        for name, column in PARENT_LINES.items()
        if (value := merged(column))
    ]


def _kind_lines(kind):
    """The KIND and X-ABShowAs lines of a contact.

    The card is vCard 3.0: KIND comes from vCard 4 (RFC 6350), and Apple
    devices read X-ABShowAs to show a company card.
    """
    lines = [f"KIND:{kind}"] if kind else []
    if kind == ContactKind.ORG:
        lines.append("X-ABShowAs:COMPANY")
    return lines


def contact_label_names(contact):
    """The names of the labels its owner put on *contact*, sorted.

    Reads ``contact.labels.all()``, so a prefetch of the labels is used.
    """
    if contact.owner_id is None:
        return []
    return sorted(
        label.name
        for label in contact.labels.all()
        if label.owner_id == contact.owner_id
    )


def _unmodeled_lines(extra, skipped=frozenset()):
    """The stored lines of properties without a column, safe to write."""
    for name, texts in extra.items():
        if (
            name in _SHADOWED
            or name in _SKIPPED
            or name in skipped
            or not _NAME_RE.fullmatch(name)
        ):
            continue
        for text in texts:
            if "\r" in text or "\n" in text:
                continue
            if re.match(rf"(?:[A-Za-z0-9-]+\.)?{name}[;:]", text, re.IGNORECASE):
                yield text


def _repeated_lines(extra):
    """The stored later instances of _SINGLE properties, safe to write."""
    for text in extra.get(_MORE, []):
        if "\r" in text or "\n" in text:
            continue
        match = re.match(r"(?:[A-Za-z0-9-]+\.)?([A-Za-z0-9-]+)[;:]", text)
        if match and match.group(1).upper() in _REPEATABLE:
            yield text


def serialize_contacts(contacts):
    """Serialize an iterable of Contact rows to a vCard 3.0 string."""
    return "".join(serialize_contact(contact) for contact in contacts)
