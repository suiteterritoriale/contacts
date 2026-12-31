"""Endpoints other Suite apps call on behalf of their user.

Most endpoints take the user's own access token, introspected at the
authorization server (``ResourceServerAuthentication``), and limited to the
apps listed in ``OIDC_RS_ALLOWED_AUDIENCES``. What a user sees here is what
they see in Contacts: the same visibility rules apply.

Two exceptions: a service can report interactions, one by one or a whole
history, with the API key of its channel, and the photo endpoint takes no
authentication (its signed URL is the access control).
"""

import logging
import uuid
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import OperationalError, connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.http import Http404, HttpRequest, HttpResponse
from django.utils.cache import get_conditional_response
from django.views.decorators.http import require_safe

from drf_spectacular.utils import OpenApiParameter, extend_schema
from lasuite.oidc_resource_server.authentication import ResourceServerAuthentication
from prometheus_client import Counter
from rest_framework import exceptions, response, status, views
from rest_framework.request import Request

from core import metrics, models
from core.api.permissions import IsEntitledToAccess, channel_scope
from core.api.serializers import ContactSerializer
from core.api.viewsets import Pagination
from core.authentication.channel import (
    ChannelApiKeyAuthentication,
    resolve_acting_user,
)
from core.enums import ChannelScope, ChannelScopeLevel, Scope
from core.services import (
    address_book,
    correspondents,
    jscontact,
    photos,
    user_transactions,
)
from core.services import interactions as interactions_service
from core.services import search as search_service

from . import serializers
from .permissions import ResourceServerClientPermission
from .throttles import ExternalRateThrottle

logger = logging.getLogger(__name__)

EXTERNAL_API_REQUESTS = Counter(
    "contacts_external_api_requests_total",
    "Answers of the external API views, by client application, endpoint and status.",
    ["client", "endpoint", "status"],
)


class SearchTimeout(exceptions.APIException):
    """The search took longer than its database budget."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "The search took too long. Try a longer query."
    default_code = "search_timeout"


class ExternalAPIView(views.APIView):
    """Base of the /external_api/ endpoints."""

    authentication_classes = [ResourceServerAuthentication]
    permission_classes = [ResourceServerClientPermission, IsEntitledToAccess]
    throttle_classes = [ExternalRateThrottle]

    # The caller in the metrics, once its authentication succeeds.
    metrics_client = "unknown"

    def perform_authentication(self, request: Request) -> None:
        super().perform_authentication(request)
        self.metrics_client = _metrics_client(request)

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        answer = super().dispatch(request, *args, **kwargs)
        metrics.count(
            EXTERNAL_API_REQUESTS,
            client=self.metrics_client,
            endpoint=request.resolver_match.view_name,
            status=answer.status_code,
        )
        return answer


def _metrics_client(request: Request) -> str:
    """Name the authenticated caller of an external API request in the metrics.

    The name is the audience of an allowed token, or the name of a service
    channel. Users name their own channels, so these share one name.
    """
    if isinstance(request.auth, models.Channel):
        if request.auth.scope_level == ChannelScopeLevel.USER:
            return "channel"
        return f"channel:{request.auth.name}"
    audience = getattr(request, "resource_server_token_audience", None)
    if audience in settings.OIDC_RS_ALLOWED_AUDIENCES:
        return audience
    return "unknown"


class SearchView(ExternalAPIView):
    """Search the user's contacts and groups, ranked for a share picker."""

    throttle_scope = "external_search"

    @extend_schema(
        operation_id="external_search",
        parameters=[serializers.SearchQuerySerializer],
        responses=serializers.SearchResponseSerializer,
        tags=["external"],
    )
    def get(self, request):
        """Contacts and groups matching ``q``, as JSContact cards, best first.

        Ranked by how often and how recently the user picked them (see
        ``/interactions/``), then the user's favorites, then names or
        addresses where a word starts with ``q``, then those containing it.
        Only contacts with an email address are returned.
        """
        params = serializers.SearchQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    # A limit on each SQL query of this search, not on the
                    # request as a whole, so one bad plan can't pile up.
                    # SET LOCAL ends with the transaction: other requests
                    # on this connection keep no limit.
                    cursor.execute(
                        "SET LOCAL statement_timeout = %s",
                        [settings.SEARCH_STATEMENT_TIMEOUT_MS],
                    )
                results = search_service.search(
                    request.user,
                    params.validated_data["q"],
                    kinds=params.validated_data["kind"],
                    limit=params.validated_data["limit"],
                )
                data = [serializers.card(kind, row) for kind, row in results]
        except OperationalError as exc:
            # statement_timeout cancels the query (QueryCanceled).
            logger.warning("Search timed out for user %s", request.user.pk)
            raise SearchTimeout() from exc
        return response.Response({"results": data})


