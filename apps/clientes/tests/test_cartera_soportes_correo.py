"""Plan de Cartera, Fase 5: comprobantes de pago del correo (candidatos, confirmacion, PDF, adjunto)."""

import datetime as dt
import hashlib
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.bancos.models import SoportePagoCorreo
from apps.clientes.models import Cartera, Cliente, PagoCliente, SoportePagoCartera
from apps.clientes.services.cartera_mail_service import CarteraMailService
from apps.empresa.models import MailInboxConfig
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db

API = "/api/v1/clientes/cartera/"
NIT = "900555111"
CONTENIDO = b"%PDF-1.4 comprobante de prueba"
SHA = hashlib.sha256(CONTENIDO).hexdigest()


def _cliente(doc=NIT):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=doc,
        razon_social=f"Cliente Soporte {doc}",
        regimen_tributario="ORDINARIO",
        activo=True,
    )


def _factura(cliente, numero="SOP-1", total="1000000.00"):
    return Factura.objects.create(
        numero=numero,
        prefijo="SOP",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision=timezone.now() - dt.timedelta(days=20),
        payment_due_date=timezone.localdate() + dt.timedelta(days=10),
        emisor_nit="900777012",
        emisor_razon_social="Emisor",
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _soporte(sha=SHA, **extra):
    datos = {
        "sha256": sha,
        "clase": "COMPROBANTE_PAGO",
        "remitente": "notificaciones@banco.com",
        "asunto": "Comprobante de transferencia",
        "recibido_en": timezone.now() - dt.timedelta(days=3),
        "nombre_adjunto": "comprobante.pdf",
        "monto": Decimal("1000000.00"),
        "fecha_pago": timezone.localdate() - dt.timedelta(days=4),
        "documento_tercero": NIT,
        "sentido": "ENTRADA",
        "message_uid": 77,
    }
    datos.update(extra)
    return SoportePagoCorreo.objects.create(**datos)


def _confirmar(api, soporte, factura, valor="1000000", **extra):
    return api.post(
        f"{API}confirmar-soporte/",
        {
            "soporte_uuid": str(soporte.uuid),
            "aplicaciones": [{"cartera_uuid": str(factura.uuid), "valor": valor}],
            **extra,
        },
        format="json",
    )


def test_candidatos_ordenados_y_sin_cambiar_la_factura(api_operador):
    cliente = _cliente()
    f = _factura(cliente)
    bueno = _soporte()
    parcial = _soporte(
        sha="b" * 64, monto=Decimal("300000"), documento_tercero="", facturas_referidas="SOP-1"
    )
    _soporte(sha="c" * 64, documento_tercero="123", monto=Decimal("5"))  # ruido: 0 puntos
    _soporte(sha="d" * 64, sentido="SALIDA")  # pago saliente
    _soporte(sha="e" * 64, estado="IGNORADO")
    resp = api_operador.get(f"{API}{f.uuid}/soportes-candidatos/")
    assert resp.status_code == 200, resp.content
    filas = resp.json()
    assert [c["uuid"] for c in filas] == [str(bueno.uuid), str(parcial.uuid)]
    assert filas[0]["nivel"] == "ALTO" and filas[0]["razones"]
    f.refresh_from_db()
    assert f.estado_pago == "NO_PAGADA" and not PagoCliente.objects.exists()


def test_confirmar_usa_la_fecha_del_comprobante_y_deja_evidencia(api_operador):
    f = _factura(_cliente())
    s = _soporte()
    resp = _confirmar(api_operador, s, f, medio="TRANSFERENCIA")
    assert resp.status_code == 201, resp.content
    datos = resp.json()
    assert datos["fecha_efectiva_origen"] == "COMPROBANTE"
    assert datos["fecha_efectiva"] == str(s.fecha_pago)
    f.refresh_from_db()
    assert f.estado_pago == "PAGADA"
    pago = PagoCliente.objects.get()
    assert pago.origen == "CORREO" and pago.soporte_correo_uuid == s.uuid
    ev = SoportePagoCartera.objects.get()
    assert ev.remitente == "notificaciones@banco.com" and ev.sha256 == SHA
    assert ev.monto_detectado == Decimal("1000000.00") and ev.confirmado_por is not None


def test_sin_fecha_en_el_comprobante_se_usa_la_de_recepcion_del_correo(api_operador):
    f = _factura(_cliente())
    recibido = timezone.now() - dt.timedelta(days=5)
    s = _soporte(fecha_pago=None, recibido_en=recibido)
    resp = _confirmar(api_operador, s, f)
    assert resp.status_code == 201, resp.content
    assert resp.json()["fecha_efectiva_origen"] == "CORREO"
    assert PagoCliente.objects.get().fecha == timezone.localtime(recibido).date()


def test_la_fecha_indicada_por_el_usuario_manda(api_operador):
    f = _factura(_cliente())
    s = _soporte()
    fecha = str(timezone.localdate() - dt.timedelta(days=9))
    resp = _confirmar(api_operador, s, f, fecha=fecha)
    assert resp.json()["fecha_efectiva_origen"] == "USUARIO"
    assert PagoCliente.objects.get().fecha == dt.date.fromisoformat(fecha)


def test_sin_ninguna_fecha_se_exige_indicarla(api_operador):
    f = _factura(_cliente())
    s = _soporte(fecha_pago=None, recibido_en=None)
    resp = _confirmar(api_operador, s, f)
    assert resp.status_code == 400 and "fecha" in str(resp.json())
    assert not PagoCliente.objects.exists()


def test_un_mismo_soporte_no_genera_dos_pagos(api_operador):
    cliente = _cliente()
    f1, f2 = _factura(cliente, "SOP-1"), _factura(cliente, "SOP-2")
    s = _soporte()
    assert _confirmar(api_operador, s, f1).status_code == 201
    assert _confirmar(api_operador, s, f2).status_code == 400
    assert PagoCliente.objects.count() == 1
    # Ya usado: deja de ser candidato.
    assert api_operador.get(f"{API}{f2.uuid}/soportes-candidatos/").json() == []


def test_un_soporte_ignorado_o_saliente_no_se_confirma(api_operador):
    f = _factura(_cliente())
    assert _confirmar(api_operador, _soporte(estado="IGNORADO"), f).status_code == 400
    assert _confirmar(api_operador, _soporte(sha="f" * 64, sentido="SALIDA"), f).status_code == 400
    assert not PagoCliente.objects.exists()


def test_distribuye_un_soporte_entre_varias_facturas(api_operador):
    cliente = _cliente()
    f1, f2 = _factura(cliente, "SOP-1", "600000.00"), _factura(cliente, "SOP-2", "400000.00")
    s = _soporte()
    resp = api_operador.post(
        f"{API}confirmar-soporte/",
        {
            "soporte_uuid": str(s.uuid),
            "aplicaciones": [
                {"cartera_uuid": str(f1.uuid), "valor": "600000"},
                {"cartera_uuid": str(f2.uuid), "valor": "400000"},
            ],
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    assert PagoCliente.objects.values("grupo").distinct().count() == 1
    assert SoportePagoCartera.objects.count() == 1


def test_el_visor_no_ve_ni_confirma(api_visor):
    f = _factura(_cliente())
    assert api_visor.get(f"{API}{f.uuid}/soportes-candidatos/").status_code == 403
    assert _confirmar(api_visor, _soporte(), f).status_code == 403


def test_pdf_del_soporte_distingue_extraido_de_confirmado(api_operador, api_admin):
    f = _factura(_cliente())
    s = _soporte(fecha_pago=None)
    _confirmar(api_operador, s, f, referencia="REF-PDF-1")
    grupo = PagoCliente.objects.get().grupo
    resp = api_operador.get(f"{API}soportes-pago/{grupo}/pdf/")
    assert resp.status_code == 200 and resp["Content-Type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")
    # El historial indica donde esta el PDF del pago.
    historial = api_operador.get(f"{API}{f.uuid}/historial-pagos/").json()
    assert historial[0]["soporte_pdf"].endswith(f"{grupo}/pdf/")
    # La lista de Cartera ofrece «Ver soporte de pago» en esa fila (y solo en las que tienen soporte).
    fila = api_operador.get(f"/api/v1/clientes/cartera/?search={f.numero}").json()["results"][0]
    assert fila["soporte_pdf"].endswith(f"{grupo}/pdf/")
    assert (
        api_operador.get(f"{API}soportes-pago/{'0' * 8}-0000-0000-0000-{'0' * 12}/pdf/").status_code
        == 400
    )


class _ImapFalso:
    def __init__(self, contenido):
        self.contenido = contenido

    def connect(self, config):
        pass

    def disconnect(self):
        pass

    def fetch_messages_by_uid_list(self, uids):
        return [{"uid": uids[0], "id": str(uids[0])}]

    def get_attachments(self, mensaje):
        return [{"filename": "comprobante.pdf", "content": self.contenido}]


def test_el_adjunto_original_se_guarda_si_su_huella_coincide(api_operador):
    buzon = MailInboxConfig.objects.create(
        nombre="Pagos", email_address="pagos@sintel.net.co", is_active=True
    )
    f = _factura(_cliente())
    s = _soporte(buzon_uuid=buzon.uuid)
    ev = CarteraMailService.confirmar(
        soporte_uuid=s.uuid,
        aplicaciones=[{"cartera_uuid": f.uuid, "valor": "1000000"}],
    )
    assert ev.adjunto_estado == "NO_DISPONIBLE"
    ev = CarteraMailService.archivar_adjunto(ev, cliente_imap=_ImapFalso(CONTENIDO))
    assert ev.adjunto_estado == "GUARDADO" and ev.adjunto_original.read() == CONTENIDO
    resp = api_operador.get(f"{API}soportes-pago/{ev.grupo}/adjunto/")
    assert resp.status_code == 200 and b"".join(resp.streaming_content) == CONTENIDO


def test_un_adjunto_con_otra_huella_no_se_guarda(api_operador):
    buzon = MailInboxConfig.objects.create(
        nombre="Pagos", email_address="pagos@sintel.net.co", is_active=True
    )
    f = _factura(_cliente())
    s = _soporte(buzon_uuid=buzon.uuid)
    ev = CarteraMailService.confirmar(
        soporte_uuid=s.uuid, aplicaciones=[{"cartera_uuid": f.uuid, "valor": "1000000"}]
    )
    ev = CarteraMailService.archivar_adjunto(ev, cliente_imap=_ImapFalso(b"otro contenido"))
    assert ev.adjunto_estado == "NO_DISPONIBLE" and not ev.adjunto_original
    assert api_operador.get(f"{API}soportes-pago/{ev.grupo}/adjunto/").status_code == 404


def test_una_falla_del_buzon_no_deshace_el_pago(api_operador):
    class Roto(_ImapFalso):
        def connect(self, config):
            raise OSError("sin red")

    buzon = MailInboxConfig.objects.create(
        nombre="Pagos", email_address="pagos@sintel.net.co", is_active=True
    )
    f = _factura(_cliente())
    s = _soporte(buzon_uuid=buzon.uuid)
    ev = CarteraMailService.confirmar(
        soporte_uuid=s.uuid, aplicaciones=[{"cartera_uuid": f.uuid, "valor": "1000000"}]
    )
    ev = CarteraMailService.archivar_adjunto(ev, cliente_imap=Roto(CONTENIDO))
    assert ev.adjunto_estado == "NO_DISPONIBLE"
    f.refresh_from_db()
    assert f.estado_pago == "PAGADA"


def test_buscar_en_el_buzon_devuelve_resumen_y_candidatos(api_operador, monkeypatch):
    from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService

    MailInboxConfig.objects.create(
        nombre="Pagos", email_address="pagos@sintel.net.co", is_active=True
    )
    f = _factura(_cliente())
    _soporte()
    llamado = {}

    def falso(desde, hasta, after_uid, buzon_uuid, cliente=None):
        llamado["desde"] = desde
        return {"revisados": 4, "nuevos": 0, "ya_registrados": 4, "has_more": False}

    monkeypatch.setattr(SoportesPagoCorreoService, "buscar_en_buzon", staticmethod(falso))
    resp = api_operador.post(f"{API}{f.uuid}/buscar-soportes/", {}, format="json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["revisados"] == 4 and len(resp.json()["candidatos"]) == 1
    assert llamado["desde"] == Cartera.objects.get(factura_uuid=f.uuid).fecha_emision


def test_si_el_buzon_falla_responde_503(api_operador, monkeypatch):
    from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService

    f = _factura(_cliente())

    def roto(*a, **k):
        raise OSError("sin red")

    monkeypatch.setattr(SoportesPagoCorreoService, "buscar_en_buzon", staticmethod(roto))
    resp = api_operador.post(f"{API}{f.uuid}/buscar-soportes/", {}, format="json")
    assert resp.status_code == 503
