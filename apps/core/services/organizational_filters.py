"""
Filtros por contexto organizacional Sede -> Area (single-tenant).

Version reducida de crm_sintel/apps/tenant/core/services/organizational_filters.py
sin el filtro `empresa_id` (una sola empresa). Lo usan los selectores de compras y
requisiciones, cuyos documentos tienen `sede` obligatoria.
"""

from django.db.models import QuerySet


def filter_by_scope(queryset: QuerySet, sede_ids=None, area_ids=None) -> QuerySet:
    """
    `sede_ids`/`area_ids` en None = no restringir por ese nivel. Una lista o
    conjunto vacio SI restringe (no se ve nada), igual que en el CRM.
    """
    if sede_ids is not None:
        queryset = queryset.filter(sede_id__in=sede_ids)
    if area_ids is not None:
        queryset = queryset.filter(area_id__in=area_ids)
    return queryset


__all__ = ["filter_by_scope"]
