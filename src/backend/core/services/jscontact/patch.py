"""What a partial JSContact card changes in a contact.

A patch is a JSON object with some properties of a card. A property in the
patch replaces the value of the contact as a whole, and ``null`` clears it.
A property that is not in the patch does not change. ``name`` has two
exceptions:

- its components also set the form of address;
- a full name without components changes only the full name.

A change has these steps:

1. ``contact_fields`` checks the shape of the patch, and converts it to
   contact fields.
2. ``changed_fields`` keeps the fields that differ from the contact.
3. The contact serializer of the web API checks the values and saves them.
4. ``card_errors`` puts the errors of the serializer under the properties
   of the card.
"""

from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from core.models import (
    FORM_OF_ADDRESS_ALIASES,
    NAME_PARTS,
    FormOfAddress,
    compose_name,
)
from core.services.jscontact.serialization import NAME_COMPONENTS, vendor

# Properties that a card shows but that a patch does not change. A client
# can send back a card that it read: Contacts ignores these properties.
_IGNORED = frozenset({"@type", "version", "uid", "kind", "media"})
_IGNORED_VENDOR = ("scope", "source", "isCollected", "membersCount")

# JSContact name component kinds to contact fields.
_NAME_FIELDS = {kind: field for field, kind in NAME_COMPONENTS}

_CONTEXT_TYPES = {"work": "work", "private": "home"}
# Labels, in any case, that a card does not show as a label: it shows a
# context, or nothing for "other".
_LABEL_TYPES = {**_CONTEXT_TYPES, "home": "home", "other": ""}

# The fields that the title name components give.
_TITLE_FIELDS = ("honorific_prefix", "form_of_address")

# Contact fields to the card property that sets them, for error messages.
_PROPERTIES = {
    "full_name": "name",
    **dict.fromkeys(_NAME_FIELDS.values(), "name"),
    "nickname": "nicknames",
    "company": "organizations",
    "department": "organizations",
    "job_title": "titles",
}

type Fields = dict[str, Any]


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{what} must be a string.")
    return value.strip()


def _objects(value: Any) -> dict[str, dict[str, Any]]:
    """An id-keyed map of objects; ``null`` gives an empty map."""
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(
        isinstance(entry, dict) for entry in value.values()
    ):
        raise ValidationError("Must be an object of objects, keyed by id.")
    return value


def _single(value: Any) -> dict[str, Any] | None:
    """The one object of a map that Contacts keeps one value for, or None."""
    entries = _objects(value)
    if len(entries) > 1:
        raise ValidationError("Contacts keeps only one.")
    return next(iter(entries.values()), None)


def _name(value: Any) -> Fields:
    """The name fields, and the form of address that a title gives.

    As in a vCard N, the first title that is a form of address, such as
    "Mme", gives the form of address. The other titles go in the honorific
    prefix.

    A full name without components gives only the full name: the text does
    not tell which word is the family name. ``null`` clears all the fields.
    """
    if value is None:
        value = {"components": []}
    if not isinstance(value, dict):
        raise ValidationError("Must be a Name object.")
    if "full" not in value and "components" not in value:
        raise ValidationError("A name needs full or components.")
    full = _text(value.get("full", ""), "full")
    if "components" not in value:
        return {"full_name": full}
    components = value["components"]
    if not isinstance(components, list):
        raise ValidationError("components must be a list.")
    parts: dict[str, list[str]] = {field: [] for field in _NAME_FIELDS.values()}
    form_of_address = FormOfAddress.UNSPECIFIED.value
    for component in components:
        if not isinstance(component, dict):
            raise ValidationError("Each component must be an object.")
        kind = component.get("kind")
        if not isinstance(kind, str):
            raise ValidationError("A component kind must be a string.")
        field = _NAME_FIELDS.get(kind)
        if field is None:
            kinds = ", ".join(_NAME_FIELDS)
            raise ValidationError(f'Unknown component kind "{kind}". Use: {kinds}.')
        text = _text(component.get("value"), "A component value")
        if not text:
            continue
        alias = FORM_OF_ADDRESS_ALIASES.get(text.lower())
        if field == "honorific_prefix" and alias and not form_of_address:
            form_of_address = alias
            continue
        parts[field].append(text)
    return {
        "full_name": full,
        **{field: " ".join(texts) for field, texts in parts.items()},
        "form_of_address": form_of_address,
    }


