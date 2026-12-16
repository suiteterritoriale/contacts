"""Apply the CardDAV update rules to an organization card.

Clients can drop the lines that they do not know. A card without a kind
line keeps the stored kind.

When a contact stays an organization, only the X-LS-PARENT-* lines
change its parent. A missing line keeps its value. An empty line clears
it. The first value that is not empty among FN, the first ORG component
and the stored name gives the name.

A change of kind follows the import rules. Thus, when an organization
becomes a person, ORG gives its company and department. The
X-LS-PARENT-* lines stay on the card as unmodeled lines.
"""

from typing import Any

from core.models import ContactKind
from core.services.vcf_service import PARENT_LINES, OrgLines


def read_update(fields: dict[str, Any], org: OrgLines, served: dict[str, Any]) -> None:
    """Change the standalone *fields* of a PUT to follow the update rules.

    *org* holds the organization lines of the PUT. *served* holds the
    fields of the served card.
    """
    if org.kind is None:
        fields["kind"] = served["kind"]
    if served["kind"] != ContactKind.ORG or fields["kind"] != ContactKind.ORG:
        return
    for name, column in PARENT_LINES.items():
        fields[column] = org.parents.get(column, served[column])
        fields["vcard_extra"].pop(name, None)
    first = org.org[0] if org.org else ""
    fields["full_name"] = org.fn or first or served["full_name"]
