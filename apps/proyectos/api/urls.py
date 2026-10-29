"""
URLs de la API de Proyectos v3.3 (DRF Router)

# WARNING: Arquitectura v2.40: Alineado con enfoque API-First.
Este archivo se incluye en el enrutador principal (config/api_urls.py)
bajo el prefijo /api/v1/proyectos/
"""

import logging

from rest_framework.routers import DefaultRouter

from .plantillas import PlantillaProyectoViewSet
from .viewsets import (
    CotizacionCostoProyectoViewSet,
    InversionProyectoInicioViewSet,
    ItemPresupuestoViewSet,
    ProyectoViewSet,
    TareaCortaViewSet,
    TareaDiariaViewSet,
)

logger = logging.getLogger(__name__)

# Se inicializa el router por defecto de DRF para ViewSets
router = DefaultRouter()

# # WARNING: IMPORTANTE: No incluir el prefijo 'proyectos/' aqui.
# El enrutador principal ya delega ese path. Se registra en la raiz del namespace.
# Antes que la raiz: "" captura cualquier segmento como detalle de proyecto.
router.register(r"plantillas", PlantillaProyectoViewSet, basename="proy-plantillas")
router.register(r"", ProyectoViewSet, basename="proyecto")
router.register(r"items-presupuesto", ItemPresupuestoViewSet, basename="items-presupuesto")
router.register(r"tareas-diarias", TareaDiariaViewSet, basename="tareas-diarias")
router.register(r"tareas-cortas", TareaCortaViewSet, basename="tareas-cortas")
router.register(
    r"cotizaciones-costos", CotizacionCostoProyectoViewSet, basename="cotizaciones-costos"
)
router.register(
    r"inversiones-inicio", InversionProyectoInicioViewSet, basename="inversiones-inicio"
)

urlpatterns = router.urls

# # WARNING: DEBUG: Validacion de inicializacion en el arranque del servidor
if urlpatterns:
    logger.debug(
        f"[OK] ProyectoViewSet (v3.3) registrado correctamente. URLs generadas: {len(urlpatterns)}"
    )
    for url_pattern in urlpatterns:
        logger.debug(f"   - {url_pattern.pattern} -> {getattr(url_pattern, 'name', 'N/A')}")
else:
    logger.error(
        "[ERROR] ERROR CRiTICO: El router de Proyectos no genero ninguna URL. Verifique el ViewSet."
    )