class InteractionsView(ExternalAPIView):
    """Record what the user interacted with, to rank it higher next time.

    Also open to service channels with the ``interactions:write`` scope, for
    events that happen without a user session (an email received): they
    name the user with ``on_behalf_of``.
    """

    authentication_classes = [ResourceServerAuthentication, ChannelApiKeyAuthentication]
    permission_classes = [
        (ResourceServerClientPermission & IsEntitledToAccess)
        | channel_scope(ChannelScope.INTERACTIONS_WRITE.value)
    ]
    throttle_scope = "external_interactions"

    @extend_schema(
        operation_id="external_interactions",
        request=serializers.InteractionsRequestSerializer,
        responses={204: None},
        tags=["external"],
    )
    def post(self, request):
        """Record one event (a share, an email...) with the people in it.

        Called after the event happened, not on every click. Each kind
        weighs what INTERACTION_KINDS says, less per person past
        INTERACTION_MASS_THRESHOLD people. Items the user can't see are
        ignored, so the answer never tells whether an id exists.
        """
        is_channel = isinstance(request.auth, models.Channel)
        body = serializers.InteractionsRequestSerializer(
            data=request.data,
            context={
                "max_items": serializers.MAX_CHANNEL_ITEMS
                if is_channel
                else serializers.MAX_TOKEN_ITEMS
            },
        )
        body.is_valid(raise_exception=True)
        kind = body.validated_data["kind"]
        user = self.reported_user(request, kind, body.validated_data.get("sub"))
        interactions_service.record(user, kind, body.validated_data["items"])
        return response.Response(status=status.HTTP_204_NO_CONTENT)

    def reported_user(
        self, request: Request, kind: str, sub: str | None
    ) -> models.User:
        """The user of a report of *kind*: the token's, or the on_behalf_of user.

        Refuses a kind that the caller may not report. *sub* is the one of the
        body. An unknown user can be created only for a kind that collects:
        anyone can send an email to anyone, so an email received must not
        create an account.
        """
        if kind not in self.allowed_kinds(request):
            raise exceptions.PermissionDenied(
                f"This application may not report {kind!r} interactions."
            )
        return resolve_acting_user(
            request,
            sub=request.query_params.get("sub") or sub,
            create=interactions_service.collects(kind),
        )

    @staticmethod
    def allowed_kinds(request):
        """The kinds the calling app or channel may report (EXTERNAL_API)."""
        config = settings.EXTERNAL_API.get("interactions", {})
        if isinstance(request.auth, models.Channel):
            return config.get("channel_kinds", [])
        audience = getattr(request, "resource_server_token_audience", None)
        return config.get("kinds", {}).get(audience, [])


class InteractionsHistoryView(InteractionsView):
    """Take the past interactions of a user that another app knows.

    For service channels only: an app does it for all its users, without
    their session.
    """

    authentication_classes = [ChannelApiKeyAuthentication]
    permission_classes = [channel_scope(ChannelScope.INTERACTIONS_WRITE.value)]

    @extend_schema(
        operation_id="external_interactions_history",
        request=serializers.HistoryRequestSerializer,
        responses={204: None},
        tags=["external"],
    )
    def post(self, request: Request) -> response.Response:
        """Give the whole history of the user with each address.

        For the events that ``/interactions/`` did not get: those before the
        app reported them, those of an import, the lost reports. Contacts
        keeps the higher of what it has and what it gets, never the sum, so
        the same call can be sent again.
        """
        body = serializers.HistoryRequestSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        kind = body.validated_data["kind"]
        user = self.reported_user(request, kind, body.validated_data.get("sub"))
        interactions_service.record_history(user, kind, body.validated_data["items"])
        return response.Response(status=status.HTTP_204_NO_CONTENT)


