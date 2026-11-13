"""Regla del usuario (2026-11-13): una factura ANULADA (y su nota o pagos) NUNCA se contabiliza, por ninguna via."""

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.dtos import (
    DocumentoOrigen,
    TipoTransaccion,
    TransaccionEconomica,
)
from apps.contabilidad.integracion.excepciones import DocumentoAnuladoError
from apps.contabilidad.models import AsientoContable
from apps.facturas.models import Factura, NotaCredito


def _factura(numero, estado):
    return Factura.objects.create(
        numero=numero,
        naturaleza="COMPRA",
        estado=estado,
        emisor_nit="900111222",
        receptor_nit="901123299",
        subtotal=Decimal("100"),
        impuestos=Decimal("19"),
        total=Decimal("119"),
        fecha_emision=timezone.now(),
    )


def _dto(origen):
    return TransaccionEconomica(
        tipo=TipoTransaccion.COMPRA_GASTO,
        fecha=dt.date(2026, 5, 3),
        descripcion="x",
        tercero=None,
        lineas=[],
        documento_origen=origen,
    )


@pytest.mark.django_db
def test_factura_anulada_no_se_contabiliza():
    f = _factura("ANU-1", "ANULADA")
    with pytest.raises(DocumentoAnuladoError):
        Contabilizador().contabilizar(_dto(DocumentoOrigen("facturas", "Factura", f.id, f.numero)))
    assert not AsientoContable.objects.filter(documento_origen_id=f.id).exists()


@pytest.mark.django_db
def test_factura_aceptada_no_dispara_el_candado():
    f = _factura("ACE-1", "ACEPTADA")
    # no debe fallar por anulada: (puede fallar luego por otra razon, p. ej. falta de periodo)
    try:
        Contabilizador().contabilizar(_dto(DocumentoOrigen("facturas", "Factura", f.id, f.numero)))
    except DocumentoAnuladoError:  # pragma: no cover
        pytest.fail("una factura ACEPTADA no debe bloquearse como anulada")
    except Exception:
        pass


@pytest.mark.django_db
def test_nota_de_una_factura_anulada_no_se_contabiliza():
    f = _factura("ANU-2", "ANULADA")
    n = NotaCredito.objects.create(
        factura=f,
        numero="NC-ANU-2",
        fecha_emision=timezone.now(),
        subtotal=Decimal("100"),
        impuestos=Decimal("19"),
        total=Decimal("119"),
    )
    with pytest.raises(DocumentoAnuladoError):
        Contabilizador().contabilizar(
            _dto(DocumentoOrigen("facturas", "NotaCredito", n.id, n.numero))
        )
