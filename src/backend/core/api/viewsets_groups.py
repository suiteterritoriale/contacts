"""Web API for the contact groups."""

from enum import StrEnum
from uuid import UUID

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.db.models.functions import Coalesce

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions as drf_exceptions
from rest_framework import response, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request

from core import models
from core.api import permissions, serializers
from core.api.viewsets import (
    ActingUserMixin,
    _get_or_404,
    _save_or_name_clash,
    visible_contacts,
)
from core.entitlements import user_is_admin
from core.enums import ChannelScope, GroupAddOutcome
from core.services import address_book, user_transactions

# pylint: disable=too-many-ancestors


class AddMeErrorCode(StrEnum):
    """Why a user cannot add themselves to a group."""

    MISSING_ACCOUNT_EMAIL = "missing_account_email"
    MISSING_DIRECTORY_CARD = "missing_directory_card"


class ContactGroupViewSet(ActingUserMixin, viewsets.ModelViewSet):
    """CRUD for contact groups + membership management.

    Groups follow the same visibility rules as contacts: personal groups
    plus org-wide groups (owner NULL), which only the organization's
    administrators may create and edit (see ``ContactGroup.is_writable``).
    """

    queryset = models.ContactGroup.objects.none()
    serializer_class = serializers.ContactGroupSerializer
    pagination_class = None

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [
                (
                    permissions.IsEntitledToAccess
                    | permissions.channel_scope(ChannelScope.GROUPS_READ.value)
                )()
            ]
        return [permissions.IsEntitledToAccess()]

    def _visible_members(self):
        """Filter on ``members`` matching the rows the acting user may see."""
        user = self.acting_user
        return Q(
            members__deleted_at__isnull=True,
            members__in=models.Contact.objects.visible_to(user),
        )

    def get_queryset(self):
        user = self.acting_user
        return (
            serializers.visible_groups(user)
            .annotate(
                # An overlay and its parent are one logical contact.
                members_count=Count(
                    Coalesce("members__overlay_of_id", "members__id"),
                    filter=self._visible_members(),
                    distinct=True,
                ),
                is_favorite=Exists(
                    models.ContactGroup.favorited_by.through.objects.filter(
                        contactgroup_id=OuterRef("pk"), user_id=user.pk
                    )
                ),
            )
            .order_by("name")
        )

    def _check_writable(self, group):
        """Refuse a write the acting user may not make (``is_writable``)."""
        if not group.is_writable(self.acting_user):
            self.permission_denied(self.request, message="This group is read-only.")

    def perform_create(self, serializer):
        if serializer.validated_data.get("is_org_group") and not user_is_admin(
            self.acting_user
        ):
            self.permission_denied(
                self.request,
                message="Only an administrator can create a shared group.",
            )
        _save_or_name_clash(serializer, "You already have a group with this name.")

    def perform_update(self, serializer):
        self._check_writable(serializer.instance)
        _save_or_name_clash(serializer, "You already have a group with this name.")

    def perform_destroy(self, instance):
        self._check_writable(instance)
        instance.delete()

    @extend_schema(responses=serializers.ContactListSerializer(many=True))
    @action(detail=True, methods=["get"], url_path="contacts")
    def list_contacts(self, request, pk=None):  # pylint: disable=unused-argument
        """List the contacts belonging to this group.

        Members the acting user has overlaid are represented by their
        overlay (merged), matching the main list's "one entry" rule. Only
        members the user may see (own rows, org-wide rows) are listed: a
        provisioned org-wide group may hold other users' personal rows.
        """
        user = self.acting_user
        group = self.get_object()
        contacts = visible_contacts(user).filter(deleted_at__isnull=True)
        members = contacts.exclude(overlays__owner=user).filter(groups=group)
        # Overlays of members; an overlay that is itself a member (only the
        # admin can store one) is already listed.
        overlays = contacts.filter(
            owner=user, overlay_of__memberships__group=group
        ).exclude(memberships__group=group)
        rows = sorted(
            [*members, *overlays], key=lambda contact: (contact.sort_key, contact.pk)
        )
        serializer = serializers.ContactListSerializer(
            rows, many=True, context=self.get_serializer_context()
        )
        return response.Response(serializer.data)

    @extend_schema(
        request=serializers.GroupContactsSerializer,
        responses=serializers.GroupAddResultsSerializer,
    )
    @list_contacts.mapping.post
    def add_contacts(
        self,
        request: Request,
        pk: str | None = None,  # pylint: disable=unused-argument
    ) -> response.Response:
        """Add contacts to the group, by id, by email address or by name.

        An address gives the contact the user knows under it. A personal
        group creates the contact when there is none. A shared group only
        takes contacts the whole organization sees, as a personal contact
        would be an invisible member to everyone else: an address with no
        card in the directory is not added.

        A name alone always creates a contact in a personal group, as two
        people can have the same name. A shared group does not add it.

        An overlay is added through its parent, the canonical row. Nothing
        is added when an id is refused.
        """
        group = self.get_object()
        self._check_writable(group)
        payload = serializers.GroupContactsSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        entries = payload.validated_data["contacts"]
        user = self.acting_user
        with user_transactions.serialize_for_user(user):
            contacts = self._get_member_candidates(
                group, {entry["id"] for entry in entries if "id" in entry}
            )
            people = [
                (entry.get("email", ""), entry.get("name", ""))
                for entry in entries
                if "id" not in entry
            ]
            resolved = iter(
                address_book.resolve_or_create(
                    user, people, directory_only=group.is_org_group
                )
            )
            results = self._add_members(
                group,
                [
                    (contacts[entry["id"]], False) if "id" in entry else next(resolved)
                    for entry in entries
                ],
            )
        serializer = serializers.GroupAddResultsSerializer({"results": results})
        return response.Response(serializer.data)

    @staticmethod
    def _add_members(
        group: models.ContactGroup,
        contacts: list[tuple[models.Contact | None, bool]],
    ) -> list[dict]:
        """Add *contacts* to *group*, and give the result of each one.

        Each contact comes with whether the request created it. None stands
        for a person who is not in the directory.
        """
        rows = {
            contact.overlay_of_id or contact.pk
            for contact, _ in contacts
            if contact is not None
        }
        members = set(
            models.ContactGroupMembership.objects.filter(
                group=group, contact_id__in=rows
            ).values_list("contact_id", flat=True)
        )
        # A concurrent request can add the same contact: its row stays.
        models.ContactGroupMembership.objects.bulk_create(
            [
                models.ContactGroupMembership(group=group, contact_id=row)
                for row in rows - members
            ],
            ignore_conflicts=True,
        )
        results = []
        for contact, created in contacts:
            if contact is None:
                outcome = GroupAddOutcome.NOT_IN_DIRECTORY
            elif (row := contact.overlay_of_id or contact.pk) in members:
                outcome = GroupAddOutcome.ALREADY_MEMBER
            else:
                outcome = GroupAddOutcome.ADDED
                members.add(row)
            results.append(
                {
                    "outcome": outcome,
                    "contact_id": contact.pk if contact else None,
                    "created": created,
                }
            )
        return results

    def _get_member_candidates(
        self, group: models.ContactGroup, ids: set[UUID]
    ) -> dict[UUID, models.Contact]:
        """The contacts *ids*, by id. Refuse them all when one cannot join."""
        contacts = self._member_candidates().in_bulk(ids)
        if len(contacts) != len(ids):
            raise drf_exceptions.NotFound("Contact not found.")
        if group.is_org_group and any(
            (contact.overlay_of or contact).owner_id is not None
            for contact in contacts.values()
        ):
            raise drf_exceptions.ValidationError(
                {
                    "contacts": (
                        "Only contacts shared with the organization can join "
                        "a shared group."
                    )
                }
            )
        return contacts

    @extend_schema(
        parameters=[OpenApiParameter("contact_id", UUID, OpenApiParameter.PATH)],
        responses={204: None},
    )
    @action(detail=True, methods=["delete"], url_path="contacts/(?P<contact_id>[^/.]+)")
    def remove_contact(
        self,
        request: Request,  # pylint: disable=unused-argument
        contact_id: str,
        pk: str | None = None,  # pylint: disable=unused-argument
    ) -> response.Response:
        """Remove a contact from the group.

        Given an overlay, removes its parent's membership and its own.
        """
        group = self.get_object()
        self._check_writable(group)
        contact = _get_or_404(
            self._member_candidates(), contact_id, "Contact not found."
        )
        rows = [contact.pk]
        if contact.overlay_of_id:
            rows.append(contact.overlay_of_id)
        models.ContactGroupMembership.objects.filter(
            group=group, contact_id__in=rows
        ).delete()
        return response.Response(status=status.HTTP_204_NO_CONTENT)

    def _member_candidates(self) -> QuerySet[models.Contact]:
        """The contacts the acting user can add to or remove from a group.

        Trashed contacts are hidden from the roster, so they are left out.
        """
        return (
            models.Contact.objects.visible_to(self.acting_user)
            .select_related("overlay_of")
            .filter(deleted_at__isnull=True)
        )

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post", "delete"], url_path="favorite")
    def favorite(self, request, pk=None):  # pylint: disable=unused-argument
        """Star (POST) or unstar (DELETE) the group for the acting user.

        Allowed on read-only groups too: the star is per user, not a
        change to the shared row.
        """
        group = self.get_object()
        if request.method == "POST":
            group.favorited_by.add(self.acting_user)
        else:
            group.favorited_by.remove(self.acting_user)
        return response.Response(status=status.HTTP_204_NO_CONTENT)

    @staticmethod
    def _ensure_membership(group: models.ContactGroup, contact: models.Contact) -> None:
        """Add *contact* to *group*. Do nothing when it is already a member."""
        try:
            with transaction.atomic():
                models.ContactGroupMembership.objects.get_or_create(
                    group=group, contact=contact
                )
        except IntegrityError, DjangoValidationError:
            # A concurrent request added it: the membership exists.
            pass

    @extend_schema(methods=["GET"], responses=serializers.AddMeSerializer)
    @extend_schema(methods=["POST"], request=None, responses={204: None})
    @action(detail=True, methods=["get", "post"], url_path="add-me")
    def add_me(self, request, pk=None):  # pylint: disable=unused-argument
        """Show (GET) or add (POST) the card of the acting user in the group.

        GET only shows the card, or null. It changes nothing. POST adds the
        card, and can create it. The card is the one the user set as their
        own card. Without one, it is the card the user sees under their own
        email address, and it becomes their own card. Without such a card,
        POST creates a personal card from the account. A shared group takes
        only a card of the organization directory. When the own card is a
        personal card, a shared group takes the directory card, and the own
        card does not change.
        """
        group = self.get_object()
        user = self.acting_user
        if request.method != "POST":
            card = address_book.add_me_candidate(
                user, directory_only=group.is_org_group
            )
            if card is not None:
                # Read again with what the serializer shows for this user
                # only: their labels, the groups they see.
                card = visible_contacts(user).get(pk=card.pk)
            serializer = serializers.AddMeSerializer(
                {"contact": card}, context=self.get_serializer_context()
            )
            return response.Response(serializer.data)
        self._check_writable(group)
        with user_transactions.serialize_for_user(user):
            user.refresh_from_db(fields=["me_card"])
            if not user.email and user.me_card_id is None:
                raise drf_exceptions.ValidationError(
                    "Your account has no email address.",
                    code=AddMeErrorCode.MISSING_ACCOUNT_EMAIL,
                )
            canonical = address_book.resolve_or_create_me_card(
                user, directory_only=group.is_org_group
            )
            if canonical is None or (
                group.is_org_group and not address_book.in_directory(user, canonical)
            ):
                raise drf_exceptions.ValidationError(
                    "You have no card in the organization directory.",
                    code=AddMeErrorCode.MISSING_DIRECTORY_CARD,
                )
            self._ensure_membership(group, canonical)
            address_book.adopt_if_missing(user, canonical)
        return response.Response(status=status.HTTP_204_NO_CONTENT)
