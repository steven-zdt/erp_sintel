"""PLAN_SSOT_PAGOS_FACTURACION.md, Fase 2: PagoFacturaService -- la escritura real de
Factura.valor_pagado/estado_pago (CuentasPagar/Cartera delegan aqui y quedan como espejo,
ver test_cuentas_pagar_abono_sincroniza_factura.py y test_cartera_abono_sincroniza_factura.py)."""

from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.facturas.models import Factura
from apps.facturas.services.pagos_service import PagoFacturaService

pytestmark = pytest.mark.django_db


def _factura(total="1000.00", valor_pagado="0.00", numero="PAGOS-1"):
    return Factura.objects.create(
        numero=numero,
        prefijo="PAGOS",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision=timezone.now(),
        emisor_nit="900777008",
        emisor_razon_social="Emisor",
        receptor_nit="800777008",
        receptor_razon_social="Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
        valor_pagado=Decimal(valor_pagado),
    )


class TestRegistrarAbono:
    def test_abono_parcial_actualiza_valor_pagado_y_estado(self):
        f = _factura("1000.00")
        actualizada = PagoFacturaService.registrar_abono(f, "400.00")
        assert actualizada.valor_pagado == Decimal("400.00")
        assert actualizada.saldo == Decimal("600.00")
        assert actualizada.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_abono_completa_el_saldo_marca_pagada(self):
        f = _factura("1000.00", "400.00")
        actualizada = PagoFacturaService.registrar_abono(f, "600.00")
        assert actualizada.valor_pagado == Decimal("1000.00")
        assert actualizada.saldo == Decimal("0.00")
        assert actualizada.estado_pago == Factura.EstadoPago.PAGADA

    def test_rechaza_monto_cero_o_negativo(self):
        f = _factura("1000.00")
        with pytest.raises(ValidationError):
            PagoFacturaService.registrar_abono(f, "0.00")
        with pytest.raises(ValidationError):
            PagoFacturaService.registrar_abono(f, "-10.00")

    def test_rechaza_sobrepago(self):
        f = _factura("1000.00", "400.00")
        with pytest.raises(ValidationError):
            PagoFacturaService.registrar_abono(f, "600.01")
        f.refresh_from_db()
        assert f.valor_pagado == Decimal("400.00")  # el rechazo no deja nada a medias

    def test_bloquear_false_no_vuelve_a_consultar(self):
        """Con bloquear=False usa la instancia tal cual se le paso (el caller ya la bloqueo)."""
        f = _factura("1000.00")
        actualizada = PagoFacturaService.registrar_abono(f, "100.00", bloquear=False)
        assert actualizada is f
        assert f.valor_pagado == Decimal("100.00")


class TestRevertirAbono:
    def test_revierte_sin_pasar_de_cero(self):
        f = _factura("1000.00", "400.00")
        f.estado_pago = Factura.EstadoPago.PAGO_PARCIAL
        f.save(update_fields=["estado_pago"])
        actualizada = PagoFacturaService.revertir_abono(f, "600.00")  # mas de lo pagado
        assert actualizada.valor_pagado == Decimal("0.00")
        assert actualizada.estado_pago == Factura.EstadoPago.NO_PAGADA

    def test_revierte_parcial(self):
        f = _factura("1000.00", "1000.00")
        f.estado_pago = Factura.EstadoPago.PAGADA
        f.save(update_fields=["estado_pago"])
        actualizada = PagoFacturaService.revertir_abono(f, "300.00")
        assert actualizada.valor_pagado == Decimal("700.00")
        assert actualizada.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_nunca_lanza_con_monto_invalido(self):
        f = _factura("1000.00", "400.00")
        assert PagoFacturaService.revertir_abono(f, "0.00").valor_pagado == Decimal("400.00")
        assert PagoFacturaService.revertir_abono(f, None).valor_pagado == Decimal("400.00")
        assert PagoFacturaService.revertir_abono(f, "no-es-numero").valor_pagado == Decimal(
            "400.00"
        )

    def test_nada_que_revertir_si_no_hay_pagos(self):
        f = _factura("1000.00", "0.00")
        actualizada = PagoFacturaService.revertir_abono(f, "100.00")
        assert actualizada.valor_pagado == Decimal("0.00")


class TestPagarCompletamente:
    def test_liquida_el_saldo_restante(self):
        f = _factura("1000.00", "250.00")
        actualizada = PagoFacturaService.pagar_completamente(f)
        assert actualizada.valor_pagado == Decimal("1000.00")
        assert actualizada.estado_pago == Factura.EstadoPago.PAGADA

    def test_sin_saldo_no_hace_nada(self):
        f = _factura("1000.00", "1000.00")
        f.estado_pago = Factura.EstadoPago.PAGADA
        f.save(update_fields=["estado_pago"])
        actualizada = PagoFacturaService.pagar_completamente(f)
        assert actualizada.valor_pagado == Decimal("1000.00")
