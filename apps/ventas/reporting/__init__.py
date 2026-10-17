"""Auto-registro del provider de reporting de Ventas (FASE 7/8, mision Reporting Hub)."""


def register() -> None:
    from apps.ventas.reporting.provider import VentasReportProvider
    from services.reporting.registry import registry

    registry.register(VentasReportProvider())
