"""
El PDF refleja lo guardado (pedido del 2026-11-30): aprobacion del cliente, «Válida hasta» que
escribe el usuario y, en las cotizaciones armadas desde su factura, las cifras de la factura.
"""

# ruff: noqa: F811 -- `perfil` es el fixture importado

import datetime
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template.loader import render_to_string
from django.utils import timezone

from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services.pdf_export_service import CotizacionPDFExportService as PDF
from apps.cotizaciones.tests.test_plantillas_cotizacion import COTIZACIONES, _cuerpo, perfil  # noqa: F401
from apps.facturas.models import Factura

PLANTILLA = "cotizaciones/pdf/formato_profesional.html"


def _crear(api, perfil, **extra):
    r = api.post(COTIZACIONES, _cuerpo(perfil, **extra), format="json")
    assert r.status_code == 201, r.content
    return Cotizacion.objects.get(uuid=r.json()["uuid"])


def _html(cotizacion):
    return render_to_string(PLANTILLA, PDF.preparar_contexto(cotizacion))


def _validez(cotizacion):
    filas = PDF.preparar_contexto(cotizacion)["condiciones_filas"]
    return next(c["texto"] for f in filas for c in f if c["titulo"] == "Validez de la oferta")


@pytest.mark.django_db
def test_valida_hasta_se_guarda_y_sale_en_el_pdf(api_admin, perfil, empresa):
    cot = _crear(api_admin, perfil, fecha_emision="2026-03-01", fecha_vencimiento="2026-03-31")
    assert cot.fecha_vencimiento == datetime.date(2026, 3, 31)
    assert "por 30 días calendario, hasta el 31/03/2026" in _validez(cot)

    url = f"{COTIZACIONES}{cot.uuid}/"
    # Guardar sin cambiar emision ni plantilla (lo que hace el editor) no lo recalcula
    r = api_admin.patch(
        url, {"fecha_emision": "2026-03-01", "configuracion": cot.configuracion_id}, format="json"
    )
    assert r.status_code == 200, r.content
    cot.refresh_from_db()
    assert cot.fecha_vencimiento == datetime.date(2026, 3, 31)

    r = api_admin.patch(url, {"fecha_vencimiento": "2026-03-02"}, format="json")
    assert r.status_code == 200, r.content
    cot.refresh_from_db()
    assert "por 1 día calendario" in _validez(cot)

    r = api_admin.patch(url, {"fecha_vencimiento": "2026-02-28"}, format="json")
    assert r.status_code == 400, r.content
    r = api_admin.post(
        COTIZACIONES,
        _cuerpo(perfil, fecha_emision="2026-03-01", fecha_vencimiento="2026-02-01"),
        format="json",
    )
    assert r.status_code == 400, r.content


@pytest.mark.django_db
def test_pdf_muestra_la_aprobacion_y_la_orden_de_compra(
    api_admin, perfil, factory_cliente, empresa
):
    cot = _crear(api_admin, perfil, cliente=factory_cliente(empresa=empresa).id)
    assert PDF.preparar_contexto(cot)["aprobacion"] is None
    hoy = timezone.localdate()
    r = api_admin.post(
        f"{COTIZACIONES}{cot.uuid}/aprobar-cliente/",
        {
            "fecha_aprobacion": hoy.isoformat(),
            "tipo": "ORDEN_COMPRA",
            "referencia": "OC-778",
            "archivo": SimpleUploadedFile("oc.pdf", b"%PDF-1.4 oc", content_type="application/pdf"),
        },
        format="multipart",
    )
    assert r.status_code == 200, r.content
    cot.refresh_from_db()
    html = _html(cot)
    assert f"{hoy:%d/%m/%Y}" in html and "Aprobada por el cliente" in html
    assert "Orden de compra del cliente:</span> OC-778" in html
    assert PDF.generar_pdf_publico(cot).startswith(b"%PDF")


@pytest.mark.django_db
def test_pdf_usa_las_cifras_de_la_factura_cuando_el_valor_no_sale_de_los_items(
    api_admin, perfil, empresa
):
    cot = _crear(api_admin, perfil)
    items = PDF.preparar_contexto(cot)["subtotal_items"]
    Factura.objects.create(
        numero="FV-PDF-1",
        naturaleza="VENTA",
        subtotal=Decimal("470400.00"),
        impuestos=Decimal("3990.00"),
        total=Decimal("474390.00"),
        cotizacion_uuid=cot.uuid,
        fecha_emision=timezone.now(),
    )
    # En borrador manda la formula: no se toma nada de la factura
    assert PDF.preparar_contexto(cot)["segun_factura"] is None

    Cotizacion.objects.filter(pk=cot.pk).update(
        estado=Cotizacion.Estado.APROBADA, total_con_impuestos=Decimal("474390.00")
    )
    cot.refresh_from_db()
    contexto = PDF.preparar_contexto(cot)
    assert contexto["total_neto"] == Decimal("474390.00")
    datos = contexto["segun_factura"]
    assert datos["desglose"] and datos["subtotal"] == Decimal("470400.00")
    assert items + datos["diferencia"] * (-1 if datos["signo"] else 1) == datos["subtotal"]
    html = _html(cot)
    assert "Diferencia según factura FV-PDF-1" in html and "sobre la utilidad" not in html
    assert PDF.generar_pdf_publico(cot).startswith(b"%PDF")


@pytest.mark.django_db
def test_pdf_cambia_los_caracteres_que_la_fuente_no_dibuja(api_admin, perfil, empresa):
    texto = "HUM‑VEH 20 TB − Cámara"
    item = {
        "tipo_item": "SERVICIO",
        "descripcion": texto,
        "cantidad": "1",
        "costo_unitario": "1000",
    }
    cot = _crear(api_admin, perfil, items=[{**item, "porcentaje_utilidad": "10"}])
    contexto = PDF.preparar_contexto(cot)
    assert contexto["capitulos"][0]["items"][0].descripcion == "HUM-VEH 20 TB - Cámara"
    assert cot.items.get().descripcion == texto
