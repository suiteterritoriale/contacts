"""Request and response shapes of the /external_api/ endpoints.

Contacts and groups are JSContact cards (RFC 9553), built by
``core.services.jscontact``. The card serializers below only describe them
for the OpenAPI schema. Keys that aren't Python names (``@type``, vendor
properties with their configurable prefix) are added in ``get_fields``.
"""

import uuid
from typing import Any

from drf_spectacular.utils import PolymorphicProxySerializer
from rest_framework import serializers

from core.enums import Scope
from core.models import Contact, ContactGroup, Correspondent, FormOfAddress
from core.services import interactions, jscontact
from core.services import search as search_service

# pylint: disable=abstract-method


class NameComponentSerializer(serializers.Serializer):
    """One part of a name."""

    kind = serializers.ChoiceField(
        choices=["title", "given", "given2", "surname", "credential"]
    )
    value = serializers.CharField()


class NameSerializer(serializers.Serializer):
    """A JSContact Name: the displayed name and its parts."""

    full = serializers.CharField(help_text="Displayed name.")
    components = NameComponentSerializer(many=True, required=False)


class NamePatchSerializer(NameSerializer):
    """A Name in a contact change. Without ``full``, Contacts composes it."""

    full = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text="Displayed name. When it is absent, empty, the name of the "
        "components or an email address, Contacts shows the name of the "
        "components, else the first address. The stored name, sent back "
        "unchanged, stays, also when it is an address. Without ``components``, the "
        "components of the contact and its form of address stay.",
    )


class EmailAddressSerializer(serializers.Serializer):
    """A JSContact EmailAddress."""

    address = serializers.EmailField()
    contexts = serializers.DictField(
        child=serializers.BooleanField(),
        required=False,
        help_text='{"work": true} or {"private": true}.',
    )
    pref = serializers.IntegerField(
        required=False,
        min_value=1,
        max_value=100,
        help_text="1 on the preferred address.",
    )
    label = serializers.CharField(required=False, help_text="Free-text type.")


class NicknameSerializer(serializers.Serializer):
    """A JSContact Nickname."""

    name = serializers.CharField()


class OrgUnitSerializer(serializers.Serializer):
    """A unit (department) of an organization."""

    name = serializers.CharField()


class OrganizationSerializer(serializers.Serializer):
    """A JSContact Organization: company and department."""

    name = serializers.CharField(required=False)
    units = OrgUnitSerializer(many=True, required=False)


class TitleSerializer(serializers.Serializer):
    """A JSContact Title (job title)."""

    kind = serializers.ChoiceField(choices=["title"])
    name = serializers.CharField()


class TitlePatchSerializer(TitleSerializer):
    """A Title in a contact change: ``kind`` is "title" if absent."""

    kind = serializers.ChoiceField(choices=["title"], required=False)


class MediaSerializer(serializers.Serializer):
    """A JSContact Media: the URL of the photo.

    An https photo keeps its URL. A photo stored in Contacts gets a signed
    URL to the photo endpoint, under ``APP_URL``.
    """

    kind = serializers.ChoiceField(choices=["photo"])
    uri = serializers.URLField()


class _CardSerializer(serializers.Serializer):
    """Base of the card schemas: fields whose keys aren't Python names."""

    card_kinds = ()

    def card_fields(self):
        """Fields specific to the kind of card, keyed by property name."""
        return {}

    def vendor_fields(self):
        """Vendor properties, by unprefixed name."""
        return {}

    def get_fields(self):
        fields = {
            "@type": serializers.ChoiceField(choices=["Card"]),
            "version": serializers.ChoiceField(choices=[jscontact.VERSION]),
            "uid": serializers.CharField(help_text='"urn:uuid:" and the row id.'),
            "kind": serializers.ChoiceField(choices=self.card_kinds),
            "name": NameSerializer(),
            **self.card_fields(),
        }
        for name, field in self.vendor_fields().items():
            fields[jscontact.vendor(name)] = field
        return fields


class ContactCardSerializer(_CardSerializer):
    """A contact as a JSContact card (schema only).

    An overlay (the user's local copy of a read-only contact) is shown
    merged, under its own uid. A structure is of kind ``org``.
    """

    card_kinds = (jscontact.INDIVIDUAL, jscontact.ORG)

    def card_fields(self):
        return {
            "nicknames": serializers.DictField(
                child=NicknameSerializer(), required=False
            ),
            "emails": serializers.DictField(
                child=EmailAddressSerializer(),
                required=False,
                help_text="By id (e1, e2...); the preferred one has pref 1.",
            ),
            "organizations": serializers.DictField(
                child=OrganizationSerializer(), required=False
            ),
            "titles": serializers.DictField(child=TitleSerializer(), required=False),
            "media": serializers.DictField(
                child=MediaSerializer(),
                required=False,
                help_text="A photo stored in Contacts has a signed URL that "
                "expires. To show the photo for longer, get the card again.",
            ),
        }

    def vendor_fields(self):
        return {
            "formOfAddress": serializers.ChoiceField(
                choices=[value for value in FormOfAddress.values if value],
                required=False,
                help_text="Absent when not stated.",
            ),
            "scope": serializers.ChoiceField(
                choices=[scope.value for scope in Scope],
                help_text="The address book that the contact is in. personal: "
                "a contact of the user, or an address collected from the "
                "user's interactions. organization: a contact that the "
                "organization shares. The private copy that a user keeps of "
                "an organization contact is also organization, but its "
                "changes are private to the user.",
            ),
            "isCollected": serializers.BooleanField(
                required=False,
                help_text="Only as true: an address collected from the user's "
                "interactions, not in their address book. Its uid works until "
                "the address merges into a contact or the user deletes it. "
                "Prefer to report it by address: the address still resolves "
                "after the merge.",
            ),
            "source": serializers.CharField(
                allow_blank=True,
                help_text='"" or the directory the contact is synced from.',
            ),
        }