class AddContactView(ExternalAPIView):
    """Add an address to the user's contacts ("Add as contact" buttons)."""

    throttle_scope = "external_contacts"

    @extend_schema(
        operation_id="external_add_contact",
        request=serializers.AddContactSerializer,
        responses={
            200: serializers.ContactCardSerializer,
            201: serializers.ContactCardSerializer,
        },
        tags=["external"],
    )
    def post(self, request):
        """Create a personal contact for an address, or return the known one.

        ``201`` with the new contact, or ``200`` with the contact the user
        already sees under that address (their own or the organization's):
        calling twice is harmless. A new contact gets a one-time boost in
        the ranking (the ``added_as_contact`` kind). A known contact does not
        change: ``PATCH /contacts/{uid}/`` changes it.
        """
        body = serializers.AddContactSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        user = request.user
        email = body.validated_data["email"].strip()
        if interactions_service.is_own_address(user, email):
            raise exceptions.ValidationError({"email": "This is your own address."})

        with user_transactions.serialize_for_user(user):
            existing = address_book.find(user, email)
            if existing is not None:
                correspondents.merge_address(user, email, existing)
                return response.Response(jscontact.contact_card(existing))
            contact = models.Contact(
                owner=user,
                organization_id=user.organization_id,
                scope=Scope.PERSONAL,
                full_name=body.validated_data["name"].strip(),
                emails=[{"type": "", "value": email}],
                created_by=user,
                updated_by=user,
            )
            contact.save()
            correspondents.merge_address(user, email, contact)
            if "added_as_contact" in settings.INTERACTION_KINDS:
                models.Interaction.record(
                    user,
                    contact=contact,
                    weight=interactions_service.weight("added_as_contact"),
                )
        return response.Response(
            jscontact.contact_card(contact),
            status=status.HTTP_201_CREATED,
        )


class UpdateContactView(ExternalAPIView):
    """Change a contact of the user with a partial JSContact card."""

    throttle_scope = "external_contacts"

    @extend_schema(
        operation_id="external_update_contact",
        request=serializers.ContactCardPatchSerializer,
        responses=serializers.ContactCardSerializer,
        tags=["external"],
    )
    def patch(self, request: Request, uid: str) -> response.Response:
        """Replace the properties in the body, and return the merged card.

        Each property in the body replaces the value of the contact as a
        whole, and ``null`` clears it. A property that is not in the body
        does not change. Exceptions for ``name``: its components also set the
        form of address, and ``full`` without components changes only the
        displayed name.

        A contact the user can't edit (synced, or the organization's for a
        user who is not an administrator) is changed in the user's own copy
        (an overlay). The response is the card that the user sees: it has the
        uid of the copy when there is one, else the uid of the contact.

        The fields of the body are compared with the current card. Only the
        fields that are different are written. Thus an overlay keeps the
        live value of the other fields. A body that changes nothing writes
        nothing and creates no copy. A card that the client got before can
        overwrite changes made since then.
        """
        try:
            fields = jscontact.contact_fields(request.data)
        except DjangoValidationError as exc:
            raise exceptions.ValidationError(
                exc.message_dict if hasattr(exc, "error_dict") else exc.messages
            ) from exc
        user = request.user
        with user_transactions.serialize_for_user(user):
            target = self._get_contact_for_update(user, uid)
            # A trashed overlay hides its parent, also from an administrator.
            overlay = self._get_overlay_for_update(user, target)
            writable = target.is_writable(user)
            contact = target if writable else overlay or target
            card = jscontact.contact_card(contact)
            current = {
                field: contact.merged_value(field)
                for field in ("full_name", *models.NAME_PARTS)
            }
            fields = jscontact.changed_fields(request.data, fields, card, current)
            if not fields:
                return response.Response(card)
            if not writable and overlay is None:
                contact = self._get_overlay_for_update(user, target, create=True)
            serializer = ContactSerializer(
                contact,
                data=fields,
                partial=True,
                context={"request": request, "acting_user": user},
            )
            if not serializer.is_valid():
                raise exceptions.ValidationError(
                    jscontact.card_errors(serializer.errors, request.data)
                )
            serializer.save()
        return response.Response(jscontact.contact_card(serializer.instance))

    @staticmethod
    def _get_contact_for_update(user: models.User, uid: str) -> models.Contact:
        """The row of the card *uid*, locked. A trashed row is not found.

        Call it inside ``serialize_for_user``: the user lock comes before
        the row lock.

        The parent of an overlay is locked before the overlay. A save of the
        parent also writes the search fields of its overlays: it must not
        use the old values of an overlay that this transaction changes.

        The locks are ``no_key``, to prevent a deadlock. A concurrent insert
        of a row that refers to the contact, such as a group membership, can
        hold a lock that this transaction needs. It must not wait for the
        contact.
        """
        try:
            row_id = uuid.UUID(jscontact.parse_uid(uid))
        except ValueError as exc:
            raise exceptions.NotFound("Contact not found.") from exc
        rows = models.Contact.objects.visible_to(user).filter(
            pk=row_id, deleted_at__isnull=True
        )
        found = rows.order_by().values("overlay_of_id").first()
        if found is None:
            raise exceptions.NotFound("Contact not found.")
        parent_id = found["overlay_of_id"]
        if parent_id is not None:
            parent = models.Contact.objects.select_for_update(no_key=True).filter(
                pk=parent_id
            )
            parent.order_by().values_list("pk", flat=True).first()
        contact = (
            rows.select_for_update(of=("self",), no_key=True)
            .select_related("overlay_of")
            .first()
        )
        if contact is None or contact.overlay_of_id != parent_id:
            raise exceptions.NotFound("Contact not found.")
        return contact

    @staticmethod
    def _get_overlay_for_update(
        user: models.User, parent: models.Contact, *, create: bool = False
    ) -> models.Contact | None:
        """The overlay of *user* on *parent*, locked, or None.

        Lock *parent* first: the parent lock comes before the overlay lock.
        With *create*, a missing overlay is created. A trashed overlay is
        not found: the user does not see the card.
        """
        if create:
            parent.overlay_for(user)
        overlay = (
            models.Contact.objects.select_for_update(of=("self",), no_key=True)
            .filter(owner=user, overlay_of=parent)
            .first()
        )
        if overlay is None:
            return None
        if overlay.deleted_at is not None:
            raise exceptions.NotFound("Contact not found.")
        overlay.overlay_of = parent
        return overlay


