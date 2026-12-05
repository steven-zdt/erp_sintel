"""
Modalidad del IVA de la factura (NORMAL / AIU / REVISAR), decision del usuario 2026-11-18: el ERP distingue la
factura AIU (IVA solo sobre la utilidad) con la evidencia del XML; lo dudoso va a revision y un ADMIN lo
confirma con soporte. Los XML de prueba reproducen lo que traen FST355 (AIU), FST365 (nota AIU con IVA sobre
todo) y las compras de supermercado (cargo de linea no gravado).
"""

from decimal import Decimal

import pytest
from django.core.management import call_command

from apps.facturas.models import Factura
from apps.facturas.services.aiu import detectar_modalidad_iva, evidencia_xml
from apps.facturas.services.crud_service import FacturaCRUDService
from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

FACTURAS = "/api/v1/facturas/"

_NS = (
    'xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'
)


def _xml(*, valor, base, iva, nota="", cargo=None, firma=""):
    nota_xml = f"<cbc:Note>{nota}</cbc:Note>" if nota else ""
    cargo_xml = (
        f"<cac:AllowanceCharge><cbc:ChargeIndicator>true</cbc:ChargeIndicator>"
        f"<cbc:Amount>{cargo}</cbc:Amount></cac:AllowanceCharge>"
        if cargo
        else ""
    )
    return (
        f"<Invoice {_NS}><cbc:ID>T1</cbc:ID>{firma}"
        f"<cac:InvoiceLine><cbc:ID>1</cbc:ID>{nota_xml}"
        f"<cbc:LineExtensionAmount>{valor}</cbc:LineExtensionAmount>{cargo_xml}"
        f"<cac:TaxTotal><cbc:TaxAmount>{iva}</cbc:TaxAmount><cac:TaxSubtotal>"
        f"<cbc:TaxableAmount>{base}</cbc:TaxableAmount><cbc:TaxAmount>{iva}</cbc:TaxAmount>"
        f"<cac:TaxCategory><cbc:Percent>19.00</cbc:Percent>"
        f"<cac:TaxScheme><cbc:ID>01</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
        f"</cac:TaxSubtotal></cac:TaxTotal></cac:InvoiceLine></Invoice>"
    )


NOTA_AIU = "Contrato de servicios AIU por concepto de: mano de obra, instalaciones electricas"
XML_AIU = _xml(valor="3819484.00", base="190974.20", iva="36285.10", nota=NOTA_AIU)
XML_NOTA_SIN_BASE = _xml(valor="6788795.00", base="6788795.00", iva="1289871.05", nota=NOTA_AIU)
XML_BASE_SIN_NOTA = _xml(valor="3819484.00", base="190974.20", iva="36285.10")
XML_SUPERMERCADO = _xml(valor="23465.58", base="19549.58", iva="3714.42", cargo="3916.00")
XML_NORMAL = _xml(
    valor="435667.00",
    base="435667.00",
    iva="82776.73",
    # «AIU» dentro de un bloque base64 (firma) no es evidencia
    firma="<ds:Signature xmlns:ds='http://www.w3.org/2000/09/xmldsig#'>QUJDAIUxyz==</ds:Signature>",
)


def _factura(subtotal, impuestos, xml=None, numero="FMOD-1", **extra):
    datos = {
        "numero": numero,
        "tipo": Factura.TipoFactura.FE,
        "naturaleza": Factura.Naturaleza.VENTA,
        "estado": Factura.Estado.ACEPTADA,
        "fecha_emision": "2026-01-21T10:18:00Z",
        "emisor_nit": "901123299",
        "emisor_razon_social": "SINTEL",
        "receptor_nit": "901761387",
        "receptor_razon_social": "Cliente AIU",
        "subtotal": Decimal(subtotal),
        "impuestos": Decimal(impuestos),
        "total": Decimal(subtotal) + Decimal(impuestos),
        **extra,
    }
    return FacturaCRUDService.crear(datos, {"ubl_xml": xml} if xml else None)


# ── Evidencia del XML ─────────────────────────────────────────────────────────────────────────


