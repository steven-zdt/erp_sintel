"""
Liquidacion preliminar del periodo (`liquidacion-periodo`): IVA, retenciones y anticipo del Simple a partir de las
facturas de venta y de compra. Solo facturas ACEPTADA, las notas credito restan y la tarifa del Simple la pone el usuario.
"""

from datetime import date
from decimal import Decimal

import pytest

from apps.contabilidad.services.retenciones_service import RetencionesService
from apps.empresa.models import Sede
from apps.empresa.services.liquidacion_dian import liquidacion_periodo
from apps.facturas.models import Factura, ItemFactura

URL = "/api/v1/empresas/liquidacion-periodo/"
BIMESTRE = {"fecha_inicio": "2026-07-01", "fecha_fin": "2026-08-31"}


@pytest.fixture
def sede(db):
    return Sede.objects.create(nombre="Sede liquidacion")


def _factura(
    sede,
    n,
    naturaleza,
    subtotal,
    iva,
    *,
    tipo="FE",
    estado="ACEPTADA",
    fecha="2026-07-15T10:00:00Z",
):
    return Factura.objects.create(
        sede=sede,
        numero=f"LQ-{n}",
        prefijo="LQ",
        consecutivo=n,
        tipo=tipo,
        estado=estado,
        naturaleza=naturaleza,
        fecha_emision=fecha,
        emisor_nit="900111222",
        emisor_razon_social="EMISOR",
        receptor_nit="901123299",
        receptor_razon_social="RECEPTOR",
        subtotal=Decimal(subtotal),
        impuestos=Decimal(iva),
        total=Decimal(subtotal) + Decimal(iva),
        cufe=f"CUFE-LQ-{n}-" + "X" * 20,
    )


def _item(factura, porcentaje, subtotal, iva):
    return ItemFactura.objects.create(
        factura=factura,
        descripcion="item",
        cantidad=Decimal("1"),
        valor_unitario=Decimal(subtotal),
        porcentaje_iva=Decimal(porcentaje),
        valor_iva=Decimal(iva),
        subtotal=Decimal(subtotal),
        total=Decimal(subtotal) + Decimal(iva),
    )


@pytest.mark.django_db
class TestLiquidacionPeriodo:
    def test_iva_con_ventas_compras_y_notas_credito(self, sede):
        venta = _factura(sede, 1, "VENTA", "1000000", "190000")
        _item(venta, "19", "1000000", "190000")
        _factura(sede, 2, "VENTA", "100000", "19000", tipo="NC")
        compra = _factura(sede, 3, "COMPRA", "400000", "76000")
        _item(compra, "19", "400000", "76000")

        r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))

        assert r["ventas"]["base_neta"] == Decimal("900000.00")
        assert r["ventas"]["iva_neto"] == Decimal("171000.00")
        assert r["ventas"]["notas_credito"] == 1
        assert r["compras"]["iva_neto"] == Decimal("76000.00")
        assert r["iva"]["saldo_preliminar"] == Decimal("95000.00")
        assert r["iva"]["resultado"] == "A_PAGAR"
        assert r["ventas"]["por_tarifa"][0]["porcentaje"] == Decimal("19.00")

    def test_ignora_borradores_otras_fechas_y_cuenta_las_excluidas(self, sede):
        _factura(sede, 1, "VENTA", "1000", "190", estado="BORRADOR")
        _factura(sede, 2, "VENTA", "2000", "380", fecha="2026-09-01T10:00:00Z")
        _factura(sede, 3, "VENTA", "3000", "570")

        r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))

        assert r["ventas"]["base_neta"] == Decimal("3000.00")
        assert r["ventas"]["excluidas"] == 1
        assert any("no estar aceptadas" in a for a in r["avisos"])

    def test_saldo_a_favor_y_reteiva_sufrida(self, sede):
        venta = _factura(sede, 1, "VENTA", "100000", "19000")
        _factura(sede, 2, "COMPRA", "1000000", "190000")
        RetencionesService.crear_retencion(
            tipo="RETEIVA",
            porcentaje=Decimal("15"),
            base=Decimal("19000"),
            monto=Decimal("2850"),
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=venta.id,
            naturaleza="VENTA",
        )

        r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))

        assert r["retenciones"]["sufridas"]["RETEIVA"] == Decimal("2850.00")
        assert r["iva"]["saldo_preliminar"] == Decimal("-173850.00")
        assert r["iva"]["resultado"] == "A_FAVOR"

    def test_retenciones_practicadas_salen_de_las_facturas_de_compra(self, sede):
        compra = _factura(sede, 1, "COMPRA", "500000", "95000")
        RetencionesService.crear_retencion(
            tipo="RETEFUENTE",
            porcentaje=Decimal("4"),
            base=Decimal("500000"),
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=compra.id,
            naturaleza="COMPRA",
        )

        r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))

        assert r["retenciones"]["practicadas"]["RETEFUENTE"] == Decimal("20000.00")
        assert r["retenciones"]["sufridas"]["RETEFUENTE"] == Decimal("0.00")

    def test_anticipo_simple_solo_con_tarifa(self, sede):
        _factura(sede, 1, "VENTA", "10000000", "1900000")

        sin = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))
        con = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31), Decimal("5.90"))

        assert sin["simple"]["anticipo"] is None
        assert any("Sin tarifa del Simple" in a for a in sin["avisos"])
        assert con["simple"]["ingresos_brutos"] == Decimal("10000000.00")
        assert con["simple"]["anticipo"] == Decimal("590000.00")

    def test_avisa_si_el_iva_de_cabecera_difiere_de_los_items(self, sede):
        f = _factura(sede, 1, "COMPRA", "100000", "19000")
        _item(f, "19", "100000", "15000")  # save() respeta el IVA que trae el documento
        bien = _factura(sede, 2, "COMPRA", "100000", "19000")
        _item(bien, "19", "100000", "19000")
        _factura(sede, 3, "COMPRA", "10000", "1900", tipo="NC")  # nota sin items

        r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))

        assert r["compras"]["diferencia_items"] == Decimal("2100.00")
        assert r["compras"]["no_cuadran"] == ["LQ-1", "LQ-3 (sin items)"]
        assert any("difiere" in a and "LQ-1, LQ-3 (sin items)." in a for a in r["avisos"])


