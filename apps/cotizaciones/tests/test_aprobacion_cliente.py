"""
Aprobacion por el cliente (decision del usuario 2026-11-30): desde BORRADOR o ENVIADA la cotizacion
queda APROBADA, admite aprobacion escrita u orden de compra y sigue la cascada (venta, proyecto).
"""

# ruff: noqa: F811 -- `perfil` es el fixture importado

import datetime

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.approvals.models import SolicitudAprobacion
from apps.clientes.models import Cliente
from apps.cotizaciones.models import Cotizacion, CotizacionSoporteAprobacion
from apps.cotizaciones.tests.test_plantillas_cotizacion import COTIZACIONES, _cuerpo, perfil  # noqa: F401
from apps.ventas.models import Venta

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4 orden de compra de prueba"


def _hoy():
    return timezone.localdate().isoformat()


def _pdf(nombre="OC-100.pdf", contenido=PDF):
    return SimpleUploadedFile(nombre, contenido, content_type="application/pdf")


@pytest.fixture
def cliente():
    return Cliente.objects.create(
        razon_social="Cliente Aprobador SAS", numero_documento="900123456", tipo_documento="31"
    )


def _crear(api, perfil, **extra):
    item = {"tipo_item": "SERVICIO", "descripcion": "Instalación", "cantidad": "1"}
    item["costo_unitario"] = "100000"
    extra.setdefault("items", [item])
    r = api.post(COTIZACIONES, _cuerpo(perfil, **extra), format="json")
    assert r.status_code == 201, r.content
    return r.json()["uuid"]


def _aprobar(api, uuid, **datos):
    datos.setdefault("fecha_aprobacion", _hoy())
    return api.post(f"{COTIZACIONES}{uuid}/aprobar-cliente/", datos, format="multipart")


def test_desde_borrador_con_orden_de_compra_queda_aprobada_y_pasa_a_venta(
    api_admin,
    perfil,
    cliente,
):
    uuid = _crear(api_admin, perfil)
    r = _aprobar(
        api_admin,
        uuid,
        cliente=str(cliente.uuid),
        tipo="ORDEN_COMPRA",
        referencia="OC-100",
        archivo=_pdf(),
    )
    assert r.status_code == 200, r.content
    assert r.json()["estado"] == "APROBADA"

    cot = Cotizacion.objects.get(uuid=uuid)
    assert cot.cliente_id == cliente.pk
    assert cot.fecha_aprobacion_cliente == timezone.localdate()
    motivos = list(cot.historial_estados.values_list("estado_nuevo", "motivo"))
    assert {estado for estado, _ in motivos} == {"ENVIADA", "APROBADA"}
    assert all("OC-100" in m and "Cliente asignado" in m for _, m in motivos)

    [soporte] = api_admin.get(f"{COTIZACIONES}{uuid}/soportes-aprobacion/").json()
    assert soporte["tipo"] == "ORDEN_COMPRA" and soporte["nombre_original"] == "OC-100.pdf"
    assert "archivo" not in soporte  # solo se descarga por el endpoint autenticado
    descarga = api_admin.get(
        f"{COTIZACIONES}{uuid}/soportes-aprobacion/{soporte['uuid']}/descargar/"
    )
    assert descarga.status_code == 200
    assert b"".join(descarga.streaming_content) == PDF
    assert "attachment" in descarga["Content-Disposition"]

    r = api_admin.post(f"{COTIZACIONES}{uuid}/convertir-a-venta/", {}, format="json")
    assert r.status_code == 201, r.content
    assert Venta.objects.get(cotizacion_uuid=uuid).cliente_id == cliente.pk


def test_sin_documento_y_anexar_la_orden_despues(api_admin, perfil, cliente):
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    assert _aprobar(api_admin, uuid).status_code == 200
    assert not CotizacionSoporteAprobacion.objects.exists()

    url = f"{COTIZACIONES}{uuid}/soportes-aprobacion/"
    r = api_admin.post(
        url, {"tipo": "APROBACION_ESCRITA", "archivo": _pdf("carta.pdf")}, format="multipart"
    )
    assert r.status_code == 201, r.content
    assert len(api_admin.get(url).json()) == 1


def test_una_enviada_se_aprueba_y_no_dos_veces(api_admin, perfil, cliente):
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    Cotizacion.objects.filter(uuid=uuid).update(estado="ENVIADA")
    assert _aprobar(api_admin, uuid).status_code == 200
    r = _aprobar(api_admin, uuid, tipo="ORDEN_COMPRA", archivo=_pdf())
    assert r.status_code == 400, r.content
    assert not CotizacionSoporteAprobacion.objects.exists()


@pytest.mark.parametrize("estado", ["RECHAZADA", "ARCHIVADA"])
def test_rechazada_o_archivada_no_se_aprueba(api_admin, perfil, cliente, estado):
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    Cotizacion.objects.filter(uuid=uuid).update(estado=estado)
    assert _aprobar(api_admin, uuid).status_code == 400
    assert Cotizacion.objects.get(uuid=uuid).estado == estado


