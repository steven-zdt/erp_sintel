"""URLs de API REST del Dashboard (/api/v1/dashboard/)."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import viewsets

router = DefaultRouter()
router.register(r"", viewsets.DashboardViewSet, basename="dashboard")

urlpatterns = [
    path("", include(router.urls)),
]