def test_evidencia_de_una_factura_aiu():
    e = evidencia_xml(XML_AIU)
    assert e["nota_aiu"] and e["base_gravable_reducida"]
    assert e["base_gravable_iva"] == Decimal("190974.20")


def test_aiu_dentro_de_la_firma_no_cuenta():
    assert evidencia_xml(XML_NORMAL)["nota_aiu"] is False


def test_cargo_de_linea_no_es_base_reducida():
    assert evidencia_xml(XML_SUPERMERCADO)["base_gravable_reducida"] is False


def test_xml_ilegible_o_vacio():
    assert evidencia_xml(None) is None and evidencia_xml("no es xml") is None


# ── Clasificacion al crear ────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("xml", "subtotal", "iva", "esperado"),
    [
        (XML_AIU, "3819484.00", "36285.10", "AIU"),
        (XML_NOTA_SIN_BASE, "6788795.00", "1289871.05", "REVISAR"),
        (XML_BASE_SIN_NOTA, "3819484.00", "36285.10", "REVISAR"),
        (XML_SUPERMERCADO, "23465.58", "3714.42", "NORMAL"),
        (XML_NORMAL, "435667.00", "82776.73", "NORMAL"),
    ],
)
def test_se_clasifica_al_crear(xml, subtotal, iva, esperado):
    factura = _factura(subtotal, iva, xml)
    factura.refresh_from_db()
    assert factura.modalidad_iva == esperado
    assert factura.modalidad_iva_detalle["origen"] == "AUTOMATICA"
    if esperado == "AIU":
        assert factura.aiu_base_gravable == Decimal("190974.20")


@pytest.mark.django_db
def test_sin_xml_la_proporcion_sola_va_a_revision():
    factura = _factura("3819484.00", "36285.10")
    from apps.facturas.models import ItemFactura

    ItemFactura.objects.create(
        factura=factura,
        descripcion="Obra",
        cantidad=1,
        valor_unitario=Decimal("3819484.00"),
        porcentaje_iva=Decimal("19.00"),
        valor_iva=Decimal("36285.10"),
        subtotal=Decimal("3819484.00"),
        total=Decimal("3855769.10"),
    )
    assert detectar_modalidad_iva(factura)["modalidad"] == "REVISAR"


@pytest.mark.django_db
def test_comando_clasifica_y_respeta_lo_confirmado(capsys):
    aiu = _factura("3819484.00", "36285.10", XML_AIU, numero="FMOD-A")
    Factura.objects.filter(pk=aiu.pk).update(modalidad_iva="NORMAL", modalidad_iva_detalle={})
    manual = _factura("6788795.00", "1289871.05", XML_NOTA_SIN_BASE, numero="FMOD-M")
    ModalidadIvaService.confirmar(
        manual, modalidad="NORMAL", fuente="Contador", referencia="Acta 1", motivo="IVA pleno"
    )
    call_command("clasificar_modalidad_iva", "--dry-run")
    aiu.refresh_from_db()
    assert aiu.modalidad_iva == "NORMAL"  # dry-run no guarda
    call_command("clasificar_modalidad_iva")
    aiu.refresh_from_db()
    manual.refresh_from_db()
    assert aiu.modalidad_iva == "AIU"
    assert manual.modalidad_iva == "NORMAL"  # lo confirmado a mano no se toca
    assert "AIU" in capsys.readouterr().out


# ── Confirmacion manual (API) ─────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_confirmar_modalidad_por_api(api_admin, api_operador):
    factura = _factura("6788795.00", "1289871.05", XML_NOTA_SIN_BASE)
    url = f"{FACTURAS}{factura.uuid}/confirmar-modalidad-iva/"
    cuerpo = {
        "modalidad": "NORMAL",
        "fuente": "Contador",
        "referencia": "Correo 2026-11-18",
        "motivo": "IVA pleno",
    }
    assert api_operador.post(url, cuerpo, format="json").status_code == 403
    r = api_admin.post(url, {**cuerpo, "referencia": ""}, format="json")
    assert 400 <= r.status_code < 500
    r = api_admin.post(url, cuerpo, format="json")
    assert r.status_code == 200, r.content
    info = r.json()["modalidad_iva_info"]
    assert r.json()["modalidad_iva"] == "NORMAL" and info["origen"] == "MANUAL"
    assert info["historial"][-1]["de"] == "REVISAR" and info["historial"][-1]["referencia"]


