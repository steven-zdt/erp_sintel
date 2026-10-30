"""PLAN_SSOT_PAGOS_FACTURACION.md, Fase 2: registrar_abono()/revertir_abono_desde_conciliacion_
bancaria() con una CuentasPagar vinculada a Factura (factura_uuid) escriben la Factura de verdad
(PagoFacturaService) y dejan CuentasPagar como espejo. Sin factura_uuid, comportamiento igual
que siempre (ver test_cuentas_pagar_abono.py, que sigue intacto)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService

pytestmark = pytest.mark.django_db


def _proveedor():
    return Proveedor.objects.create(
        razon_social="Proveedor Fase2", numero_documento="900777009", tipo_documento="NIT"
    )


def _factura_compra(total="1000.00", numero="FASE2-COMPRA-1"):
    return Factura.objects.create(
        numero=numero,
        prefijo="FASE2",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        fecha_emision=timezone.now(),
        emisor_nit="900777010",
        emisor_razon_social="Proveedor Emisor",
        receptor_nit="800777010",
        receptor_razon_social="Empresa Receptora",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _cuenta_vinculada(proveedor, factura):
    hoy = timezone.now().date()
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        valor_total=factura.total,
        fecha_emision=hoy,
        fecha_vencimiento=hoy + timedelta(days=30),
    )


class TestRegistrarAbonoSincronizaFactura:
    def test_abono_parcial_se_refleja_en_la_factura(self):
        proveedor = _proveedor()
        factura = _factura_compra("1000.00")
        cuenta = _cuenta_vinculada(proveedor, factura)

        actualizada = CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid), monto="400.00", observaciones="abono fase 2"
        )
        assert actualizada.valor_pagado == Decimal("400.00")
        assert actualizada.estado_pago == "PARCIAL"

        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("400.00")
        assert factura.saldo == Decimal("600.00")
        assert factura.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_abono_completo_marca_ambas_pagadas(self):
        proveedor = _proveedor()
        factura = _factura_compra("1000.00")
        cuenta = _cuenta_vinculada(proveedor, factura)

        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid), monto="1000.00", observaciones=""
        )
        cuenta.refresh_from_db()
        factura.refresh_from_db()
        assert cuenta.estado_pago == "PAGADA"
        assert factura.estado_pago == Factura.EstadoPago.PAGADA
        assert factura.valor_pagado == Decimal("1000.00")

    def test_rechaza_sobrepago_contra_el_saldo_de_la_factura(self):
        proveedor = _proveedor()
        factura = _factura_compra("1000.00")
        cuenta = _cuenta_vinculada(proveedor, factura)

        with pytest.raises(ValidationError):
            CuentasPagarBusinessService.registrar_abono(
                cuenta_pagar_uuid=str(cuenta.uuid), monto="1000.01", observaciones=""
            )
        factura.refresh_from_db()
        cuenta.refresh_from_db()
        assert factura.valor_pagado == Decimal("0.00")
        assert cuenta.valor_pagado == Decimal("0.00")

    def test_cxp_sin_factura_uuid_no_toca_ninguna_factura(self):
        """Fila manual (sin documento fiscal) -- sigue siendo autoritativa por si misma."""
        proveedor = _proveedor()
        hoy = timezone.now().date()
        cuenta = CuentasPagar.objects.create(
            proveedor=proveedor,
            numero_factura="MANUAL-1",
            valor_total=Decimal("500.00"),
            fecha_emision=hoy,
            fecha_vencimiento=hoy + timedelta(days=30),
        )
        actualizada = CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid), monto="200.00", observaciones=""
        )
        assert actualizada.valor_pagado == Decimal("200.00")
        assert actualizada.estado_pago == "PARCIAL"


class TestRevertirAbonoDesdeConciliacionSincronizaFactura:
    def test_revertir_resta_de_ambas(self):
        proveedor = _proveedor()
        factura = _factura_compra("1000.00")
        cuenta = _cuenta_vinculada(proveedor, factura)
        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid), monto="700.00", observaciones=""
        )

        resultado = CuentasPagarBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="300.00", motivo="desconciliado"
        )
        assert resultado.valor_pagado == Decimal("400.00")

        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("400.00")
        assert factura.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_revertir_nunca_pasa_de_cero(self):
        proveedor = _proveedor()
        factura = _factura_compra("1000.00")
        cuenta = _cuenta_vinculada(proveedor, factura)
        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid), monto="200.00", observaciones=""
        )

        CuentasPagarBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="500.00", motivo="reverso grande"
        )
        factura.refresh_from_db()
        cuenta.refresh_from_db()
        assert factura.valor_pagado == Decimal("0.00")
        assert factura.estado_pago == Factura.EstadoPago.NO_PAGADA
        assert cuenta.valor_pagado == Decimal("0.00")

    def test_sin_abonos_no_hace_nada(self):
        proveedor = _proveedor()
        factura = _factura_compra("1000.00")
        _cuenta_vinculada(proveedor, factura)
        resultado = CuentasPagarBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="100.00"
        )
        assert resultado is None
