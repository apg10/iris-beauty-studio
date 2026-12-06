"""Tenant workspace and settings endpoints for session-authenticated users."""

from rest_framework import status, views, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.accounts.models import TenantMembership, TenantMemberStatus
from apps.accounts.permissions import has_active_membership, has_any_role
from apps.tenants.models import Location, Tenant, TenantStatus
from apps.tenants.serializers import LocationSerializer, TenantSettingsSerializer

from .middleware import TENANT_SELECTOR_SESSION_KEY


class IsTenantSettingsMember(BasePermission):
    """Require tenant context, active membership, and admin role for writes."""

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return False

        tenant = getattr(request, "tenant", None)
        membership = getattr(request, "membership", None)
        if tenant is None or not has_active_membership(membership):
            return False

        if request.method in SAFE_METHODS:
            return True
        return has_any_role(membership, ("OWNER", "MANAGER"))

    def has_object_permission(self, request, view, obj):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return False
        if isinstance(obj, Tenant):
            return obj.pk == tenant.pk
        return getattr(obj, "tenant_id", None) == tenant.pk


class TenantSelectionView(views.APIView):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            tenant_id = int(request.data.get("tenant_id"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "tenant_id must be a positive integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if tenant_id <= 0:
            return Response(
                {"detail": "tenant_id must be a positive integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        membership = (
            TenantMembership.objects.select_related("tenant")
            .filter(
                tenant_id=tenant_id,
                user=request.user,
                status=TenantMemberStatus.ACTIVE,
                tenant__status=TenantStatus.ACTIVE,
            )
            .first()
        )
        if membership is None:
            return Response(
                {"detail": "Tenant is not available to this user."},
                status=status.HTTP_404_NOT_FOUND,
            )

        request.session[TENANT_SELECTOR_SESSION_KEY] = membership.tenant_id
        request.session.modified = True
        return Response(
            {"tenant_id": membership.tenant_id},
            status=status.HTTP_200_OK,
        )


class LocationViewSet(viewsets.ModelViewSet):
    """CRUD for locations scoped to the authenticated tenant."""

    serializer_class = LocationSerializer
    permission_classes = [IsTenantSettingsMember]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return Location.objects.none()
        return Location.objects.filter(tenant=tenant).order_by("name")

    def destroy(self, request, *args, **kwargs):
        location = self.get_object()
        location.is_active = False
        location.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class TenantSettingsViewSet(viewsets.GenericViewSet):
    """Singleton settings endpoint for the current request tenant."""

    serializer_class = TenantSettingsSerializer
    permission_classes = [IsTenantSettingsMember]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        tenant = getattr(self.request, "tenant", None)
        self.check_object_permissions(self.request, tenant)
        return tenant

    def retrieve(self, request):
        serializer = self.get_serializer(self.get_object())
        return Response(serializer.data)

    def partial_update(self, request):
        serializer = self.get_serializer(
            self.get_object(),
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
