"""Tenant-scoped DRF viewsets for the service catalog API."""

from rest_framework import status, viewsets
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.response import Response

from apps.accounts.permissions import has_active_membership, has_any_role
from apps.services.models import Service, ServiceCategory
from apps.services.serializers import ServiceCategorySerializer, ServiceSerializer


class IsTenantCatalogMember(BasePermission):
    """Require tenant context, active membership, and admin role for writes."""

    def has_permission(self, request, view):
        tenant = getattr(request, "tenant", None)
        membership = getattr(request, "membership", None)
        user = getattr(request, "user", None)

        if not user or not user.is_authenticated:
            return False
        if tenant is None or not has_active_membership(membership):
            return False
        if request.method in SAFE_METHODS:
            return True
        return has_any_role(membership, ("OWNER", "MANAGER"))

    def has_object_permission(self, request, view, obj):
        tenant = getattr(request, "tenant", None)
        return tenant is not None and getattr(obj, "tenant_id", None) == tenant.pk


class ServiceCategoryViewSet(viewsets.ModelViewSet):
    """CRUD for categories, scoped to the authenticated tenant."""

    serializer_class = ServiceCategorySerializer
    permission_classes = [IsTenantCatalogMember]

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return ServiceCategory.objects.none()
        return ServiceCategory.objects.filter(tenant=tenant).order_by(
            "sort_order", "name"
        )

    def destroy(self, request, *args, **kwargs):
        category = self.get_object()
        category.is_active = False
        category.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class ServiceViewSet(viewsets.ModelViewSet):
    """CRUD for services, scoped to the authenticated tenant."""

    serializer_class = ServiceSerializer
    permission_classes = [IsTenantCatalogMember]

    def get_queryset(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return Service.objects.none()

        queryset = (
            Service.objects.filter(tenant=tenant)
            .select_related("category")
            .prefetch_related("assigned_staff__staff_member")
            .order_by("sort_order", "name")
        )

        category_id = self.request.query_params.get("category_id")
        if category_id:
            queryset = queryset.filter(category_id=category_id)

        staff_id = self.request.query_params.get("staff_id")
        if staff_id:
            queryset = queryset.filter(
                assigned_staff__staff_member_id=staff_id,
                assigned_staff__is_active=True,
            ).distinct()

        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == "true")

        return queryset

    def destroy(self, request, *args, **kwargs):
        service = self.get_object()
        service.is_active = False
        service.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)
