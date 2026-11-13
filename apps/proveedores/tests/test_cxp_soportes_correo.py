"""Entrega 4 del plan de CxP: comprobantes de pago saliente del correo (candidatos, confirmacion, PDF, adjunto)."""

import datetime as dt
import hashlib
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    SoportePagoCorreo,
    TransaccionBancaria,
)
from apps.empresa.models import MailInboxConfig
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor, SoportePagoProveedor
from apps.proveedores.services.cxp_mail_service import CxpMailService
from apps.proveedores.services.pagos_proveedor_service import PagoProveedorService

pytestmark = pytest.mark.django_db

API = "/api/v1/proveedores/cuentas-pagar/"
NIT = "900555222"
CONTENIDO = b"%PDF-1.4 comprobante de egreso de prueba"
SHA = hashlib.sha256(CONTENIDO).hexdigest()


def _proveedor(doc=NIT):
    return Proveedor.objects.create(
        razon_social=f"Proveedor Soporte {doc}", numero_documento=doc, tipo_documento="NIT"
    )


def _cuenta(proveedor, numero="SPE-1", total="1000000.00"):
    hoy = timezone.localdate()
    factura = Factura.objects.create(
        numero=numero,
        prefijo="SPE",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        fecha_emision=timezone.now() - dt.timedelta(days=20),
        emisor_nit=proveedor.numero_documento,
        emisor_razon_social=proveedor.razon_social,
        receptor_nit="800888099",
        receptor_razon_social="Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=numero,
        factura_uuid=factura.uuid,
        valor_total=Decimal(total),
        fecha_emision=hoy - dt.timedelta(days=20),
        fecha_vencimiento=hoy + dt.timedelta(days=10),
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
        "sentido": "SALIDA",
        "message_uid": 77,
    }
    datos.update(extra)
    return SoportePagoCorreo.objects.create(**datos)


def _confirmar(api, soporte, cuenta, valor="1000000", **extra):
    return api.post(
        f"{API}confirmar-soporte/",
        {
            "soporte_uuid": str(soporte.uuid),
            "aplicaciones": [{"cuenta_pagar_uuid": str(cuenta.uuid), "valor": valor}],
            "medio": "PSE",
            "referencia": f"R-{soporte.sha256[:10]}",
            **extra,
        },
        format="json",
    )


def test_candidatos_solo_salida_ordenados_y_sin_cambiar_la_factura(api_admin):
    c = _cuenta(_proveedor())
    bueno = _soporte()
    parcial = _soporte(
        sha="b" * 64, monto=Decimal("300000"), documento_tercero="", facturas_referidas="SPE-1"
    )
    _soporte(sha="c" * 64, documento_tercero="123", monto=Decimal("5"))  # ruido: sin senal fuerte
    _soporte(sha="d" * 64, sentido="ENTRADA")  # es un cobro
    _soporte(sha="f" * 64, sentido="")  # sentido desconocido: no se asume
    _soporte(sha="e" * 64, estado="IGNORADO")
    resp = api_admin.get(f"{API}{c.uuid}/soportes-candidatos/")
    assert resp.status_code == 200, resp.content
    filas = resp.json()
    assert [f["uuid"] for f in filas] == [str(bueno.uuid), str(parcial.uuid)]
    assert filas[0]["nivel"] == "ALTO" and filas[0]["razones"]
    c.refresh_from_db()
    assert c.valor_pagado == 0 and not PagoProveedor.objects.exists()


def test_un_soporte_con_movimiento_en_el_extracto_no_es_candidato(api_admin):
    c = _cuenta(_proveedor())
    cuenta = CuentaBancaria.objects.create(nombre="SOPCXP", banco="B", tipo="AHORROS", numero="S-1")
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=11, anio=2026, saldo_inicial=0, saldo_final=0
    )
    tx = TransaccionBancaria.objects.create(
        extracto=extracto, fecha=dt.date(2026, 11, 10), descripcion="X", valor=-1000000, saldo=0
    )
    _soporte(transaccion=tx)
    assert api_admin.get(f"{API}{c.uuid}/soportes-candidatos/").json() == []