def test_sin_cliente_hay_que_elegirlo_y_debe_coincidir_con_el_tercero(
    api_admin,
    perfil,
    cliente,
):
    uuid = _crear(api_admin, perfil, tercero_nombre="Otro", tercero_documento="800999888")
    r = _aprobar(api_admin, uuid)
    assert r.status_code == 400 and "cliente" in r.content.decode(), r.content
    r = _aprobar(api_admin, uuid, cliente=str(cliente.uuid))
    assert r.status_code == 400 and "coincide" in r.content.decode(), r.content
    cot = Cotizacion.objects.get(uuid=uuid)
    assert cot.estado == "BORRADOR" and cot.cliente_id is None


def test_no_cambia_el_cliente_que_ya_tiene(api_admin, perfil, cliente):
    otro = Cliente.objects.create(
        razon_social="Otro SAS", numero_documento="800555444", tipo_documento="31"
    )
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    assert _aprobar(api_admin, uuid, cliente=str(otro.uuid)).status_code == 400
    assert Cotizacion.objects.get(uuid=uuid).cliente_id == cliente.pk


def test_fecha_obligatoria_y_no_futura(api_admin, perfil, cliente):
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    manana = (timezone.localdate() + datetime.timedelta(days=1)).isoformat()
    assert _aprobar(api_admin, uuid, fecha_aprobacion=manana).status_code == 400
    r = api_admin.post(f"{COTIZACIONES}{uuid}/aprobar-cliente/", {}, format="multipart")
    assert r.status_code == 400, r.content
    assert Cotizacion.objects.get(uuid=uuid).estado == "BORRADOR"


@pytest.mark.parametrize(
    "datos",
    [
        {"tipo": "ORDEN_COMPRA", "archivo": ("virus.exe", PDF)},
        {"tipo": "ORDEN_COMPRA", "archivo": ("falso.pdf", b"<html>no es un pdf</html>")},
        {"tipo": "ORDEN_COMPRA", "archivo": ("vacio.pdf", b"")},
        {"tipo": "ORDEN_COMPRA", "archivo": ("grande.pdf", PDF + b"0" * (10 * 1024 * 1024))},
        {"archivo": ("sin-tipo.pdf", PDF)},
    ],
)
def test_un_documento_invalido_no_aprueba(api_admin, perfil, cliente, datos):
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    datos = {**datos, "archivo": _pdf(*datos["archivo"])}
    r = _aprobar(api_admin, uuid, **datos)
    assert r.status_code == 400, r.content
    assert Cotizacion.objects.get(uuid=uuid).estado == "BORRADOR"
    assert not CotizacionSoporteAprobacion.objects.exists()


def test_cancela_la_solicitud_administrativa_pendiente(api_admin, perfil, cliente):
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    r = api_admin.post(f"{COTIZACIONES}{uuid}/solicitar-aprobacion/", {}, format="json")
    assert r.status_code == 200, r.content
    assert _aprobar(api_admin, uuid).status_code == 200
    assert not SolicitudAprobacion.objects.filter(
        objeto_uuid=uuid, estado=SolicitudAprobacion.Estado.PENDIENTE
    ).exists()


def test_solo_admin_y_solo_soportes_de_la_propia_cotizacion(
    api_admin,
    api_operador,
    perfil,
    cliente,
):
    uuid = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    assert _aprobar(api_operador, uuid).status_code == 403
    assert _aprobar(api_admin, uuid, tipo="ORDEN_COMPRA", archivo=_pdf()).status_code == 200
    soporte = CotizacionSoporteAprobacion.objects.get()
    ajena = _crear(api_admin, perfil, cliente=str(cliente.uuid))
    url = f"{COTIZACIONES}{ajena}/soportes-aprobacion/{soporte.uuid}/descargar/"
    assert api_admin.get(url).status_code == 404
    r = api_admin.post(
        f"{COTIZACIONES}{ajena}/soportes-aprobacion/",
        {"tipo": "ORDEN_COMPRA", "archivo": _pdf()},
        format="multipart",
    )
    assert r.status_code == 400, r.content  # sin aprobar no se anexa


def test_el_panel_muestra_el_formulario_y_luego_el_soporte(
    client, usuario_admin, api_admin, perfil, cliente
):
    uuid = _crear(api_admin, perfil)
    client.force_login(usuario_admin)
    panel = f"/ui/cotizaciones/partials/ver/{uuid}/"
    html = client.get(panel + "?aprobar=1").content.decode()
    assert 'data-cot-form="aprobar"' in html and cliente.razon_social in html

    assert (
        _aprobar(
            api_admin, uuid, cliente=str(cliente.uuid), tipo="ORDEN_COMPRA", archivo=_pdf()
        ).status_code
        == 200
    )
    html = client.get(panel).content.decode()
    assert 'data-cot-form="anexar"' in html and "OC-100.pdf" in html
    assert 'data-cot-accion="abrir-factura"' in html