def _form_of_address(value: Any) -> Fields:
    if value is None:
        return {"form_of_address": FormOfAddress.UNSPECIFIED.value}
    if value not in FormOfAddress.values or not value:
        choices = ", ".join(choice for choice in FormOfAddress.values if choice)
        raise ValidationError(f"Use one of: {choices}; or null.")
    return {"form_of_address": value}


def _nicknames(value: Any) -> Fields:
    names = (_text(entry.get("name"), "name") for entry in _objects(value).values())
    return {"nickname": ", ".join(name for name in names if name)}


def _organizations(value: Any) -> Fields:
    """The company and the department. ``null`` or an empty map clears both.

    An organization has a name, a unit, or both (RFC 9553, 2.2.3). A unit
    has a name.
    """
    organization = _single(value)
    if organization is None:
        return {"company": "", "department": ""}
    units = organization.get("units", [])
    if not isinstance(units, list) or not all(isinstance(u, dict) for u in units):
        raise ValidationError("units must be a list of objects.")
    if len(units) > 1:
        raise ValidationError("Contacts keeps only one unit.")
    if organization.get("name") is None and not units:
        raise ValidationError("An organization needs a name or a unit.")
    return {
        "company": _text(organization.get("name", ""), "name"),
        "department": _text(units[0].get("name"), "A unit name") if units else "",
    }


def _titles(value: Any) -> Fields:
    """The job title. ``null`` or an empty map clears it. A title has a name."""
    title = _single(value)
    if title is None:
        return {"job_title": ""}
    if title.get("kind", "title") != "title":
        raise ValidationError('Contacts keeps only a title of kind "title".')
    return {"job_title": _text(title.get("name"), "name")}


def _ordered_ids(entries: dict[str, dict[str, Any]]) -> list[str]:
    """The ids of a map, the preferred entries first (``pref``, 1 is best).

    Entries without ``pref`` come last. Otherwise the order of the map stays.
    """
    for entry in entries.values():
        pref = entry.get("pref")
        if pref is not None and (
            not isinstance(pref, int) or isinstance(pref, bool) or not 1 <= pref <= 100
        ):
            raise ValidationError("pref must be an integer from 1 to 100.")
    return sorted(entries, key=lambda key: entries[key].get("pref") or 101)


def _email_type(entry: dict[str, Any]) -> str:
    """The Contacts type of an address: work, home, its label, or none."""
    contexts = entry.get("contexts", {})
    if not isinstance(contexts, dict) or any(
        flag is not True for flag in contexts.values()
    ):
        raise ValidationError("contexts must be an object of true values.")
    for context, kind in _CONTEXT_TYPES.items():
        if contexts.get(context):
            return kind
    label = _text(entry.get("label", ""), "label")
    return _LABEL_TYPES.get(label.lower(), label)


def _emails(value: Any) -> Fields:
    entries = _objects(value)
    return {
        "emails": [
            {
                "type": _email_type(entries[entry_id]),
                "value": _text(entries[entry_id].get("address"), "address"),
            }
            for entry_id in _ordered_ids(entries)
        ]
    }


_READERS = {
    "name": _name,
    "nicknames": _nicknames,
    "emails": _emails,
    "organizations": _organizations,
    "titles": _titles,
}


