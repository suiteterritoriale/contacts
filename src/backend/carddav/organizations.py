"""Reading an organization card of a CardDAV PUT against the served card.

A standalone card is read as ``core.services.vcf_service`` reads an
import. An update of an organization follows other rules, because many
clients drop the lines that they do not know:

- The X-LS-PARENT-* lines are the only way to change the parent. A
  missing line keeps its column, and an empty line clears it. ORG never
  changes the parent, because its meaning depends on FN. This is also
  true when the PUT turns the organization into a person: the served
  ORG held its name, not its parent.
- FN gives the name. When the card has no FN, the first ORG component
  gives it. The name thus depends only on the card, and a repeated PUT
  gives the same result.
- A card without a kind line keeps the stored kind.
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
    if served["kind"] != ContactKind.ORG:
        return
    for name, column in PARENT_LINES.items():
        fields[column] = org.parents.get(column, served[column])
        fields["vcard_extra"].pop(name, None)
    if fields["kind"] == ContactKind.ORG:
        first = org.org[0] if org.org else ""
        fields["full_name"] = org.fn or first or served["full_name"]
