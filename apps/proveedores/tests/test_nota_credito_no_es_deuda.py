"""G4-01 / G6-01 (auditoria UI/UX): una nota credito de COMPRA reduce lo que se debe; no es una
obligacion. No aparece como "pagada" en el resumen de compras, no genera CxP ni admite abonos,
y un pago ligado a una NC no se contabiliza."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.contabilidad.integracion.extractores.pagos_proveedor import ExtractorPagosProveedor
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor
from apps.proveedores.services.business_service import CuentasPagarBusinessService as CxP
from apps.proveedores.services.selectors import CuentasPagarSelector

pytestmark = pytest.mark.django_db

D = Decimal


@pytest.fixture
def proveedor():
    return Proveedor.objects.create(
        razon_social="Proveedor NC", numero_documento="800111222", tipo_documento="NIT"
    )


def _compra(proveedor, numero, total, *, tipo="FE", estado_pago="NO_PAGADA"):
    return Factura.objects.create(
        numero=numero,
        consecutivo=int("".join(c for c in numero if c.isdigit())),
        naturaleza="COMPRA",
        tipo=tipo,
        estado="ACEPTADA",
        estado_pago=estado_pago,
        emisor_nit=proveedor.numero_documento,
        emisor_razon_social=proveedor.razon_social,
        proveedor_uuid=proveedor.uuid,
        receptor_nit="900000001",
        receptor_razon_social="Empresa",
        fecha_emision=timezone.now(),
        payment_due_date=dt.date.today() + dt.timedelta(days=10),
        subtotal=D(total),
        total=D(total),
    )


def test_resumen_de_compras_no_cuenta_la_nota_credito_como_pagada(api_admin, proveedor):
    _compra(proveedor, "FC1", "1000.00", estado_pago="PAGADA")
    _compra(proveedor, "FC2", "500.00")
    _compra(proveedor, "NC3", "300.00", tipo="NC", estado_pago="PAGADA")

    compras = api_admin.get("/api/v1/facturas/summary/").json()["compras"]

    assert compras["por_estado_pago"]["PAGADA"] == {"cantidad": 1, "valor": "1000.00"}
    assert compras["por_estado_pago"]["NO_PAGADA"] == {"cantidad": 1, "valor": "500.00"}
    assert compras["saldo_pendiente"] == "500.00"


def test_la_lista_de_cxp_no_incluye_notas_credito(proveedor):
    _compra(proveedor, "FC10", "1000.00")
    _compra(proveedor, "NC11", "300.00", tipo="NC")

    filas = CuentasPagarSelector.qs_list_unificado()

    assert sorted(
        getattr(f, "numero", None) or getattr(f, "numero_factura", "") for f in filas
    ) == ["FC10"]


def test_una_nota_credito_no_se_materializa_como_cxp(proveedor):
    nc = _compra(proveedor, "NC20", "300.00", tipo="NC")
    fc = _compra(proveedor, "FC21", "800.00")

    assert CxP._materializar_desde_factura(str(nc.uuid)) is None
    assert CxP._materializar_desde_factura(str(fc.uuid)) is not None
    assert not CuentasPagar.objects.filter(factura_uuid=nc.uuid).exists()


def test_una_cxp_ligada_a_una_nota_credito_no_admite_abonos(proveedor):
    nc = _compra(proveedor, "NC30", "300.00", tipo="NC")
    cuenta = CuentasPagar.objects.create(  # el estado heredado de la carga historica
        proveedor=proveedor,
        numero_factura=nc.numero,
        factura_uuid=nc.uuid,
        valor_total=D("300.00"),
        fecha_emision=dt.date.today(),
        fecha_vencimiento=dt.date.today(),
    )

    with pytest.raises(ValidationError, match="nota credito"):
        CxP.registrar_abono(str(cuenta.uuid), "100", "no debe pasar")

    assert not PagoProveedor.objects.filter(cuenta_pagar=cuenta).exists()


def test_el_extractor_no_contabiliza_pagos_a_notas_credito(proveedor):
    for cmd in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
        call_command(cmd, verbosity=0)
    call_command("seed_periodos_contables", year=str(dt.date.today().year), verbosity=0)
    nc = _compra(proveedor, "NC40", "300.00", tipo="NC", estado_pago="PAGADA")
    cuenta_nc = CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=nc.numero,
        factura_uuid=nc.uuid,
        valor_total=D("300.00"),
        fecha_emision=dt.date.today(),
        fecha_vencimiento=dt.date.today(),
    )
    PagoProveedor.objects.create(
        cuenta_pagar=cuenta_nc, monto=D("300.00"), fecha=dt.date.today(), origen="MANUAL"
    )
    fc = _compra(proveedor, "FC41", "500.00")
    cuenta_fc = CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=fc.numero,
        factura_uuid=fc.uuid,
        valor_total=D("500.00"),
        fecha_emision=dt.date.today(),
        fecha_vencimiento=dt.date.today(),
    )
    PagoProveedor.objects.create(
        cuenta_pagar=cuenta_fc, monto=D("200.00"), fecha=dt.date.today(), origen="MANUAL"
    )

    pendientes = ExtractorPagosProveedor().extraer_pendientes()

    assert [t.documento_origen.id for t in pendientes] == [
        PagoProveedor.objects.get(cuenta_pagar=cuenta_fc).id
    ]


def test_el_extractor_no_contabiliza_pagos_de_facturas_anuladas_por_nc_total(proveedor):
    """G6-04: la factura anulada por una NC que cubre todo su valor no se contabiliza; su pago
    tampoco (quedaria un debito al pasivo sin su factura). Una NC parcial no anula nada."""
    from apps.facturas.models import NotaCredito

    for cmd in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
        call_command(cmd, verbosity=0)
    call_command("seed_periodos_contables", year=str(dt.date.today().year), verbosity=0)
    pagos = {}
    for numero, total_nota in (("FC50", "500.00"), ("FC51", "100.00")):
        fc = _compra(proveedor, numero, "500.00")
        NotaCredito.objects.create(
            factura=fc, numero=f"NC-{numero}", subtotal=D(total_nota), total=D(total_nota)
        )
        cuenta = CuentasPagar.objects.create(
            proveedor=proveedor,
            numero_factura=fc.numero,
            factura_uuid=fc.uuid,
            valor_total=D("500.00"),
            fecha_emision=dt.date.today(),
            fecha_vencimiento=dt.date.today(),
        )
        pagos[numero] = PagoProveedor.objects.create(
            cuenta_pagar=cuenta, monto=D("200.00"), fecha=dt.date.today(), origen="MANUAL"
        )

    pendientes = ExtractorPagosProveedor().extraer_pendientes()

    assert [t.documento_origen.id for t in pendientes] == [pagos["FC51"].id]
