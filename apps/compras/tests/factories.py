"""
Datos obligatorios de una RequisicionCompra nueva para los tests.

Los tests heredados del CRM eran anteriores a PLAN_NUEVA_REQUISICION_
NUMERACION_CLIENTE_COTIZACIONES (Fase B: plantilla de numeracion obligatoria;
Fase C: cliente obligatorio) y a PLAN_NUEVA_REQUISICION_FORMULARIO #1 (la
cotizacion de origen deja de ser obligatoria y pasa a `cotizaciones`, lista
0..N). `datos_numeracion_requisicion()` aporta plantilla + cliente; los
payloads usan `"cotizaciones": [...]` en vez del antiguo `"cotizacion"`.
"""

from apps.clientes.models import Cliente
from apps.compras.models import PlantillaOrdenCompra

PREFIJO_REQUISICION = "REQ"


def plantilla_requisicion():
    plantilla, _ = PlantillaOrdenCompra.objects.get_or_create(
        nombre="Plantilla Solicitudes de Compra Test",
        tipo_documento=PlantillaOrdenCompra.TipoDocumento.REQUISICION,
        defaults={
            "prefijo": PREFIJO_REQUISICION,
            "rango_desde": 1,
            "rango_hasta": 999999,
            "consecutivo_actual": 1,
            "vigente": True,
        },
    )
    return plantilla


def cliente_requisicion():
    cliente, _ = Cliente.objects.get_or_create(
        numero_documento="900111222",
        defaults={
            "tipo_persona": "JURIDICA",
            "tipo_documento": "NIT",
            "razon_social": "Cliente Solicitudes de Compra Test",
            "regimen_tributario": "ORDINARIO",
            "activo": True,
        },
    )
    return cliente


def datos_numeracion_requisicion(as_uuid: bool = False) -> dict:
    """{"plantilla", "cliente"} -- instancias (servicio) o UUIDs (API)."""
    plantilla, cliente = plantilla_requisicion(), cliente_requisicion()
    if as_uuid:
        return {"plantilla": str(plantilla.uuid), "cliente": str(cliente.uuid)}
    return {"plantilla": plantilla, "cliente": cliente}


def numero_requisicion(n: int) -> str:
    """Numero que asigna plantilla_requisicion() a la n-esima requisicion."""
    return f"{PREFIJO_REQUISICION}-{n}"