def contact_fields(patch: Any) -> Fields:
    """The contact fields that *patch*, a partial card, sets.

    The vendor ``formOfAddress`` comes after ``name``: when both give a
    form of address, the vendor property wins. Raises ValidationError with
    the errors by card property.
    """
    if not isinstance(patch, dict):
        raise ValidationError("Send a JSContact card as a JSON object.")
    form_key = vendor("formOfAddress")
    readers = {**_READERS, form_key: _form_of_address}
    ignored = _IGNORED | {vendor(name) for name in _IGNORED_VENDOR}
    fields: Fields = {}
    errors: dict[str, list[str]] = {}
    for prop in sorted(patch, key=lambda prop: prop == form_key):
        if prop in ignored:
            continue
        reader = readers.get(prop)
        if reader is None:
            errors[prop] = ["This endpoint does not change this property."]
            continue
        try:
            fields.update(reader(patch[prop]))
        except ValidationError as exc:
            errors[prop] = exc.messages
    if errors:
        raise ValidationError(errors)
    return fields


def _is_address(text: str) -> bool:
    try:
        validate_email(text)
    except ValidationError:
        return False
    return True


def _custom_full_name(fields: Fields) -> str:
    """The full name of *fields*, or "" when it is the name of the parts."""
    full = fields["full_name"]
    composed = compose_name(*(fields[part] for part in NAME_PARTS))
    return "" if full == composed else full


def changed_fields(
    patch: dict[str, Any], fields: Fields, card: dict[str, Any], current: Fields
) -> Fields:
    """The *fields* of *patch* that differ from the current values.

    A card that a client sends back unchanged changes nothing. For this,
    the full name has its own comparison:

    - The other fields are compared with *card*, the card that the contact
      shows, because a card does not show each stored value as it is.
    - The full name is compared with *current*, the stored full name and
      name parts, because a card also shows a name that is not stored: the
      name of the parts, or the first address.

    The stored full name, sent back without a change to the parts or the
    addresses, writes nothing. Else the name of the parts, or an address,
    is not a custom name: it is written as "". The contact then shows the
    name of its parts, else its first address.

    When the honorific prefix or the form of address changes, all the
    title fields of *fields* are written.
    """
    # A card without name components gives no name parts: they are empty.
    served = contact_fields({prop: card.get(prop) for prop in patch})
    changed = {
        field: value
        for field, value in fields.items()
        if field != "full_name" and served.get(field, "") != value
    }
    parts_changed = any(part in changed for part in NAME_PARTS)
    unchanged = fields.get("full_name") == current["full_name"] and not (
        parts_changed or "emails" in changed
    )
    if "full_name" in fields and not unchanged:
        # The card shows the first address as the name of a contact without
        # a name: an address in the patch is not a name.
        full = _custom_full_name({**current, **fields})
        if _is_address(full):
            full = ""
        if full != _custom_full_name(current) or (parts_changed and not full):
            changed["full_name"] = full
    if any(field in changed for field in _TITLE_FIELDS):
        changed.update(
            {field: fields[field] for field in _TITLE_FIELDS if field in fields}
        )
    return changed


def _by_id(error: Any, ids: list[str]) -> Any:
    """The item errors of a list, by the id of the entry in the card.

    DRF gives them as a list with an item per entry, or as a map by index.
    """
    items = error
    if isinstance(error, list) and len(error) == len(ids):
        items = dict(enumerate(error))
    if not isinstance(items, dict) or not all(
        isinstance(index, int) and 0 <= index < len(ids) and isinstance(item, dict)
        for index, item in items.items()
    ):
        return error
    return {ids[index]: item for index, item in items.items() if item}


def card_errors(errors: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """The errors of the contact serializer, by card property.

    The errors of a map entry go under the id of the entry in *patch*.
    """
    result: dict[str, Any] = {}
    for field, error in errors.items():
        prop = (
            vendor("formOfAddress")
            if field == "form_of_address"
            else _PROPERTIES.get(field, field)
        )
        if prop == "emails":
            result[prop] = _by_id(error, _ordered_ids(_objects(patch.get(prop))))
        else:
            result.setdefault(prop, []).extend(error)
    return result
