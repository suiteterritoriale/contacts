"""Reading an organization card of a CardDAV PUT against the served card.

A standalone card is read as ``core.services.vcf_service`` reads an
import. An update of an organization follows other rules, because many
clients drop the lines that they do not know:

- The X-LS-PARENT-* lines are the only way to change the parent. A
  missing line keeps its column, and an empty line clears it. ORG never
  changes the parent, because its meaning depends on FN. This is also
  true when the PUT turns the organization into a person: the served
  ORG held its name, not its parent.
- ORG is the name that Apple Contacts shows. Thus a new first ORG
  component renames the organization, unless FN changes too. Then FN
  wins.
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
        fields["full_name"] = _name(org, served["full_name"])


def _name(org: OrgLines, served_name: str) -> str:
    """The name of an organization after an update.

    The served FN and the first served ORG component are both this name.
    """
    if org.fn and org.fn != served_name:
        return org.fn
    if org.org and org.org[0] and org.org[0] != served_name:
        return org.org[0]
    return served_name
