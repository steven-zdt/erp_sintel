"""PROVEEDORES-01: cobertura de CuentasPagar que faltaba (ya senalada como
NP-PROV-001 en una auditoria previa, `.agent/AUDITORIA_CODIGO_COMPLETA.md`,
y aun no cerrada): reglas de negocio de
`CuentasPagarBusinessService.registrar_abono` (monto > saldo, acumulacion,
transicion de estado SIN_PAGO -> PARCIAL -> PAGADA).
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService

pytestmark = pytest.mark.django_db


def _crear_proveedor(numero_documento="800900900"):
    return Proveedor.objects.create(
        razon_social="Proveedor CxP",
        numero_documento=numero_documento,
        tipo_documento="NIT",
    )


def _crear_cuenta(proveedor, numero_factura, valor_total="1000.00"):
    hoy = timezone.now().date()
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=numero_factura,
        valor_total=Decimal(valor_total),
        fecha_emision=hoy,
        fecha_vencimiento=hoy + timedelta(days=30),
    )


# --------------------------------------------------------------------------- #
# Reglas de negocio de registrar_abono
# --------------------------------------------------------------------------- #


def test_registrar_abono_actualiza_saldo_y_estado_parcial(empresa):
    proveedor = _crear_proveedor()
    cuenta = _crear_cuenta(proveedor, "FA-010", valor_total="1000.00")
    assert cuenta.estado_pago == "SIN_PAGO"

    actualizada = CuentasPagarBusinessService.registrar_abono(
        cuenta_pagar_uuid=str(cuenta.uuid),
        monto="400.00",
        observaciones="primer abono",
    )
    assert actualizada.valor_pagado == Decimal("400.00")
    assert actualizada.saldo == Decimal("600.00")
    assert actualizada.estado_pago == "PARCIAL"
    assert "primer abono" in actualizada.observaciones


def test_registrar_abono_acumula_y_marca_pagada_al_completar(empresa):
    proveedor = _crear_proveedor()
    cuenta = _crear_cuenta(proveedor, "FA-011", valor_total="1000.00")

    CuentasPagarBusinessService.registrar_abono(
        cuenta_pagar_uuid=str(cuenta.uuid),
        monto="400.00",
        observaciones="",
    )
    final = CuentasPagarBusinessService.registrar_abono(
        cuenta_pagar_uuid=str(cuenta.uuid),
        monto="600.00",
        observaciones="",
    )
    assert final.valor_pagado == Decimal("1000.00")
    assert final.saldo == Decimal("0.00")
    assert final.estado_pago == "PAGADA"


def test_registrar_abono_rechaza_monto_mayor_al_saldo(empresa):
    proveedor = _crear_proveedor()
    cuenta = _crear_cuenta(proveedor, "FA-012", valor_total="1000.00")

    with pytest.raises(ValidationError):
        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid),
            monto="1000.01",
            observaciones="",
        )
    cuenta.refresh_from_db()
    assert cuenta.valor_pagado == Decimal("0.00")
    assert cuenta.estado_pago == "SIN_PAGO"


def test_registrar_abono_rechaza_monto_mayor_al_saldo_restante_tras_abono_previo(empresa):
    proveedor = _crear_proveedor()
    cuenta = _crear_cuenta(proveedor, "FA-013", valor_total="1000.00")

    CuentasPagarBusinessService.registrar_abono(
        cuenta_pagar_uuid=str(cuenta.uuid),
        monto="700.00",
        observaciones="",
    )
    # saldo restante = 300.00 -- un abono de 300.01 debe rechazarse
    with pytest.raises(ValidationError):
        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid),
            monto="300.01",
            observaciones="",
        )


def test_registrar_abono_rechaza_monto_cero_o_negativo(empresa):
    proveedor = _crear_proveedor()
    cuenta = _crear_cuenta(proveedor, "FA-014", valor_total="1000.00")

    with pytest.raises(ValidationError):
        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid),
            monto="0.00",
            observaciones="",
        )
    with pytest.raises(ValidationError):
        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(cuenta.uuid),
            monto="-50.00",
            observaciones="",
        )


def test_registrar_abono_cuenta_inexistente_falla(empresa):
    import uuid as uuid_lib

    with pytest.raises(ValidationError):
        CuentasPagarBusinessService.registrar_abono(
            cuenta_pagar_uuid=str(uuid_lib.uuid4()),
            monto="10.00",
            observaciones="",
        )
