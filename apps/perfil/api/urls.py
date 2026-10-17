"""Rutas API de perfil, montadas en /api/v1/perfil/ (config/api_urls.py)."""

from rest_framework.routers import DefaultRouter

from apps.perfil.api.viewsets import DepartamentoViewSet, PerfilViewSet

router = DefaultRouter()
router.register(r"perfiles", PerfilViewSet, basename="perfil")
router.register(r"departamentos", DepartamentoViewSet, basename="departamento")

urlpatterns = router.urls