class ContactCardPatchSerializer(serializers.Serializer):
    """Body of a contact change: the card properties a change sets (schema only).

    Each property is optional. ``null`` clears it, if the contact keeps a
    name or an email address.
    """

    def get_fields(self) -> dict[str, serializers.Field]:
        card_schema = ContactCardSerializer()
        fields = {
            "name": NamePatchSerializer(),
            **card_schema.card_fields(),
            "titles": serializers.DictField(child=TitlePatchSerializer()),
        }
        del fields["media"]
        fields[jscontact.vendor("formOfAddress")] = card_schema.vendor_fields()[
            "formOfAddress"
        ]
        for field in fields.values():
            field.required = False
            field.allow_null = True
        return fields


class GroupCardSerializer(_CardSerializer):
    """A group as a JSContact card of kind "group" (schema only).

    Members aren't listed (``members`` would hold all of them): their count
    is, and the group members endpoint lists them.
    """

    card_kinds = (jscontact.GROUP,)

    def card_fields(self):
        return {
            "emails": serializers.DictField(
                child=EmailAddressSerializer(),
                required=False,
                help_text="Only for an addressable group (a shared mailbox).",
            ),
        }

    def vendor_fields(self):
        return {
            "scope": serializers.ChoiceField(
                choices=[scope.value for scope in Scope],
                help_text="personal: the user's own group. "
                "organization: shared with the whole organization.",
            ),
            "source": serializers.CharField(allow_blank=True),
            "membersCount": serializers.IntegerField(
                help_text="Visible members; the members endpoint lists them."
            ),
        }


def card(kind: str, row: Contact | Correspondent | ContactGroup) -> dict[str, Any]:
    """One search result, as a card."""
    if kind == search_service.CONTACT:
        return jscontact.contact_card(row)
    if kind == search_service.CORRESPONDENT:
        return jscontact.correspondent_card(row)
    return jscontact.group_card(row)


class SearchResponseSerializer(serializers.Serializer):
    """Response of the search endpoint (schema only)."""

    results = PolymorphicProxySerializer(
        component_name="Card",
        serializers={
            jscontact.INDIVIDUAL: ContactCardSerializer,
            jscontact.ORG: ContactCardSerializer,
            jscontact.GROUP: GroupCardSerializer,
        },
        resource_type_field_name="kind",
        many=True,
    )


class SearchQuerySerializer(serializers.Serializer):
    """Query parameters of the search endpoint."""

    q = serializers.CharField(
        required=False,
        default="",
        allow_blank=True,
        max_length=200,
        trim_whitespace=True,
        help_text="Empty: the contacts and groups the user interacts with most.",
    )
    kind = serializers.CharField(
        required=False,
        default=",".join(jscontact.KINDS),
        help_text="Comma-separated card kinds to return. "
        '"individual": persons, and the collected addresses, whose kind is '
        'not known. "org": structures. "group": groups.',
    )
    limit = serializers.IntegerField(
        required=False, default=10, min_value=1, max_value=50
    )

    def validate_kind(self, value):
        """A non-empty subset of the card kinds."""
        kinds = [kind.strip() for kind in value.split(",") if kind.strip()]
        if not kinds or not set(kinds).issubset(jscontact.KINDS):
            raise serializers.ValidationError(
                f"Use a comma-separated list of: {', '.join(jscontact.KINDS)}."
            )
        return tuple(dict.fromkeys(kinds))


# Items per interactions call: an email to a whole department, reported by a
# service channel, can name hundreds of people.
MAX_TOKEN_ITEMS = 50
MAX_CHANNEL_ITEMS = 500


