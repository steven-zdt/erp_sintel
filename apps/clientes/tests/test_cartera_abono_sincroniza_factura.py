"""PLAN_SSOT_PAGOS_FACTURACION.md, Fase 2: registrar_abono()/revertir_abono_desde_conciliacion_
bancaria() de Cartera (ventas) escriben la Factura de verdad (PagoFacturaService) y dejan
Cartera como espejo. Simetrico a test_cuentas_pagar_abono_sincroniza_factura.py (compras)."""

from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.clientes.models import Cartera, Cliente
from apps.clientes.services.business_service import CarteraBusinessService
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db


def _cliente():
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900777011",
        razon_social="Cliente Fase2",
        regimen_tributario="ORDINARIO",
        activo=True,
    )


def _factura_venta(total="1000.00", numero="FASE2-VENTA-1"):
    return Factura.objects.create(
        numero=numero,
        prefijo="FASE2",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision=timezone.now(),
        emisor_nit="900777012",
        emisor_razon_social="Empresa Emisora",
        receptor_nit="800777012",
        receptor_razon_social="Cliente Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _cartera_vinculada(cliente, factura):
    hoy = timezone.now().date()
    return Cartera.objects.create(
        cliente=cliente,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        valor_total=factura.total,
        fecha_emision=hoy,
        fecha_vencimiento=hoy,
    )


class TestRegistrarAbonoSincronizaFactura:
    def test_abono_parcial_se_refleja_en_la_factura(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)

        cartera_actualizada, monto = CarteraBusinessService.registrar_abono(
            cartera_uuid=cartera.uuid, monto="400.00"
        )
        assert cartera_actualizada.valor_pagado == Decimal("400.00")
        assert monto == Decimal("400.00")

        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("400.00")
        assert factura.saldo == Decimal("600.00")
        assert factura.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_abono_completo_marca_ambas_pagadas(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)

        CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto="1000.00")
        cartera.refresh_from_db()
        factura.refresh_from_db()
        assert cartera.estado_pago == "PAGADA"
        assert factura.estado_pago == Factura.EstadoPago.PAGADA
        assert factura.valor_pagado == Decimal("1000.00")

    def test_rechaza_sobrepago_contra_el_saldo_de_la_factura(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)

        with pytest.raises(ValidationError):
            CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto="1000.01")
        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("0.00")

    def test_cartera_sin_factura_uuid_no_toca_ninguna_factura(self):
        cliente = _cliente()
        hoy = timezone.now().date()
        cartera = Cartera.objects.create(
            cliente=cliente,
            numero_factura="MANUAL-VENTA-1",
            valor_total=Decimal("500.00"),
            fecha_emision=hoy,
            fecha_vencimiento=hoy,
        )
        cartera_actualizada, _ = CarteraBusinessService.registrar_abono(
            cartera_uuid=cartera.uuid, monto="200.00"
        )
        assert cartera_actualizada.valor_pagado == Decimal("200.00")


class TestRevertirAbonoDesdeConciliacionSincronizaFactura:
    def test_revertir_resta_de_ambas(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)
        CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto="700.00")

        resultado = CarteraBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="300.00", motivo="desconciliado"
        )
        assert resultado.valor_pagado == Decimal("400.00")

        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("400.00")
        assert factura.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_revertir_nunca_pasa_de_cero(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)
        CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto="200.00")

        CarteraBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="500.00", motivo="reverso grande"
        )
        factura.refresh_from_db()
        cartera.refresh_from_db()
        assert factura.valor_pagado == Decimal("0.00")
        assert factura.estado_pago == Factura.EstadoPago.NO_PAGADA
        assert cartera.valor_pagado == Decimal("0.00")

    def test_sin_abonos_no_hace_nada(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        _cartera_vinculada(cliente, factura)
        resultado = CarteraBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="100.00"
        )
        assert resultado is None
