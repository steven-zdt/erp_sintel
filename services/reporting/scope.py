"""
Scope Engine del Reporting Hub (single-tenant).

En crm_sintel este modulo envolvia OrganizationalScope (empresa + sedes/areas
asignadas al perfil). ERP SINTEL elimina la capa organizacional (decision D2):
hay una sola empresa y todo usuario autenticado ve todos los datos, asi que el
alcance es trivial. Se conserva el mismo contrato (`scope.filter(Model)`,
`permits_sede/permits_area`, ScopeViolationError) para que los Providers y el
Query Engine no cambien; si el negocio vuelve a exigir filtrar por sede
(Fase 6 del plan), basta con enriquecer ReportScope.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class ScopeViolationError(Exception):
    """El filtro solicitado excede el alcance del usuario. Se mapea a HTTP 403
    en la capa API. Con ReportScope trivial no se lanza, pero se conserva el
    contrato."""

    def __init__(self, message: str, field: str, requested_value: Any) -> None:
        super().__init__(message)
        self.field = field
        self.requested_value = requested_value


@dataclass(frozen=True)
class ReportScope:
    """Alcance single-tenant: sin restriccion por sede/area."""

    sede_ids: frozenset[int] | None = None
    area_ids: frozenset[int] | None = None

    def permits_sede(self, sede_id: int | None) -> bool:
        return self.sede_ids is None or sede_id in self.sede_ids

    def permits_area(self, area_id: int | None) -> bool:
        return self.area_ids is None or area_id in self.area_ids

    def filter(self, model) -> Any:
        return model.objects.all()


def resolve_effective_scope(django_request) -> ReportScope:
    """Alcance del usuario autenticado (la autenticacion la exige la vista)."""
    return ReportScope()


def enforce_requested_filters(scope, filters: dict[str, Any]) -> None:
    """Valida que los filtros `sede`/`area` solicitados esten dentro de `scope`."""
    sede_value = filters.get("sede")
    if sede_value is not None and not scope.permits_sede(int(sede_value)):
        raise ScopeViolationError(
            f"No tiene acceso a la sede {sede_value}.",
            field="sede",
            requested_value=sede_value,
        )

    area_value = filters.get("area")
    if area_value is not None and not scope.permits_area(int(area_value)):
        raise ScopeViolationError(
            f"No tiene acceso al area {area_value}.",
            field="area",
            requested_value=area_value,
        )
