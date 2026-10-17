"""Auto-registro del provider de reporting de Inventario (mision Reporting Hub, loop de expansion)."""


def register() -> None:
    from apps.inventario.reporting.provider import InventarioReportProvider
    from services.reporting.registry import registry

    registry.register(InventarioReportProvider())