def test_confirmar_deja_pago_correo_sin_respaldo_y_evidencia(api_admin):
    c = _cuenta(_proveedor())
    s = _soporte()
    resp = _confirmar(api_admin, s, c, medio="PSE")
    assert resp.status_code == 201, resp.content
    datos = resp.json()
    assert datos["fecha_efectiva_origen"] == "COMPROBANTE"
    assert datos["fecha_efectiva"] == str(s.fecha_pago)
    c.refresh_from_db()
    assert c.estado_pago == "PAGADA"
    pago = PagoProveedor.objects.get()
    assert pago.origen == "CORREO" and pago.soporte_correo_uuid == s.uuid
    assert pago.historico_sin_respaldo is True  # sin debito en el extracto todavia
    ev = SoportePagoProveedor.objects.get()
    assert ev.remitente == "notificaciones@banco.com" and ev.sha256 == SHA
    assert ev.monto_detectado == Decimal("1000000.00") and ev.confirmado_por is not None
    assert ev.valor_pagado == Decimal("1000000.00")


def test_sin_fecha_en_el_comprobante_se_usa_la_de_recepcion_del_correo(api_admin):
    c = _cuenta(_proveedor())
    s = _soporte(fecha_pago=None)
    resp = _confirmar(api_admin, s, c)
    assert resp.status_code == 201, resp.content
    assert resp.json()["fecha_efectiva_origen"] == "CORREO"


def test_la_fecha_indicada_por_el_usuario_manda(api_admin):
    c = _cuenta(_proveedor())
    s = _soporte()
    fecha = str(timezone.localdate() - dt.timedelta(days=6))
    resp = _confirmar(api_admin, s, c, fecha=fecha)
    assert resp.status_code == 201, resp.content
    assert resp.json()["fecha_efectiva_origen"] == "USUARIO"
    assert resp.json()["fecha_efectiva"] == fecha


def test_sin_ninguna_fecha_se_exige_indicarla(api_admin):
    c = _cuenta(_proveedor())
    s = _soporte(fecha_pago=None, recibido_en=None)
    resp = _confirmar(api_admin, s, c)
    assert 400 <= resp.status_code < 500 and "fecha" in resp.json()
    assert not PagoProveedor.objects.exists()


def test_un_mismo_soporte_no_genera_dos_pagos(api_admin):
    prov = _proveedor()
    c1 = _cuenta(prov, "SPE-A")
    c2 = _cuenta(prov, "SPE-B")
    s = _soporte()
    assert _confirmar(api_admin, s, c1).status_code == 201
    resp = _confirmar(api_admin, s, c2)
    assert 400 <= resp.status_code < 500
    assert PagoProveedor.objects.count() == 1


def test_un_soporte_ignorado_o_de_entrada_no_se_confirma(api_admin):
    c = _cuenta(_proveedor())
    assert _confirmar(api_admin, _soporte(estado="IGNORADO"), c).status_code in (400, 422)
    assert _confirmar(api_admin, _soporte(sha="b" * 64, sentido="ENTRADA"), c).status_code in (
        400,
        422,
    )
    assert _confirmar(api_admin, _soporte(sha="c" * 64, sentido=""), c).status_code in (400, 422)
    assert not PagoProveedor.objects.exists()


def test_con_movimiento_en_el_extracto_se_registra_desde_bancos(api_admin):
    c = _cuenta(_proveedor())
    cuenta = CuentaBancaria.objects.create(
        nombre="SOPCXP2", banco="B", tipo="AHORROS", numero="S-2"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=11, anio=2026, saldo_inicial=0, saldo_final=0
    )
    tx = TransaccionBancaria.objects.create(
        extracto=extracto, fecha=dt.date(2026, 11, 10), descripcion="X", valor=-1000000, saldo=0
    )
    resp = _confirmar(api_admin, _soporte(transaccion=tx), c)
    assert 400 <= resp.status_code < 500
    assert "registrar_desde_bancos" in resp.content.decode()
    assert not PagoProveedor.objects.exists()


