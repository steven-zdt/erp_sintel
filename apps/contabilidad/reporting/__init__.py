"""Auto-registro del provider de reporting de Contabilidad (FASE 19, mision Reporting Hub)."""


def register() -> None:
    from apps.contabilidad.reporting.provider import ContabilidadReportProvider
    from services.reporting.registry import registry

    registry.register(ContabilidadReportProvider())