@pytest.mark.django_db
def test_filtro_y_listado_por_modalidad(api_admin):
    _factura("3819484.00", "36285.10", XML_AIU, numero="FMOD-L1")
    _factura("435667.00", "82776.73", XML_NORMAL, numero="FMOD-L2")
    r = api_admin.get(f"{FACTURAS}?modalidad_iva=AIU")
    assert r.status_code == 200
    filas = r.json().get("results", r.json())
    assert [f["numero"] for f in filas] == ["FMOD-L1"]
    assert filas[0]["modalidad_iva"] == "AIU"


@pytest.mark.django_db
def test_montos_en_texto_como_los_trae_la_carga():
    # Regresion (smoke iva_aiu 2026-11-18): la carga crea la factura con los montos del DTO como texto;
    # comparar texto con 0 fallaba en silencio y la factura AIU quedaba NORMAL.
    factura = _factura("3819484.00", "36285.10", XML_AIU, numero="FMOD-TXT")
    Factura.objects.filter(pk=factura.pk).update(modalidad_iva="NORMAL", modalidad_iva_detalle={})
    factura.subtotal, factura.impuestos = "3819484.00", "36285.10"
    assert ModalidadIvaService.clasificar(factura, ubl_xml=XML_AIU)["modalidad"] == "AIU"


# ── IVA del XML separado de otros impuestos (INC, bolsas), 2026-11-20 ─────────────────────────────
XML_CON_BOLSA = (
    f"<Invoice {_NS}><cbc:ID>T2</cbc:ID>"
    "<cac:TaxTotal><cbc:TaxAmount>5071.23</cbc:TaxAmount><cac:TaxSubtotal>"
    "<cbc:TaxableAmount>26690.68</cbc:TaxableAmount><cbc:TaxAmount>5071.23</cbc:TaxAmount>"
    "<cac:TaxCategory><cbc:Percent>19.00</cbc:Percent><cac:TaxScheme><cbc:ID>01</cbc:ID></cac:TaxScheme>"
    "</cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>"
    "<cac:TaxTotal><cbc:TaxAmount>73.00</cbc:TaxAmount><cac:TaxSubtotal>"
    "<cbc:TaxAmount>73.00</cbc:TaxAmount><cac:TaxCategory><cac:TaxScheme><cbc:ID>22</cbc:ID>"
    "</cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>"
    "<cac:InvoiceLine><cbc:ID>1</cbc:ID><cbc:LineExtensionAmount>26690.68</cbc:LineExtensionAmount>"
    "<cac:TaxTotal><cbc:TaxAmount>5071.23</cbc:TaxAmount><cac:TaxSubtotal>"
    "<cbc:TaxableAmount>26690.68</cbc:TaxableAmount><cbc:TaxAmount>5071.23</cbc:TaxAmount>"
    "<cac:TaxCategory><cbc:Percent>19.00</cbc:Percent><cac:TaxScheme><cbc:ID>01</cbc:ID></cac:TaxScheme>"
    "</cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal></cac:InvoiceLine></Invoice>"
)


def test_impuestos_por_esquema_separa_el_iva_de_la_bolsa():
    from apps.facturas.services.aiu import impuestos_por_esquema

    assert impuestos_por_esquema(XML_CON_BOLSA) == {
        "01": Decimal("5071.23"),
        "22": Decimal("73.00"),
    }
    assert impuestos_por_esquema(None) is None


