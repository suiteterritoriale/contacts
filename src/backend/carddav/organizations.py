"""Reading an organization card of a CardDAV PUT against the served card.

A standalone card is read as ``core.services.vcf_service`` reads an
import. An update of an organization follows other rules, because many
clients drop the lines that they do not know:

- The X-LS-PARENT-* lines are the only way to change the parent. A
  missing line keeps its column, and an empty line clears it. ORG never
  changes the parent, because its meaning depends on FN.
- FN gives the name. When the card has no FN, the first ORG component
  gives it. The name thus depends only on the card, and a repeated PUT
  gives the same result.
- A card without a kind line keeps the stored kind.

These rules apply only when the stored kind and the kind of the PUT are
both organization. A PUT that changes the kind is read as an import:
the next PUT of the same card then reads it with the same rules. When an
organization becomes a person, its ORG gives the company, and the
X-LS-PARENT-* lines stay on the card as they are.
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
