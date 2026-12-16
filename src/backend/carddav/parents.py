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
    its line, a column takes the value that a changed ORG gives. Else it
    keeps the served value. The meaning of ORG depends on FN, thus an
    unchanged ORG does not change a column when only FN changes.
    """
    if fields["kind"] != ContactKind.ORG:
        return
    units = org_units(body)
    org_changed = units.get("ORG") != org_units(served_card).get("ORG")
    for name, column in PARENT_LINES.items():
        if name in units or (org_changed and fields[column]):
            continue
        fields[column] = served[column]