@pytest.mark.django_db
def test_clasificar_guarda_el_iva_del_xml_aun_confirmada_a_mano(empresa):
    f = _factura("26690.68", "5144.23", XML_CON_BOLSA, numero="FMOD-BOLSA")
    f.refresh_from_db()
    assert f.iva_xml == Decimal("5071.23")
    assert f.otros_impuestos_xml == {"22": "73.00"}
    Factura.objects.filter(pk=f.pk).update(
        iva_xml=None, otros_impuestos_xml={}, modalidad_iva_detalle={"origen": "MANUAL"}
    )
    f.refresh_from_db()
    ModalidadIvaService.clasificar(f, ubl_xml=XML_CON_BOLSA)
    f.refresh_from_db()
    assert f.iva_xml == Decimal("5071.23")


@pytest.mark.django_db
def test_municipio_prestacion_se_edita_por_api_con_codigo_dane(api_admin, empresa):
    from apps.empresa.models import Sede

    f = _factura("1000000", "190000", numero="FMOD-MUN")
    url = f"{FACTURAS}{f.uuid}/"
    # Fuente unica de municipios = Empresa > Sedes: sin una sede en Chia el codigo se rechaza.
    r = api_admin.patch(url, {"municipio_prestacion": "25175"}, format="json")
    assert r.status_code == 400 and "Sedes" in str(r.content), r.content
    Sede.objects.create(nombre="Sede Chia", codigo_municipio="25175", municipio="Chia")
    r = api_admin.patch(url, {"municipio_prestacion": "25175"}, format="json")
    assert r.status_code == 200, r.content
    f.refresh_from_db()
    assert f.municipio_prestacion == "25175"
    r = api_admin.patch(url, {"municipio_prestacion": "Chia"}, format="json")
    assert 400 <= r.status_code < 500
    # Vacio sigue siendo valido (el ERP no deduce el municipio).
    r = api_admin.patch(url, {"municipio_prestacion": ""}, format="json")
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_aiu_con_utilidad_como_unica_linea_gravada_es_aiu():
    # Administracion e Imprevistos sin IVA; solo la utilidad lleva IVA: contra el contrato la base es reducida.
    def linea(n, valor, base, iva, tarifa):
        return (
            f"<cac:InvoiceLine><cbc:ID>{n}</cbc:ID><cbc:LineExtensionAmount>{valor}</cbc:LineExtensionAmount>"
            f"<cac:TaxTotal><cbc:TaxAmount>{iva}</cbc:TaxAmount><cac:TaxSubtotal>"
            f"<cbc:TaxableAmount>{base}</cbc:TaxableAmount><cbc:TaxAmount>{iva}</cbc:TaxAmount>"
            f"<cac:TaxCategory><cbc:Percent>{tarifa}</cbc:Percent>"
            f"<cac:TaxScheme><cbc:ID>01</cbc:ID></cac:TaxScheme></cac:TaxCategory>"
            f"</cac:TaxSubtotal></cac:TaxTotal></cac:InvoiceLine>"
        )

    xml = (
        f"<Invoice {_NS}><cbc:ID>T1</cbc:ID><cbc:Note>{NOTA_AIU}</cbc:Note>"
        + linea(1, "1000.00", "0.00", "0.00", "0.00")
        + linea(2, "100.00", "0.00", "0.00", "0.00")
        + linea(3, "50.00", "50.00", "9.50", "19.00")
        + "</Invoice>"
    )
    r = evidencia_xml(xml)
    assert r["valor_lineas_total"] == Decimal("1150.00")
    assert r["base_gravable_reducida"] is False  # por linea no lo parece
    f = _factura("1150.00", "9.50", xml=xml, numero="FMOD-UTIL")
    det = detectar_modalidad_iva(f, ubl_xml=xml)
    assert det["modalidad"] == "AIU"
    assert det["base_gravable"] == Decimal("50.00")


@pytest.mark.django_db
def test_endpoint_estructura_iva_lee_el_xml(api_admin):
    f = _factura("6788795.00", "1289871.05", xml=XML_NOTA_SIN_BASE, numero="FMOD-EST")
    r = api_admin.get(f"{FACTURAS}{f.uuid}/estructura-iva/")
    assert r.status_code == 200, r.content
    assert r.json()["tipo"] == "AIU_IVA_PLENO"
    assert r.json()["numero"] == "FMOD-EST"
