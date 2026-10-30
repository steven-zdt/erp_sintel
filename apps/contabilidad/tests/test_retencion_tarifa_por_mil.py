"""
El reteICA se pacta en por mil (9,66 x mil = 0,966 %): el cliente/proveedor lo guarda con 3
decimales y Contabilidad (`ConfiguracionRetenciones` y `Retencion`) tambien. Antes se redondeaba a
0,97 % y una venta de $1.700.000 retenia $16.490 en vez de $16.422 (caso Seguridad Atlas, FST366).
"""

from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.contabilidad.models import ConfiguracionRetenciones
from apps.contabilidad.services.retenciones_service import RetencionesService


@pytest.mark.django_db
def test_reteica_por_mil_conserva_tres_decimales():
    cliente = Cliente.objects.create(
        razon_social="Cliente por mil",
        tipo_documento="NIT",
        numero_documento="900111222",
        activo=True,
        es_retenedor=True,
        aplica_retefuente=True,
        retefuente_porcentaje=Decimal("4.00"),
        aplica_reteica=True,
        reteica_porcentaje=Decimal("0.966"),
        aplica_reteiva=True,
        reteiva_porcentaje=Decimal("15.00"),
    )
    RetencionesService.sincronizar_configuracion_tercero(
        tercero=cliente, tipo_tercero="CLIENTE", naturaleza="VENTA"
    )

    config = ConfiguracionRetenciones.objects.get(
        nit_tercero="900111222", tipo_retencion="RETEICA", activa=True
    )
    config.refresh_from_db()
    assert config.porcentaje_por_defecto == Decimal("0.966")

    tarifas = RetencionesService.obtener_retenciones_desde_tercero(
        nit="900111222", tipo_tercero="CLIENTE", naturaleza="VENTA"
    )
    base, iva = Decimal("1700000"), Decimal("323000")
    montos = {}
    for tipo, base_tipo in (("RETEFUENTE", base), ("RETEICA", base), ("RETEIVA", iva)):
        retencion = RetencionesService.crear_retencion(
            tipo=tipo,
            porcentaje=tarifas[f"{tipo.lower()}_porcentaje"],
            base=base_tipo,
            documento_origen_app="pruebas",
            documento_origen_modelo="Doc",
            documento_origen_id=1,
        )
        retencion.save()
        retencion.refresh_from_db()
        montos[tipo] = retencion.monto

    assert montos == {
        "RETEFUENTE": Decimal("68000.00"),
        "RETEICA": Decimal("16422.00"),
        "RETEIVA": Decimal("48450.00"),
    }
    assert sum(montos.values()) == Decimal("132872.00")