@pytest.mark.django_db
class TestEndpointLiquidacion:
    def test_roles_y_validaciones(self, api_admin, api_operador, api_visor, client, sede):
        _factura(sede, 1, "VENTA", "1000", "190")

        ok = api_admin.get(URL, {**BIMESTRE, "tarifa_simple": "5.9"})
        assert ok.status_code == 200, ok.content
        assert ok.json()["ventas"]["base_neta"] == "1000.00"
        assert ok.json()["simple"]["anticipo"] == "59.00"
        assert api_operador.get(URL, BIMESTRE).status_code == 200
        assert api_visor.get(URL, BIMESTRE).status_code == 403
        assert client.get(URL, BIMESTRE).status_code in (401, 403)
        assert api_admin.get(URL).status_code == 400
        assert (
            api_admin.get(
                URL, {"fecha_inicio": "2026-09-01", "fecha_fin": "2026-08-01"}
            ).status_code
            == 400
        )
        assert api_admin.get(URL, {**BIMESTRE, "tarifa_simple": "150"}).status_code == 400


# ── IVA AIU en cascada hasta DIAN (2026-11-20) ──────────────────────────────────────────────────
@pytest.mark.django_db
def test_contrato_aiu_se_separa_del_desglose_por_tarifa(sede):
    # FST355: contrato 3.819.484, IVA 19 % solo sobre la utilidad (190.974,20)
    aiu = _factura(sede, 50, "VENTA", "3819484.00", "36285.10")
    Factura.objects.filter(pk=aiu.pk).update(
        modalidad_iva="AIU", aiu_base_gravable=Decimal("190974.20")
    )
    _item(aiu, Decimal("19"), Decimal("3819484.00"), Decimal("36285.10"))
    normal = _factura(sede, 51, "VENTA", "1000000.00", "190000.00")
    _item(normal, Decimal("19"), Decimal("1000000.00"), Decimal("190000.00"))
    revisar = _factura(sede, 52, "VENTA", "100000.00", "19000.00")
    Factura.objects.filter(pk=revisar.pk).update(modalidad_iva="REVISAR")
    _item(revisar, Decimal("19"), Decimal("100000.00"), Decimal("19000.00"))

    r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))
    v = r["ventas"]
    # ingresos brutos e IVA: los de la cabecera, sin cambio
    assert v["base_neta"] == Decimal("4919484.00")
    assert v["iva_neto"] == Decimal("245285.10")
    # el desglose por items ya no toma el contrato AIU como gravado al 19 %
    assert v["por_tarifa"] == [
        {"porcentaje": Decimal("19.00"), "base": Decimal("1100000.00"), "iva": Decimal("209000.00")}
    ]
    assert v["aiu"]["documentos"] == 1
    assert v["aiu"]["base_gravable"] == Decimal("190974.20")
    assert v["aiu"]["base_no_gravada"] == Decimal("3628509.80")
    assert v["aiu"]["iva"] == Decimal("36285.10")
    assert v["diferencia_items"] == Decimal("0.00")
    assert v["modalidad_por_revisar"] == ["LQ-52"]
    avisos = " ".join(r["avisos"])
    assert "contratos AIU" in avisos and "LQ-52" in avisos