class GroupMembersPagination(Pagination):
    """Members page, with the group itself next to the results."""

    page_size = 100

    def __init__(self, group):
        super().__init__()
        self.group = group

    def get_paginated_response(self, data):
        return response.Response(
            {
                "count": self.page.paginator.count,
                "next": self.get_next_link(),
                "previous": self.get_previous_link(),
                "group": self.group,
                "results": data,
            }
        )


class GroupMembersView(ExternalAPIView):
    """The members of a group, for apps that invite people one by one."""

    throttle_scope = "external_group_members"

    @extend_schema(
        operation_id="external_group_members",
        parameters=[
            OpenApiParameter("page", int, required=False),
            OpenApiParameter(
                "page_size", int, required=False, description="Up to MAX_PAGE_SIZE."
            ),
        ],
        responses=serializers.GroupMembersResponseSerializer,
        tags=["external"],
    )
    def get(self, request, group_id):
        """Visible members as JSContact cards, alphabetical, with the group.

        A member the user has a local copy of (an overlay) is listed as that
        copy. Members without an address are listed too (a card without
        ``emails``), so the app can tell the user who can't be invited.
        """
        user = request.user
        groups = search_service.with_members_count(
            models.ContactGroup.objects.visible_to(user).filter(pk=group_id), user
        )
        group = groups.first()
        if group is None:
            raise exceptions.NotFound("Group not found.")

        memberships = models.ContactGroupMembership.objects.filter(group=group)
        members = (
            models.Contact.objects.visible_to(user)
            .filter(deleted_at__isnull=True)
            .filter(
                Exists(memberships.filter(contact_id=OuterRef("pk")))
                # The user's overlay of a member: memberships are stored
                # on the row it overlays.
                | (
                    Q(scope=Scope.PERSONAL, owner=user)
                    & Exists(memberships.filter(contact_id=OuterRef("overlay_of_id")))
                )
            )
            .exclude(overlays__owner=user)
            .select_related("overlay_of")
            # A card reads the photo hash and URL, never the inline image.
            .defer("photo", "overlay_of__photo")
            .order_by("sort_key", "pk")
        )
        paginator = GroupMembersPagination(jscontact.group_card(group))
        page = paginator.paginate_queryset(members, request, view=self)
        return paginator.get_paginated_response(
            [jscontact.contact_card(member) for member in page]
        )


@require_safe
def photo(request: HttpRequest, token: str) -> HttpResponse:
    """The inline photo of a contact, from the signed URL of its card.

    The endpoint takes no authentication: an ``<img>`` element can't send
    a bearer token. The signature is the access control. A bad or expired
    token, a trashed contact and a changed photo all get a 404. For an
    overlay, the photo can come from its parent (``merged_value``).
    """
    grant = photos.unsign(token)
    if grant is None:
        raise Http404
    contact = (
        models.Contact.objects.select_related("overlay_of")
        .filter(pk=grant.contact_id, deleted_at__isnull=True)
        .first()
    )
    if contact is None:
        raise Http404
    # Hash the photo itself: if the stored hash is out of sync (a write
    # without save()), an old URL still cannot serve a new photo.
    value = contact.merged_value("photo")
    if photos.photo_hash(value) != grant.photo_hash:
        raise Http404
    content_type, data = photos.decode(value)
    result = HttpResponse(data, content_type=content_type)
    result["Cache-Control"] = f"private, max-age={grant.seconds_left}"
    result["ETag"] = f'"{grant.photo_hash}"'
    result["X-Content-Type-Options"] = "nosniff"
    result["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return get_conditional_response(request, etag=result["ETag"], response=result)
