"""A partial JSContact card to contact fields: the reverse of ``jscontact``.

A patch is a JSON object with some properties of a card. Each property in
the patch replaces the contact's value for it as a whole. ``null`` clears
the value. A property that is not in the patch does not change. This
module only checks the shape of the card. The contact serializer of the
web API checks the values.
"""

from collections.abc import Callable
from typing import Any

from django.core.exceptions import ValidationError

from core.models import FORM_OF_ADDRESS_ALIASES, FormOfAddress
from core.services import jscontact

# Properties that a card shows but that a patch does not change. A client
# can send back a card that it read: Contacts ignores these properties.
_IGNORED = frozenset({"@type", "version", "uid", "kind", "media"})
_IGNORED_VENDOR = ("isOrg", "source", "isCollected", "membersCount")

# JSContact name component kinds to contact fields.
_NAME_FIELDS = {kind: field for field, kind in jscontact.NAME_COMPONENTS}

_CONTEXT_TYPES = {"work": "work", "private": "home"}
_FEATURE_TYPES = {feature: kind for kind, feature in jscontact.PHONE_FEATURES.items()}

# Contact fields to the card property that sets them, for error messages.
_PROPERTIES = {
    "full_name": "name",
    **dict.fromkeys(_NAME_FIELDS.values(), "name"),
    "nickname": "nicknames",
    **{field: prop for prop, (field, *_) in jscontact.TYPED_PROPERTIES.items()},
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
    entries = list(_objects(value).values())
    if len(entries) > 1:
        raise ValidationError("Contacts keeps only one.")
    return entries[0] if entries else None


def _name(value: Any) -> Fields:
    """The name fields, and the form of address that a title gives.

    As in a vCard N, the first title that is a form of address, such as
    "Mme", gives the form of address. The other titles go in the honorific
    prefix.
    """
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValidationError("Must be a Name object.")
    components = value.get("components") or []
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
        text = _text(component.get("value"), "A component value")
        if field is None or not text:
            continue
        alias = FORM_OF_ADDRESS_ALIASES.get(text.lower())
        if field == "honorific_prefix" and alias and not form_of_address:
            form_of_address = alias
            continue
        parts[field].append(text)
    return {
        "full_name": _text(value.get("full", ""), "full"),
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
    organization = _single(value) or {}
    units = organization.get("units") or []
    if not isinstance(units, list) or not all(isinstance(u, dict) for u in units):
        raise ValidationError("units must be a list of objects.")
    if len(units) > 1:
        raise ValidationError("Contacts keeps only one unit.")
    return {
        "company": _text(organization.get("name", ""), "name"),
        "department": _text(units[0].get("name", ""), "name") if units else "",
    }


def _titles(value: Any) -> Fields:
    title = _single(value) or {}
    if title.get("kind", "title") != "title":
        raise ValidationError('Contacts keeps only a title of kind "title".')
    return {"job_title": _text(title.get("name", ""), "name")}


def ordered_ids(value: Any) -> list[str]:
    """The ids of a map, the preferred entries first (``pref``, 1 is best).

    Entries without ``pref`` come last. Otherwise the order of the map stays.
    """
    entries = _objects(value)
    for entry in entries.values():
        pref = entry.get("pref")
        if pref is not None and (not isinstance(pref, int) or isinstance(pref, bool)):
            raise ValidationError("pref must be an integer.")
    return sorted(entries, key=lambda key: entries[key].get("pref") or 101)


def _entry_type(entry: dict[str, Any]) -> str:
    """The Contacts type of an entry: work, home, cell, its label, or none."""
    features = entry.get("features") or {}
    contexts = entry.get("contexts") or {}
    if not isinstance(features, dict) or not isinstance(contexts, dict):
        raise ValidationError("contexts and features must be objects.")
    for feature, kind in _FEATURE_TYPES.items():
        if features.get(feature):
            return kind
    for context, kind in _CONTEXT_TYPES.items():
        if contexts.get(context):
            return kind
    return _text(entry.get("label", ""), "label")


def _typed_list(prop: str) -> Callable[[Any], Fields]:
    field, _, key = jscontact.TYPED_PROPERTIES[prop]

    def read(value: Any) -> Fields:
        entries = _objects(value)
        return {
            field: [
                {
                    "type": _entry_type(entries[entry_id]),
                    "value": _text(entries[entry_id].get(key), key),
                }
                for entry_id in ordered_ids(value)
            ]
        }

    return read


_READERS = {
    "name": _name,
    "nicknames": _nicknames,
    **{prop: _typed_list(prop) for prop in jscontact.TYPED_PROPERTIES},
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
    form_key = jscontact.vendor("formOfAddress")
    readers = {**_READERS, form_key: _form_of_address}
    ignored = _IGNORED | {jscontact.vendor(name) for name in _IGNORED_VENDOR}
    fields: Fields = {}
    errors: dict[str, list[str]] = {}
    for prop in sorted(patch, key=lambda prop: prop == form_key):
        if prop in ignored:
            continue
        reader = readers.get(prop)
        if reader is None:
            errors[prop] = ["Contacts does not store this property."]
            continue
        try:
            fields.update(reader(patch[prop]))
        except ValidationError as exc:
            errors[prop] = exc.messages
    if errors:
        raise ValidationError(errors)
    return fields


def _by_id(error: Any, ids: list[str]) -> Any:
    """The item errors of a typed list, by the id of the entry in the card."""
    if not isinstance(error, list) or len(error) != len(ids):
        return error
    if not all(isinstance(item, dict) for item in error):
        return error
    return {entry_id: item for entry_id, item in zip(ids, error, strict=True) if item}


def card_errors(errors: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """The errors of the contact serializer, by card property.

    The errors of a map entry go under the id of the entry in *patch*.
    """
    result: dict[str, Any] = {}
    for field, error in errors.items():
        prop = (
            jscontact.vendor("formOfAddress")
            if field == "form_of_address"
            else _PROPERTIES.get(field, field)
        )
        if prop in jscontact.TYPED_PROPERTIES:
            result[prop] = _by_id(error, ordered_ids(patch.get(prop)))
        else:
            result.setdefault(prop, []).extend(error)
    return result