@pytest.mark.django_db
def test_contrato_aiu_con_iva_sobre_todo_el_valor_avisa(sede):
    # FST369: nota AIU confirmada, pero el XML declara la base gravable = todo el subtotal
    f = _factura(sede, 60, "VENTA", "13687320.00", "2600590.80")
    Factura.objects.filter(pk=f.pk).update(
        modalidad_iva="AIU", aiu_base_gravable=Decimal("13687320.00")
    )
    r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))
    assert r["ventas"]["aiu"]["base_no_gravada"] == Decimal("0.00")
    assert r["ventas"]["aiu"]["con_iva_pleno"] == [f.numero]
    assert any("cobraron el IVA sobre TODO el valor" in a and f.numero in a for a in r["avisos"])


# ── Factura anulada por su nota credito (2026-11-20): la nota no se resta dos veces ────────────
@pytest.mark.django_db
def test_factura_anulada_por_nota_credito_cuenta_y_su_nota_resta_una_sola_vez(sede):
    from apps.facturas.models import NotaCredito

    # FST360 / NC137: la venta se anulo con una nota credito por el total
    f = _factura(sede, 70, "VENTA", "424401.00", "80636.19", estado="ANULADA")
    nc = _factura(sede, 71, "VENTA", "424401.00", "80636.19", tipo="NC")
    NotaCredito.objects.create(
        factura=f,
        numero=nc.numero,
        cude=nc.cufe,
        subtotal=Decimal("424401.00"),
        impuestos=Decimal("80636.19"),
        total=Decimal("505037.19"),
    )
    _factura(sede, 72, "VENTA", "1000000.00", "190000.00")
    # una anulada SIN nota credito sigue sin contar
    _factura(sede, 73, "VENTA", "500000.00", "95000.00", estado="ANULADA")

    v = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))["ventas"]
    assert v["base_neta"] == Decimal("1000000.00")
    assert v["iva_neto"] == Decimal("190000.00")
    assert v["anuladas_por_nota_credito"] == ["LQ-70"]
    assert v["excluidas"] == 1


@pytest.mark.django_db
def test_otros_impuestos_del_xml_no_cuentan_como_iva(sede):
    # Movistar: la cabecera suma IVA 30.668 + INC de telefonia 785
    f = _factura(sede, 80, "COMPRA", "161411.00", "31453.00")
    Factura.objects.filter(pk=f.pk).update(iva_xml=Decimal("30668.00"))
    _factura(
        sede, 81, "COMPRA", "100000.00", "19000.00"
    )  # sin XML (listado DIAN): la cabecera es el IVA
    r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))
    assert r["compras"]["iva_neto"] == Decimal("49668.00")
    assert r["compras"]["otros_impuestos"] == Decimal("785.00")
    assert any("otros impuestos del XML" in a for a in r["avisos"])


def test_ventas_sin_municipio_de_prestacion_se_listan(sede):
    # Auditoria SIMPLE 2026-12-04: la base ICA por municipio no es auditable sin el municipio de la prestacion.
    sin = _factura(sede, 60, "VENTA", "1000000.00", "190000.00")
    con = _factura(sede, 61, "VENTA", "2000000.00", "380000.00")
    Factura.objects.filter(pk=con.pk).update(municipio_prestacion="25175")
    nc = _factura(sede, 62, "VENTA", "100000.00", "19000.00", tipo="NC")

    v = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))["ventas"]
    assert sin.numero in v["sin_municipio_prestacion"]
    assert con.numero not in v["sin_municipio_prestacion"]
    assert nc.numero not in v["sin_municipio_prestacion"]  # las notas credito no cuentan
