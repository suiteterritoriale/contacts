"""vCard (.vcf) parsing and serialization.

Reads vCard 3.0 and 4.0 (vobject splits and unfolds the lines), writes
3.0. Values are decoded and encoded here rather than by vobject, whose text
behavior truncates any value at its first unescaped comma.

Every property maps to Contact columns, and whatever the columns cannot
hold is kept in ``Contact.vcard_extra`` as raw content lines keyed by
property name, so parse -> serialize -> parse is stable:

- properties without a column (UID, KEY, X-*, ...) verbatim;
- a modeled property whose line carries more than its column (a group,
  extra TYPE values, ADR components, a list of values in one N component,
  more ORG units) as a "shadow" line. Serialization writes the shadow back
  instead of rebuilding the line, as long as it still decodes to the
  column's current value; once the column is edited it is ignored. A line
  equal to the rebuilt line is not kept. Thus an N honorific in the export
  language follows a later change of that language. The prefix of an N
  shadow is written as one value, as in a rebuilt line;
- later instances of a single-column property (a second ORG, NOTE, ...)
  verbatim, written back after the modeled lines.

Mappings: FN <-> full_name; N <-> family_name, given_name, middle_name,
form_of_address (an honorific in the export language) plus honorific_prefix,
honorific_suffix; KIND or Apple's X-ABShowAs <-> kind; NICKNAME <->
nickname; ORG <-> company and department (see ``parsing._read_org``); PHOTO <->
photo; CATEGORIES <-> the owner's labels (parsed as ``label_names``).
GRAMGENDER is not modeled: it does not give a form of address, and stays a
raw line. A card with only FN keeps it whole: splitting it would misfile
single names, multi-word family names and family-name-first orders. A row
without an owner has no labels: its stored CATEGORIES lines are written
back verbatim.
"""

from core.services.vcf.parsing import (
    InvalidVCardError,
    OrgLines,
    contains_vcard,
    parse_one_card,
    parse_vcf,
    parse_vcf_file,
)
from core.services.vcf.properties import (
    PARENT_LINES,
    PENDING_MEMBERS,
    card_uid,
    member_ref,
    ref_uids,
    stored_uid,
)
from core.services.vcf.serialization import (
    CARD_FORMAT_VERSION,
    card_format,
    contact_label_names,
    formatted_name,
    serialize_contact,
    serialize_contacts,
    serialize_group,
    structured_name,
    structured_name_text,
)
from core.services.vcf.text import (
    FOLD_AT,
)

__all__ = [
    "CARD_FORMAT_VERSION",
    "FOLD_AT",
    "InvalidVCardError",
    "OrgLines",
    "PARENT_LINES",
    "PENDING_MEMBERS",
    "card_format",
    "card_uid",
    "contact_label_names",
    "contains_vcard",
    "formatted_name",
    "member_ref",
    "parse_one_card",
    "parse_vcf",
    "parse_vcf_file",
    "ref_uids",
    "serialize_contact",
    "serialize_contacts",
    "serialize_group",
    "stored_uid",
    "structured_name",
    "structured_name_text",
]