def test_distribuye_un_soporte_entre_varias_facturas_del_mismo_proveedor(api_admin):
    prov = _proveedor()
    c1 = _cuenta(prov, "SPE-M1", "600000.00")
    c2 = _cuenta(prov, "SPE-M2", "400000.00")
    s = _soporte()
    resp = api_admin.post(
        f"{API}confirmar-soporte/",
        {
            "soporte_uuid": str(s.uuid),
            "aplicaciones": [
                {"cuenta_pagar_uuid": str(c1.uuid), "valor": "600000"},
                {"cuenta_pagar_uuid": str(c2.uuid), "valor": "400000"},
            ],
            "medio": "PSE",
            "referencia": "R-DIST",
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    pagos = PagoProveedor.objects.all()
    assert pagos.count() == 2 and len({p.grupo for p in pagos}) == 1
    assert SoportePagoProveedor.objects.count() == 1


def test_el_visor_no_ve_ni_confirma(api_visor):
    c = _cuenta(_proveedor())
    assert api_visor.get(f"{API}{c.uuid}/soportes-candidatos/").status_code == 403
    assert _confirmar(api_visor, _soporte(), c).status_code == 403


def test_reversar_un_pago_por_correo_libera_el_soporte(api_admin):
    c = _cuenta(_proveedor())
    s = _soporte()
    assert _confirmar(api_admin, s, c).status_code == 201
    pago = PagoProveedor.objects.get()
    assert api_admin.get(f"{API}{c.uuid}/soportes-candidatos/").json() == []  # ya usado
    PagoProveedorService.reversar_pago(pago_uuid=pago.uuid, motivo="comprobante equivocado")
    c.refresh_from_db()
    assert c.valor_pagado == 0
    assert [f["uuid"] for f in api_admin.get(f"{API}{c.uuid}/soportes-candidatos/").json()] == [
        str(s.uuid)
    ]


def test_pdf_del_soporte_y_enlace_en_el_historial(api_admin):
    c = _cuenta(_proveedor())
    s = _soporte(fecha_pago=None)
    _confirmar(api_admin, s, c, referencia="REF-PDF-1")
    grupo = PagoProveedor.objects.get().grupo
    resp = api_admin.get(f"{API}soportes-pago/{grupo}/pdf/")
    assert resp.status_code == 200 and resp["Content-Type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")
    historial = api_admin.get(f"{API}{c.uuid}/historial-pagos/").json()
    assert historial[0]["soporte_pdf"].endswith(f"{grupo}/pdf/")
    assert (
        api_admin.get(f"{API}soportes-pago/{'0' * 8}-0000-0000-0000-{'0' * 12}/pdf/").status_code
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


def _buzon():
    return MailInboxConfig.objects.create(
        nombre="Pagos", email_address="pagos@sintel.net.co", is_active=True
    )


def test_el_adjunto_original_se_guarda_si_su_huella_coincide(api_admin):
    buzon = _buzon()
    c = _cuenta(_proveedor())
    s = _soporte(buzon_uuid=buzon.uuid)
    ev = CxpMailService.confirmar(
        soporte_uuid=s.uuid,
        aplicaciones=[{"cuenta_pagar_uuid": c.uuid, "valor": "1000000"}],
        medio="PSE",
        referencia="R-DIR",
    )
    assert ev.adjunto_estado == "NO_DISPONIBLE"
    ev = CxpMailService.archivar_adjunto(ev, cliente_imap=_ImapFalso(CONTENIDO))
    assert ev.adjunto_estado == "GUARDADO" and ev.adjunto_original.read() == CONTENIDO
    resp = api_admin.get(f"{API}soportes-pago/{ev.grupo}/adjunto/")
    assert resp.status_code == 200 and b"".join(resp.streaming_content) == CONTENIDO


def test_un_adjunto_con_otra_huella_no_se_guarda_y_una_falla_no_deshace_el_pago(api_admin):
    class Roto(_ImapFalso):
        def connect(self, config):
            raise OSError("sin red")

    buzon = _buzon()
    prov = _proveedor()
    c = _cuenta(prov)
    ev = CxpMailService.confirmar(
        soporte_uuid=_soporte(buzon_uuid=buzon.uuid).uuid,
        aplicaciones=[{"cuenta_pagar_uuid": c.uuid, "valor": "1000000"}],
        medio="PSE",
        referencia="R-DIR2",
    )
    ev = CxpMailService.archivar_adjunto(ev, cliente_imap=_ImapFalso(b"otro contenido"))
    assert ev.adjunto_estado == "NO_DISPONIBLE" and not ev.adjunto_original
    assert api_admin.get(f"{API}soportes-pago/{ev.grupo}/adjunto/").status_code == 404
    c2 = _cuenta(prov, "SPE-R")
    ev2 = CxpMailService.confirmar(
        soporte_uuid=_soporte(sha="b" * 64, buzon_uuid=buzon.uuid).uuid,
        aplicaciones=[{"cuenta_pagar_uuid": c2.uuid, "valor": "1000000"}],
        medio="PSE",
        referencia="R-DIR3",
    )
    ev2 = CxpMailService.archivar_adjunto(ev2, cliente_imap=Roto(CONTENIDO))
    assert ev2.adjunto_estado == "NO_DISPONIBLE"
    c2.refresh_from_db()
    assert c2.estado_pago == "PAGADA"


def test_buscar_en_el_buzon_devuelve_resumen_y_candidatos(api_admin, monkeypatch):
    from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService

    _buzon()
    c = _cuenta(_proveedor())
    _soporte()
    llamado = {}

    def falso(desde, hasta, after_uid, buzon_uuid, cliente=None):
        llamado["desde"] = desde
        return {"revisados": 4, "nuevos": 0, "ya_registrados": 4, "has_more": False}

    monkeypatch.setattr(SoportesPagoCorreoService, "buscar_en_buzon", staticmethod(falso))
    resp = api_admin.post(f"{API}{c.uuid}/buscar-soportes/", {}, format="json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["revisados"] == 4 and len(resp.json()["candidatos"]) == 1
    assert llamado["desde"] == c.fecha_emision


def test_si_el_buzon_falla_responde_503(api_admin, monkeypatch):
    from apps.bancos.services.soportes_correo_service import SoportesPagoCorreoService

    c = _cuenta(_proveedor())

    def roto(*a, **k):
        raise OSError("sin red")

    monkeypatch.setattr(SoportesPagoCorreoService, "buscar_en_buzon", staticmethod(roto))
    resp = api_admin.post(f"{API}{c.uuid}/buscar-soportes/", {}, format="json")
    assert resp.status_code == 503


def test_bancos_no_aplica_un_debito_cuyo_pago_ya_entro_por_correo():
    """Guard de doble pago: un pago CORREO con el mismo valor y fecha bloquea la aplicacion bancaria."""
    from apps.bancos.services.guard_doble_pago import validar_aplicacion_bancaria_egreso

    c = _cuenta(_proveedor())
    s = _soporte()
    CxpMailService.confirmar(
        soporte_uuid=s.uuid,
        aplicaciones=[{"cuenta_pagar_uuid": c.uuid, "valor": "1000000"}],
        medio="PSE",
        referencia="R-DIR",
    )
    cuenta = CuentaBancaria.objects.create(
        nombre="SOPCXP3", banco="B", tipo="AHORROS", numero="S-3"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=11, anio=2026, saldo_inicial=0, saldo_final=0
    )
    tx = TransaccionBancaria.objects.create(
        extracto=extracto, fecha=s.fecha_pago, descripcion="X", valor=-1000000, saldo=0
    )
    with pytest.raises(ValidationError):
        validar_aplicacion_bancaria_egreso(
            tx, "FACTURA_COMPRA", c.factura_uuid, Decimal("1000000.00")
        )