class InteractionItemSerializer(serializers.Serializer):
    """A card the user interacted with, by uid or by address.

    ``{"uid": …}`` for a card picked from the search, of any kind. The uid
    of a collected address works until it merges or the user deletes it.
    Contacts looks up a uid in each table and expects at most one match:
    the ids are random UUIDs. ``{"email": …}`` when the app only knows the
    address: Contacts finds the contact or group behind it. Else, for a
    kind that collects, Contacts keeps the address for the user, with
    ``name``.
    """

    uid = serializers.CharField(
        required=False, help_text='A card uid ("urn:uuid:…") from the search.'
    )
    email = serializers.EmailField(required=False, max_length=254)
    name = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=255,
        help_text="With email: the name the app shows for the address. "
        "It names a new collected address, or fills the empty name of one.",
    )

    def validate(self, attrs):
        """Exactly one of uid and email, as the interactions service's item."""
        if bool(attrs.get("uid")) == bool(attrs.get("email")):
            raise serializers.ValidationError("Give either a uid or an email.")
        if attrs.get("email"):
            return {
                "type": interactions.EMAIL,
                "value": attrs["email"],
                "name": attrs.get("name", ""),
            }
        try:
            row_id = uuid.UUID(jscontact.parse_uid(attrs["uid"]))
        except ValueError as exc:
            raise serializers.ValidationError(
                {"uid": "Not a card uid from this service."}
            ) from exc
        return {"type": interactions.UID, "id": row_id}


KIND_HELP = (
    "What happened: share, email_sent, email_received, event_invite, "
    "mention... (see INTERACTION_KINDS). Each app may report its own kinds only."
)


class ReportSerializer(serializers.Serializer):
    """What the reports of interactions have in common: a kind and a user."""

    kind = serializers.CharField(help_text=KIND_HELP)
    on_behalf_of = serializers.CharField(
        required=False,
        help_text="Service channels only: the email or sub of the user the "
        "interaction is for.",
    )
    sub = serializers.CharField(
        required=False,
        help_text="Service channels only: the sub of the on_behalf_of user at "
        "the identity provider. It comes before their email. A channel with "
        "the interactions:create_user scope needs it to create an unknown user.",
    )

    def validate_kind(self, value):
        """A kind this instance knows."""
        if value not in interactions.kinds():
            raise serializers.ValidationError(
                f"Unknown kind. Use one of: {', '.join(interactions.kinds())}."
            )
        return value


class InteractionsRequestSerializer(ReportSerializer):
    """Body of the interactions endpoint: one event and the people in it."""

    kind = serializers.CharField(required=False, default="share", help_text=KIND_HELP)
    items = InteractionItemSerializer(
        many=True,
        min_length=1,
        max_length=MAX_CHANNEL_ITEMS,
        help_text=f"Up to {MAX_TOKEN_ITEMS} with a user token, "
        f"{MAX_CHANNEL_ITEMS} with a service channel.",
    )

    def validate_items(self, value):
        """No more items than the caller may send."""
        limit = self.context.get("max_items", MAX_TOKEN_ITEMS)
        if len(value) > limit:
            raise serializers.ValidationError(f"Send at most {limit} items.")
        return value


# Dates per history call, all addresses together.
MAX_HISTORY_EVENTS = 10_000
# Far above any real history. The counts of MAX_CHANNEL_ITEMS addresses can go
# to one row, and their sum must fit in its integer column.
MAX_HISTORY_COUNT = 4_000_000


class HistoryEventSerializer(serializers.Serializer):
    """One past event with the address, and how many people it had."""

    at = serializers.DateTimeField(help_text="A date in the future counts as now.")
    people = serializers.IntegerField(
        required=False, default=1, min_value=1, max_value=1_000_000
    )


class HistoryItemSerializer(serializers.Serializer):
    """The whole history of the user with one address."""

    email = serializers.EmailField(max_length=254)
    name = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=255,
        help_text="The name the app shows for the address, as in /interactions/.",
    )
    count = serializers.IntegerField(
        min_value=1,
        max_value=MAX_HISTORY_COUNT,
        help_text="All the events with the address, whatever their age.",
    )
    last_at = serializers.DateTimeField(
        help_text="The date of the last event. A date in the future counts as now."
    )
    recent = HistoryEventSerializer(
        many=True,
        required=False,
        help_text="The events of the last 12 months. Without any, last_at "
        "counts as one event with one person.",
    )


class HistoryRequestSerializer(ReportSerializer):
    """Body of the history endpoint: addresses, each with its whole history."""

    items = HistoryItemSerializer(
        many=True,
        min_length=1,
        max_length=MAX_CHANNEL_ITEMS,
        help_text=f"Up to {MAX_CHANNEL_ITEMS} addresses, and "
        f"{MAX_HISTORY_EVENTS} dates in all.",
    )

    def validate_items(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """No more dates than one call may send."""
        if sum(len(item.get("recent", ())) for item in value) > MAX_HISTORY_EVENTS:
            raise serializers.ValidationError(
                f"Send at most {MAX_HISTORY_EVENTS} dates."
            )
        return value


class AddContactSerializer(serializers.Serializer):
    """Body of the "Add as contact" endpoint."""

    email = serializers.EmailField()
    name = serializers.CharField(
        required=False,
        default="",
        allow_blank=True,
        max_length=255,
        help_text="Shown name; the address is shown when empty.",
    )


class GroupMembersResponseSerializer(serializers.Serializer):
    """Response of the group members endpoint (schema only)."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    group = GroupCardSerializer()
    results = ContactCardSerializer(many=True)
