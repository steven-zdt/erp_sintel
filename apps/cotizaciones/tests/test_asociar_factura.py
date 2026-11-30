"""
Con la cotizacion aprobada se asocia una factura de venta ya cargada (el ERP aun no emite facturas):
la persona la escoge de la lista; que no exista todavia no impide aprobar.
"""

# ruff: noqa: F811 -- `perfil` es el fixture importado

import re
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.tests.test_plantillas_cotizacion import COTIZACIONES, _cuerpo, perfil  # noqa: F401
from apps.facturas.models import Factura
from apps.ventas.models import Venta


def _factura(numero, nit, total, **extra):
    return Factura.objects.create(
        numero=numero,
        consecutivo=int(re.sub(r"\D", "", numero)),
        naturaleza="VENTA",
        fecha_emision=timezone.now(),
        emisor_nit="900000000",
        receptor_nit=nit,
        receptor_razon_social="Cliente",
        total=Decimal(total),
        **extra,
    )


@pytest.mark.django_db
def test_se_escoge_la_factura_y_la_venta_queda_cruzada(
    client, usuario_admin, api_admin, perfil, factory_cliente, empresa
):
    cliente = factory_cliente(empresa=empresa)
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, cliente=cliente.id), format="json")
    assert r.status_code == 201, r.content
    cot = Cotizacion.objects.get(uuid=r.json()["uuid"])
    url = f"{COTIZACIONES}{cot.uuid}/"
    client.force_login(usuario_admin)

    def panel():
        return client.get(f"/ui/cotizaciones/partials/ver/{cot.uuid}/?facturar=1")

    # Sin factura cargada la aprobacion pasa igual
    r = api_admin.post(
        url + "aprobar-cliente/",
        {"fecha_aprobacion": timezone.localdate().isoformat()},
        format="multipart",
    )
    assert r.status_code == 200, r.content
    html = panel().content.decode()
    assert 'data-cot-accion="abrir-factura"' in html and "crear-venta" not in html
    assert "No hay facturas de venta de este cliente" in html

    nit = cliente.numero_documento
    cot.refresh_from_db()
    lejana = _factura("FV901", nit, "9999999.00")
    igual = _factura("FV902", nit, cot.total_con_impuestos)
    ajena = _factura("FV903", "111222333", cot.total_con_impuestos)
    anulada = _factura("FV904", nit, cot.total_con_impuestos, estado="ANULADA")
    venta = Venta.objects.create(
        cliente=cliente, factura_asociada=igual, fecha_emision=timezone.localdate()
    )

    html = panel().content.decode()
    ofrecidas = re.findall(r'data-factura="([^"]+)"', html)
    assert ofrecidas == [str(igual.uuid), str(lejana.uuid)]  # la de igual valor primero
    assert str(ajena.uuid) not in html and str(anulada.uuid) not in html
    assert "Mismo valor" in html

    r = api_admin.post(url + "vincular-factura/", {"factura_uuid": str(igual.uuid)}, format="json")
    assert r.status_code == 200, r.content
    venta.refresh_from_db()
    assert venta.cotizacion_uuid == cot.uuid
    html = panel().content.decode()
    assert "FV902" in html and 'data-cot-accion="quitar-factura"' in html
    assert 'data-cot-accion="abrir-factura"' not in html

    r = api_admin.post(url + "desvincular-factura/", {}, format="json")
    assert r.status_code == 200, r.content
    venta.refresh_from_db()
    igual.refresh_from_db()
    cot.refresh_from_db()
    assert venta.cotizacion_uuid is None and igual.cotizacion_uuid is None
    assert cot.estado == Cotizacion.Estado.APROBADA


@pytest.mark.django_db
@pytest.mark.parametrize(
    "estado, cruza", [(Venta.Estado.ANULADA, True), (Venta.Estado.BORRADOR, False)]
)
def test_una_venta_anulada_no_retiene_la_cotizacion(
    api_admin, perfil, factory_cliente, empresa, estado, cruza
):
    cliente = factory_cliente(empresa=empresa)
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, cliente=cliente.id), format="json")
    cot = Cotizacion.objects.get(uuid=r.json()["uuid"])
    Cotizacion.objects.filter(pk=cot.pk).update(estado=Cotizacion.Estado.APROBADA)
    hoy = timezone.localdate()
    previa = Venta.objects.create(
        cliente=cliente, fecha_emision=hoy, estado=estado, cotizacion_uuid=cot.uuid
    )
    factura = _factura("FV905", cliente.numero_documento, cot.total_con_impuestos)
    facturada = Venta.objects.create(cliente=cliente, fecha_emision=hoy, factura_asociada=factura)

    r = api_admin.post(
        f"{COTIZACIONES}{cot.uuid}/vincular-factura/",
        {"factura_uuid": str(factura.uuid)},
        format="json",
    )
    assert r.status_code == 200, r.content
    previa.refresh_from_db()
    facturada.refresh_from_db()
    assert (facturada.cotizacion_uuid, previa.cotizacion_uuid) == (
        (cot.uuid, None) if cruza else (None, cot.uuid)
    )
