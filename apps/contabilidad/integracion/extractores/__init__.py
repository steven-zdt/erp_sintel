# apps/contabilidad/integracion/extractores/__init__.py
"""
Extractores del Modelo Pull (cada uno lee los documentos de UNA app origen).

Los extractores se cargan de forma perezosa (import al pedirlos) para no
acoplar la carga de contabilidad a la de cada app origen. Nunca importar
ExtractorX directamente desde aqui: usar `extractores_disponibles()` o
`get_extractor()`.
"""

from importlib import import_module

from .base import AbstractExtractor

# nombre -> (app origen, modulo, clase). El orden es el orden de
# ejecucion de la integracion completa.
_REGISTRO = {
    "gastos": ("apps.gastos", "gastos", "ExtractorGastos"),
    "facturas": ("apps.facturas", "facturas", "ExtractorFacturas"),
    "nomina": ("apps.empleados", "nomina", "ExtractorNomina"),
    "inventario": ("apps.inventario", "inventario", "ExtractorInventario"),
    "pagos_proveedor": ("apps.proveedores", "pagos_proveedor", "ExtractorPagosProveedor"),
    "cobros_cliente": ("apps.clientes", "cobros_cliente", "ExtractorCobrosCliente"),
    # despues de facturas: ajusta ventas ya causadas con retenciones registradas mas tarde
    "retenciones_cliente": (
        "apps.contabilidad",
        "retenciones_cliente",
        "ExtractorRetencionesCliente",
    ),
    # prestamos de socios: la entrada del extracto contra la deuda con el socio (235510)
    "pagos_nomina": ("apps.empleados", "pagos_nomina", "ExtractorPagosNomina"),
    "liquidaciones": ("apps.empleados", "pagos_nomina", "ExtractorLiquidaciones"),
    "prestamos_recibidos": (
        "apps.bancos",
        "prestamos_recibidos",
        "ExtractorPrestamosRecibidos",
    ),
}


def _cargar(modulo: str, clase: str):
    return getattr(import_module(f"{__name__}.{modulo}"), clase)


def extractores_disponibles(*nombres: str) -> dict[str, type[AbstractExtractor]]:
    """{nombre: clase} de los extractores pedidos.

    Sin argumentos devuelve todos (en orden de `_REGISTRO`); con nombres,
    solo esos (en el orden pedido).
    """
    seleccion = nombres or tuple(_REGISTRO)
    resultado = {}
    for nombre in seleccion:
        if nombre in _REGISTRO:
            _app_origen, modulo, clase = _REGISTRO[nombre]
            resultado[nombre] = _cargar(modulo, clase)
    return resultado


def get_extractor(nombre: str) -> type[AbstractExtractor] | None:
    """Clase del extractor `nombre`, o None si no existe."""
    return extractores_disponibles(nombre).get(nombre)


__all__ = ["AbstractExtractor", "extractores_disponibles", "get_extractor"]
