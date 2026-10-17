"""Auto-registro del provider de reporting de Gastos (mision Reporting Hub, loop de expansion)."""


def register() -> None:
    from apps.gastos.reporting.provider import GastosReportProvider
    from services.reporting.registry import registry

    registry.register(GastosReportProvider())
