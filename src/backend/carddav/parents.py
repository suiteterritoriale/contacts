"""Updating the parent of an organization card from a CardDAV PUT.

The parent of an organization is on the X-LS-PARENT-* lines of its card
(see ``core.services.vcf_service``). The parse of a single card cannot
tell a line that the client cleared from a line that it dropped. Only a
comparison with the card served before can.
"""

from typing import Any

from core.models import ContactKind
from core.services.vcf_service import PARENT_LINES, org_units


def keep_parent(
    fields: dict[str, Any], body: bytes, served: dict[str, Any], served_card: str
) -> None:
    """Keep the served parent of an organization where the client did not change it.

    A parent line that the client sends sets its column, and an empty one
    clears it. Many clients drop the lines that they do not know. Without
    its line, a column takes the value that ORG gives (see ``_org_values``).
    Else it keeps the served value.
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
    """The parent columns that the ORG units of a PUT give.

    The meaning of ORG depends on FN, but a client can change FN alone.
    Thus ORG is read against the served ORG, which holds the name of the
    organization. An unchanged ORG gives no column. An ORG that starts
    with the served name gives the department only. Another ORG gives the
    columns that the parse of the card reads.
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
