"""Web API for the contact groups."""

from enum import StrEnum

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.db.models.functions import Coalesce

from drf_spectacular.utils import extend_schema
from rest_framework import exceptions as drf_exceptions
from rest_framework import response, status, viewsets
from rest_framework.decorators import action

from core import models
from core.api import permissions, serializers
from core.api.viewsets import (
    ActingUserMixin,
    _get_or_404,
    _save_or_name_clash,
    visible_contacts,
)
from core.entitlements import user_is_admin
from core.enums import ChannelScope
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

    @extend_schema(request=serializers.GroupMemberSerializer, responses={204: None})
    @action(detail=True, methods=["post"], url_path="add-contact")
    def add_contact(self, request, pk=None):  # pylint: disable=unused-argument
        """Add a contact to the group. Body: {"contact_id": <uuid>}.

        An overlay is added through its parent, the canonical row. A shared
        group only takes contacts the whole organization sees: a personal
        contact would be an invisible member to everyone else.
        """
        group = self.get_object()
        self._check_writable(group)
        contact = self._get_member_candidate(request)
        canonical = contact.overlay_of or contact
        if group.is_org_group and canonical.owner_id is not None:
            raise drf_exceptions.ValidationError(
                {
                    "contact_id": (
                        "Only contacts shared with the organization can join "
                        "a shared group."
                    )
                }
            )
        self._ensure_membership(group, canonical)
        return response.Response(status=status.HTTP_204_NO_CONTENT)

    @staticmethod
    def _ensure_membership(group, contact):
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
            canonical = address_book.resolve_or_create_own_card(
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

    @extend_schema(request=serializers.GroupMemberSerializer, responses={204: None})
    @action(detail=True, methods=["post"], url_path="remove-contact")
    def remove_contact(self, request, pk=None):  # pylint: disable=unused-argument
        """Remove a contact from the group. Body: {"contact_id": <uuid>}.

        Given an overlay, removes its parent's membership and its own.
        """
        group = self.get_object()
        self._check_writable(group)
        contact = self._get_member_candidate(request)
        rows = [contact.pk]
        if contact.overlay_of_id:
            rows.append(contact.overlay_of_id)
        models.ContactGroupMembership.objects.filter(
            group=group, contact_id__in=rows
        ).delete()
        return response.Response(status=status.HTTP_204_NO_CONTENT)

    def _get_member_candidate(self, request):
        """Resolve the contact named by the request body, within visibility.

        Trashed contacts are hidden from the roster, so they cannot be
        added to (or removed from) a group either.
        """
        payload = serializers.GroupMemberSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        user = self.acting_user
        return _get_or_404(
            models.Contact.objects.visible_to(user)
            .select_related("overlay_of")
            .filter(deleted_at__isnull=True),
            payload.validated_data["contact_id"],
            "Contact not found.",
        )
