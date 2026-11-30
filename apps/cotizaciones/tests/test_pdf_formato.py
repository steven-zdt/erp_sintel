"""El PDF agrupa los items por capitulos y trae las condiciones y la firma del formato corporativo."""

import datetime

import pytest

from apps.cotizaciones.services import CotizacionService
from apps.cotizaciones.services.pdf_export_service import CotizacionPDFExportService


def _item(tipo, descripcion):
    return {
        "tipo_item": tipo,
        "descripcion": descripcion,
        "cantidad": 2,
        "costo_unitario": 100000,
        "porcentaje_utilidad": 10,
        "unidad": "UND",
        "orden": 1,
    }


@pytest.mark.django_db
def test_pdf_agrupa_en_capitulos_y_trae_condiciones(empresa, factory_cliente):
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )
    cotizacion = CotizacionService.crear_preforma(
        {
            "cliente": factory_cliente(empresa=empresa).id,
            "fecha_emision": datetime.date(2026, 3, 30),
            "items": [_item("PRODUCTO", "Camara IP"), _item("SERVICIO", "Instalacion")],
        }
    )

    contexto = CotizacionPDFExportService.preparar_contexto(cotizacion)

    # Solo los capitulos con items, numerados de corrido (1.0, 2.0...).
    assert [(c["numero"], c["titulo"]) for c in contexto["capitulos"]] == [
        (1, "Dispositivos y equipos"),
        (2, "Montaje y puesta en marcha"),
    ]
    assert sum(c["subtotal"] for c in contexto["capitulos"]) == contexto["subtotal_items"]
    titulos = [c["titulo"] for fila in contexto["condiciones_filas"] for c in fila]
    assert "Garantías" in titulos and "Normatividad técnica" in titulos
    assert contexto["fecha_larga"] == "30 de marzo de 2026"
    assert contexto["firmante"]["correo"] == "ceo@sintel.net.co"
    assert contexto["firmante"]["correo_alterno"] == "sintel.technology@gmail.com"

    pdf = CotizacionPDFExportService.generar_pdf_publico(cotizacion)
    assert pdf.startswith(b"%PDF")


@pytest.mark.django_db
def test_pdf_escribe_al_contacto_comercial_no_al_correo_de_facturacion(empresa, factory_cliente):
    from apps.clientes.models import ContactoCliente
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )
    cliente = factory_cliente(empresa=empresa)
    cliente.email = "facturacion@cliente.co"
    cliente.save()
    ContactoCliente.objects.create(
        cliente=cliente,
        nombre_completo="Ana Comercial",
        email="ana@cliente.co",
        es_contacto_comercial=True,
    )
    cotizacion = CotizacionService.crear_preforma(
        {
            "cliente": cliente.id,
            "fecha_emision": datetime.date(2026, 3, 30),
            "items": [_item("PRODUCTO", "Camara IP")],
        }
    )

    contacto = CotizacionPDFExportService.preparar_contexto(cotizacion)["contacto_cliente"]

    assert contacto["email"] == "ana@cliente.co" and contacto["nombre"] == "Ana Comercial"

    ContactoCliente.objects.filter(cliente=cliente).update(es_contacto_comercial=False)
    contacto = CotizacionPDFExportService.preparar_contexto(cotizacion)["contacto_cliente"]
    assert contacto["email"] == ""  # sin contacto comercial no se usa facturacion@cliente.co
