"""
Business Service para Dashboard v3.9.4 — Orquestación de Métricas.
Pull Model: Delega a extractores de cada app.
"""

import logging
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from apps.dashboard.services.dtos import (
    DashboardMetricasDTO,
    WidgetClientesDTO,
    WidgetEmpleadosDTO,
    WidgetFacturasDTO,
    WidgetGastosDTO,
    WidgetInventarioDTO,
    WidgetProveedoresDTO,
    WidgetProyectosDTO,
)
from apps.dashboard.services.extractores import (
    ClientesExtractor,
    EmpleadosExtractor,
    FacturasExtractor,
    GastosExtractor,
    InventarioExtractor,
    ProveedoresExtractor,
    ProyectosExtractor,
    SedesExtractor,
)
from apps.dashboard.services.extractores._fallos import recolectar_fallos
from apps.dashboard.services.selectors import DashboardSelector

logger = logging.getLogger(__name__)

# Single-tenant: una sola empresa -> una sola clave (en el CRM incluia
# schema_name + empresa_id para aislar tenants).
CACHE_KEY_METRICAS = "dashboard:metricas"


def _clave_cache() -> str:
    """Una entrada de cache por periodo de trabajo: 2025 no sirve las cifras de 2026."""
    from apps.core.ejercicios import clave_ejercicio

    return f"{CACHE_KEY_METRICAS}:{clave_ejercicio()}"


class DashboardBusinessService:
    """Orquestación de lógica de negocio del dashboard."""

    CACHE_TTL = 900  # 15 minutos

    @staticmethod
    def obtener_metricas_consolidadas() -> DashboardMetricasDTO:
        """
        Obtiene todas las metricas del dashboard (cache de 15 min para no
        recalcular los 7 extractores en cada carga del tab).
        """
        cached = cache.get(_clave_cache())
        if cached:
            return cached

        try:
            metricas, fallos = DashboardBusinessService.calcular_metricas()
            if fallos:
                # Un widget en ceros por un fallo no se cachea: el siguiente intento recalcula
                # en vez de repetir cifras falsas durante 15 minutos.
                logger.warning("Dashboard sin cachear: fallaron los extractores %s", fallos)
            else:
                cache.set(_clave_cache(), metricas, timeout=DashboardBusinessService.CACHE_TTL)
            return metricas

        except Exception:
            # Estructura vacia pero valida (cada extractor ya registra su
            # propio fallo; aqui solo llega un fallo de empresa/orquestacion).
            logger.exception("Error obteniendo metricas del dashboard")
            return DashboardMetricasDTO(
                empresa_nombre="-",
                empresa_nit="-",
                fecha_actualizacion=timezone.now().isoformat(),
                facturas=WidgetFacturasDTO(0, 0, 0, Decimal("0"), Decimal("0")),
                inventario=WidgetInventarioDTO(0, 0, 0, Decimal("0"), Decimal("0")),
                empleados=WidgetEmpleadosDTO(0, 0, 0, Decimal("0")),
                gastos=WidgetGastosDTO(Decimal("0"), 0, 0, Decimal("0")),
                proveedores=WidgetProveedoresDTO(0, Decimal("0"), Decimal("0")),
                proyectos=WidgetProyectosDTO(0, 0, 0, 0),
                clientes=WidgetClientesDTO(0, 0, 0, 0, 0),
            )

    @staticmethod
    def calcular_metricas() -> tuple[DashboardMetricasDTO, list[str]]:
        """Calcula las metricas sin cache. Devuelve (dto, extractores que fallaron): un widget
        que fallo viene en ceros y no debe tomarse por real (cache, snapshot)."""
        empresa = DashboardSelector.get_empresa_summary()
        if not empresa:
            raise ValueError("La empresa no esta configurada")

        with recolectar_fallos() as fallos:
            metricas = DashboardMetricasDTO(
                empresa_nombre=empresa.razon_social or "Sin nombre",
                empresa_nit=empresa.nit or "Sin NIT",
                fecha_actualizacion=timezone.now().isoformat(),
                facturas=FacturasExtractor.extraer_metricas(),
                inventario=InventarioExtractor.extraer_metricas(),
                empleados=EmpleadosExtractor.extraer_metricas(),
                gastos=GastosExtractor.extraer_metricas(),
                proveedores=ProveedoresExtractor.extraer_metricas(),
                proyectos=ProyectosExtractor.extraer_metricas(),
                clientes=ClientesExtractor.extraer_metricas(),
            )
        return metricas, list(fallos)

    @staticmethod
    def invalidar_cache():
        """Invalida el cache de metricas de todos los periodos de trabajo."""
        from apps.core.models import Ejercicio

        cache.delete(f"{CACHE_KEY_METRICAS}:-")
        cache.delete(f"{CACHE_KEY_METRICAS}:todos")
        for anio in Ejercicio.objects.values_list("anio", flat=True):
            cache.delete(f"{CACHE_KEY_METRICAS}:{anio}")

    @staticmethod
    def obtener_kpis_por_sede(fecha_inicio=None, fecha_fin=None):
        """Obtiene indicadores transversales agrupados por sede."""
        return SedesExtractor.extraer_kpis(fecha_inicio=fecha_inicio, fecha_fin=fecha_fin)
