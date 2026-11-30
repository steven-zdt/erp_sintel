"""
Ventas distingue el IVA AIU (decision del usuario 2026-11-18 y 2026-11-30): la venta que nace de una cotizacion AIU queda
AIU con los mismos totales (IVA solo sobre la utilidad); al vincular la factura manda la factura.
"""

from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services import CotizacionService
from apps.facturas.models import Factura
from apps.ventas.services.crud_service import VentaCRUDService


@pytest.fixture
def cliente(db):
    return Cliente.objects.create(
        razon_social="Conjunto AIU",
        numero_documento="901761387",
        tipo_documento="NIT",
        tipo_persona="JURIDICA",
    )


def _cotizacion(cliente, aiu=True):
    cot = CotizacionService.crear_preforma(
        {
            "configuracion": ConfiguracionCotizacion.objects.create(
                nombre_configuracion="Perfil venta AIU", dias_validez=15
            ),
            "cliente": cliente,
            "aplica_aiu": aiu,
            "porcentaje_aiu_admin": 10,
            "porcentaje_aiu_imprevistos": 5,
            "porcentaje_aiu_utilidad": 5,
            "items": [
                {
                    "tipo_item": "SERVICIO",
                    "cantidad": 1,
                    "costo_unitario": 1000000,
                    "porcentaje_utilidad": 0,
                }
            ],
        }
    )
    Cotizacion.objects.filter(pk=cot.pk).update(estado=Cotizacion.Estado.APROBADA)
    cot.refresh_from_db()
    return cot


def _factura(modalidad, subtotal="1200000.00", iva="9500.00"):
    return Factura.objects.create(
        numero=f"FV-{modalidad}",
        tipo=Factura.TipoFactura.FE,
        naturaleza=Factura.Naturaleza.VENTA,
        estado=Factura.Estado.ACEPTADA,
        fecha_emision="2026-11-18T10:00:00Z",
        emisor_nit="901123299",
        emisor_razon_social="SINTEL",
        receptor_nit="901761387",
        receptor_razon_social="Conjunto AIU",
        subtotal=Decimal(subtotal),
        impuestos=Decimal(iva),
        total=Decimal(subtotal) + Decimal(iva),
        modalidad_iva=modalidad,
    )


@pytest.mark.django_db
def test_cotizacion_aiu_convertida_conserva_su_total(cliente, empresa):
    cot = _cotizacion(cliente)
    assert cot.total_con_impuestos == Decimal("1209500.00")
    venta = CotizacionService.convertir_a_venta(cot)
    assert venta.aplica_aiu is True
    assert venta.porcentaje_aiu_utilidad == Decimal("5")
    # Como la factura AIU: subtotal = todo antes del IVA de la utilidad
    assert venta.subtotal == Decimal("1200000.00")
    assert venta.impuestos == Decimal("9500.00")
    assert venta.total_neto == cot.total_con_impuestos


@pytest.mark.django_db
def test_cotizacion_normal_convertida_no_es_aiu(cliente, empresa):
    venta = CotizacionService.convertir_a_venta(_cotizacion(cliente, aiu=False))
    assert venta.aplica_aiu is False
    assert venta.impuestos == Decimal("190000.00")


@pytest.mark.django_db
def test_al_vincular_manda_la_factura(cliente, empresa):
    venta = CotizacionService.convertir_a_venta(_cotizacion(cliente, aiu=False))
    venta = VentaCRUDService.vincular_factura(venta, _factura("AIU"))
    assert venta.aplica_aiu is True
    assert venta.total_neto == Decimal("1209500.00")
    assert any("AIU" in a for a in venta._advertencias_modalidad)


@pytest.mark.django_db
def test_factura_en_revision_no_cambia_la_venta(cliente, empresa):
    venta = CotizacionService.convertir_a_venta(_cotizacion(cliente))
    venta = VentaCRUDService.vincular_factura(venta, _factura("REVISAR"))
    assert venta.aplica_aiu is True
    assert any("revision" in a for a in venta._advertencias_modalidad)


@pytest.mark.django_db
def test_confirmar_la_factura_actualiza_su_venta(cliente, empresa):
    from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

    venta = CotizacionService.convertir_a_venta(_cotizacion(cliente, aiu=False))
    factura = _factura("REVISAR")
    VentaCRUDService.vincular_factura(venta, factura)
    ModalidadIvaService.confirmar(
        factura, modalidad="AIU", fuente="Contrato", referencia="Contrato 12", motivo="Obra AIU"
    )
    venta.refresh_from_db()
    assert venta.aplica_aiu is True


@pytest.mark.django_db
def test_listado_expone_la_modalidad(api_admin, cliente, empresa):
    venta = CotizacionService.convertir_a_venta(_cotizacion(cliente))
    r = api_admin.get(f"/api/v1/ventas/{venta.uuid}/")
    assert r.status_code == 200 and r.json()["aplica_aiu"] is True


@pytest.mark.django_db
def test_clasificar_la_factura_actualiza_la_venta_ya_vinculada(cliente, empresa):
    # Las ventas ya vinculadas (p. ej. FST355) heredan la modalidad cuando el comando clasifica su factura
    from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

    venta = CotizacionService.convertir_a_venta(_cotizacion(cliente, aiu=False))
    factura = _factura("NORMAL")
    VentaCRUDService.vincular_factura(venta, factura)
    xml = (
        '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
        'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        "<cac:InvoiceLine><cbc:Note>Contrato de servicios AIU por concepto de: obra</cbc:Note>"
        "<cbc:LineExtensionAmount>1428000.00</cbc:LineExtensionAmount><cac:TaxTotal><cac:TaxSubtotal>"
        "<cbc:TaxableAmount>59500.00</cbc:TaxableAmount><cbc:TaxAmount>11305.00</cbc:TaxAmount>"
        "<cac:TaxCategory><cbc:Percent>19</cbc:Percent><cac:TaxScheme><cbc:ID>01</cbc:ID></cac:TaxScheme>"
        "</cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal></cac:InvoiceLine></Invoice>"
    )
    ModalidadIvaService.clasificar(factura, ubl_xml=xml)
    venta.refresh_from_db()
    assert factura.modalidad_iva == "AIU" and venta.aplica_aiu is True
