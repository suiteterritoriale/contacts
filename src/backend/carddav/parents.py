"""Keep the parent columns of an organization on a CardDAV update.

Clients can drop the X-LS-PARENT-* lines. Thus the update compares the
ORG of the PUT with the ORG of the served card to find which parent
columns changed. An empty parent line clears its column.
"""

from typing import Any

from core.models import ContactKind
from core.services.vcf_service import PARENT_LINES, org_units


def keep_parent(
    fields: dict[str, Any], body: bytes, served: dict[str, Any], served_card: str
) -> None:
    """Set the parent columns of an organization in *fields*.

    A parent line in the PUT sets its column, also when it is empty.
    Without the line, the column takes the value that a changed ORG gives,
    if this value is not empty. Else the column keeps the served value.
    """
    if fields["kind"] != ContactKind.ORG:
        return
    units = org_units(body)
    org = _org_values(
        fields, _trimmed(units.get("ORG")), _trimmed(org_units(served_card).get("ORG"))
    )
    for name, column in PARENT_LINES.items():
        if name in units:
            continue
        fields[column] = org.get(column) or served[column]


def _org_values(
    fields: dict[str, Any], units: list[str], served_units: list[str]
) -> dict[str, str]:
    """The parent columns that the ORG units of a PUT change.

    A client can rename an organization in FN only. When the first ORG
    unit is still the served name, only the department can change.
    """
    if units == served_units:
        return {}
    if units and served_units and units[0] == served_units[0]:
        return {"department": ", ".join(unit for unit in units[1:] if unit)}
    return {column: fields[column] for column in PARENT_LINES.values()}


def _trimmed(units: list[str] | None) -> list[str]:
    """The ORG *units* without the empty units at the end."""
    units = list(units or [])
    while units and not units[-1]:
        units.pop()
    return units
