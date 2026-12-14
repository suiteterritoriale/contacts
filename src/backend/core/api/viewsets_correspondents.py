"""Web API for the correspondents of a user ("Other contacts" in the UI)."""

import uuid

from django.db.models import F, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import exceptions as drf_exceptions
from rest_framework import mixins, response, status, viewsets
from rest_framework.decorators import action

from core import models
from core.api import permissions, serializers
from core.api.viewsets import Pagination, _deny_org_contact_to_non_admins
from core.services import correspondents, user_transactions
from core.services.search import Query


@extend_schema_view(
    list=extend_schema(
        parameters=[OpenApiParameter("q", str, description="Search name and email.")]
    )
)
class CorrespondentViewSet(
    mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    """The user's correspondents: addresses they interacted with in other apps.

    The web app shows them as "Other contacts".

    Listed by rank, as the search ranks them. A delete removes the address
    and its score. A promotion adds it to the user's contacts, with its
    score.
    """

    queryset = models.Correspondent.objects.none()
    serializer_class = serializers.CorrespondentSerializer
    permission_classes = [permissions.IsEntitledToAccess]
    pagination_class = Pagination

    def get_queryset(self):
        rank = (
            models.Interaction.objects.filter(correspondent=OuterRef("pk"))
            .with_rank()
            .values("rank")[:1]
        )
        queryset = models.Correspondent.objects.filter(user=self.request.user).annotate(
            rank=Coalesce(Subquery(rank), Value(0.0))
        )
        if query := Query.parse(self.request.query_params.get("q", "")):
            queryset = queryset.filter(query.anywhere())
        return queryset.order_by(F("rank").desc(), "sort_key", "pk")

    def perform_destroy(self, instance):
        with user_transactions.serialize_for_user(self.request.user):
            instance.delete()

    @extend_schema(
        request=serializers.PromoteCorrespondentSerializer,
        responses={
            200: serializers.ContactSerializer,
            201: serializers.ContactSerializer,
        },
    )
    @action(detail=True, methods=["post"])
    def promote(self, request, pk=None):
        """Add this correspondent to the user's contacts, with its score.

        ``201`` with the new contact, made from ``contact``. Only an
        administrator can make it an organization contact.

        ``200`` with a contact that the user already sees under the address.
        The server does not apply ``contact`` to it. When the correspondent
        exists, its score goes to that contact. A retry finds the contact
        for ``email`` in the current address book. It can be a different
        contact.

        ``404`` when the correspondent is gone and no contact has ``email``.
        """
        try:
            correspondent_id = uuid.UUID(str(pk))
        except ValueError as error:
            raise drf_exceptions.NotFound() from error
        body = serializers.PromoteCorrespondentSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        address = body.validated_data["email"]
        context = {**self.get_serializer_context(), "acting_user": request.user}

        def create():
            serializer = serializers.ContactSerializer(
                data=body.validated_data["contact"], context=context
            )
            serializer.is_valid(raise_exception=True)
            _deny_org_contact_to_non_admins(
                self, request.user, serializer.validated_data
            )
            return serializer.save()

        try:
            contact, created = correspondents.promote(
                request.user, correspondent_id, address, create
            )
        except models.Correspondent.DoesNotExist as error:
            raise drf_exceptions.NotFound() from error
        return response.Response(
            serializers.ContactSerializer(contact, context=context).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
