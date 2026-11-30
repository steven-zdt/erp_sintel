"""D-P2: el OPERADOR pide el pago a un proveedor y otro ADMIN lo aprueba en el Centro de Aprobaciones."""

import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services.business_service import ApprovalBusinessService
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import PagoProveedor, SolicitudPagoProveedor, SoportePagoProveedor
from apps.proveedores.tests.test_cxp_soportes_correo import (
    API,
    _confirmar,
    _cuenta,
    _proveedor,
    _soporte,
)

pytestmark = pytest.mark.django_db
TIPO = SolicitudAprobacion.TipoDocumento.PAGO_PROVEEDOR


def _pedir(api, cuenta, valor="400000.00", **extra):
    return api.post(
        f"{API}registrar-pago/",
        {
            "aplicaciones": [{"cuenta_pagar_uuid": str(cuenta.uuid), "valor": valor}],
            "medio": "PSE",
            "referencia": f"R-{uuid.uuid4().hex[:10]}",
            **extra,
        },
        format="json",
    )


def _aprobacion(solicitud):
    return SolicitudAprobacion.objects.get(tipo_documento=TIPO, objeto_uuid=solicitud.uuid)


def test_operador_pide_el_pago_y_no_mueve_nada(api_operador):
    c = _cuenta(_proveedor())
    r = _pedir(api_operador, c, medio="PSE", referencia="REF-DP2-1")
    assert r.status_code == 202, r.content
    assert r.json()["estado"] == "PENDIENTE"
    assert not PagoProveedor.objects.filter(cuenta_pagar=c).exists()
    c.refresh_from_db()
    assert c.saldo == Decimal("1000000.00")
    solicitud = SolicitudPagoProveedor.objects.get()
    ap = _aprobacion(solicitud)
    assert ap.estado == SolicitudAprobacion.Estado.PENDIENTE
    assert ap.snapshot_financiero["valor"] == "400000.00"


def test_la_validacion_del_ensayo_rechaza_lo_que_el_pago_real_rechazaria(api_operador):
    c = _cuenta(_proveedor())
    r = _pedir(api_operador, c, valor="2000000.00")  # excede el saldo
    assert r.status_code in (400, 422), r.content
    assert not SolicitudPagoProveedor.objects.exists()
    assert not SolicitudAprobacion.objects.filter(tipo_documento=TIPO).exists()


def test_admin_aprueba_y_el_pago_queda_con_ambos_responsables(
    api_operador, usuario_admin, usuario_operador
):
    c = _cuenta(_proveedor())
    assert _pedir(api_operador, c, medio="PSE", referencia="REF-DP2-2").status_code == 202
    solicitud = SolicitudPagoProveedor.objects.get()
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    ok, res, codigo = ApprovalBusinessService.aprobar(str(_aprobacion(solicitud).uuid), admin)
    assert ok and codigo == 200, res
    pago = PagoProveedor.objects.get(cuenta_pagar=c)
    assert pago.monto == Decimal("400000.00")
    assert pago.registrado_por == PerfilCRUDService.perfil_de(usuario_operador)
    assert pago.confirmado_por == admin
    solicitud.refresh_from_db()
    assert solicitud.estado == "APLICADA" and solicitud.grupo_resultante == pago.grupo
    c.refresh_from_db()
    assert c.saldo == Decimal("600000.00")


def test_si_el_saldo_cambio_la_aprobacion_se_bloquea(api_operador, api_admin, usuario_admin):
    c = _cuenta(_proveedor())
    assert _pedir(api_operador, c).status_code == 202
    solicitud = SolicitudPagoProveedor.objects.get()
    # otro pago (de un ADMIN) cambia el saldo mientras la solicitud espera
    assert _pedir(api_admin, c, valor="500000.00").status_code == 201
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    ok, res, codigo = ApprovalBusinessService.aprobar(str(_aprobacion(solicitud).uuid), admin)
    assert not ok and codigo == 409, res
    assert PagoProveedor.objects.filter(cuenta_pagar=c).count() == 1  # solo el del ADMIN
    solicitud.refresh_from_db()
    assert solicitud.estado == "PENDIENTE"


def test_no_se_duplica_una_solicitud_pendiente_de_la_misma_factura(api_operador):
    c = _cuenta(_proveedor())
    assert _pedir(api_operador, c).status_code == 202
    r = _pedir(api_operador, c, valor="100000.00")
    assert r.status_code in (400, 422), r.content
    assert SolicitudPagoProveedor.objects.count() == 1


def test_devolver_deja_la_solicitud_sin_pago(api_operador, usuario_admin):
    c = _cuenta(_proveedor())
    assert _pedir(api_operador, c).status_code == 202
    solicitud = SolicitudPagoProveedor.objects.get()
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    ok, _res, _codigo = ApprovalBusinessService.devolver_para_correccion(
        str(_aprobacion(solicitud).uuid), admin, "Falta el comprobante"
    )
    assert ok
    solicitud.refresh_from_db()
    assert solicitud.estado == "DEVUELTA" and solicitud.motivo == "Falta el comprobante"
    assert not PagoProveedor.objects.filter(cuenta_pagar=c).exists()


def test_el_solicitante_cancela_y_ajeno_no(api_operador, api_admin, api_visor):
    c = _cuenta(_proveedor())
    assert _pedir(api_operador, c).status_code == 202
    solicitud = SolicitudPagoProveedor.objects.get()
    url = f"{API}solicitudes-pago/{solicitud.uuid}/cancelar/"
    assert api_visor.post(url).status_code == 403
    assert api_operador.post(url).status_code == 200
    solicitud.refresh_from_db()
    assert solicitud.estado == "CANCELADA"
    assert _aprobacion(solicitud).estado == SolicitudAprobacion.Estado.CANCELADA
    assert api_operador.post(url).status_code in (400, 422)


def test_el_comprobante_queda_reservado_hasta_resolver(api_operador, api_admin, usuario_admin):
    c = _cuenta(_proveedor())
    s = _soporte()
    r = _confirmar(api_operador, s, c, valor="1000000.00", medio="PSE")
    assert r.status_code == 202, r.content
    assert not SoportePagoProveedor.objects.exists()
    # reservado: ya no es candidato ni se usa en otra solicitud/pago
    assert api_admin.get(f"{API}{c.uuid}/soportes-candidatos/").json() == []
    c2 = _cuenta(_proveedor("900555333"), numero="SPE-2")
    assert _confirmar(api_admin, s, c2).status_code in (400, 422)
    # al aprobar se aplica con el comprobante (la solicitud no se bloquea a si misma)
    solicitud = SolicitudPagoProveedor.objects.get()
    admin = PerfilCRUDService.perfil_de(usuario_admin)
    ok, res, _codigo = ApprovalBusinessService.aprobar(str(_aprobacion(solicitud).uuid), admin)
    assert ok, res
    evidencia = SoportePagoProveedor.objects.get()
    assert evidencia.soporte_correo_uuid == s.uuid and evidencia.confirmado_por == admin
    pago = PagoProveedor.objects.get(cuenta_pagar=c)
    assert pago.origen == "CORREO" and pago.soporte_correo_uuid == s.uuid


def test_cancelar_libera_el_comprobante(api_operador, api_admin):
    c = _cuenta(_proveedor())
    s = _soporte()
    assert _confirmar(api_operador, s, c, valor="1000000.00").status_code == 202
    solicitud = SolicitudPagoProveedor.objects.get()
    assert api_operador.post(f"{API}solicitudes-pago/{solicitud.uuid}/cancelar/").status_code == 200
    assert [f["uuid"] for f in api_admin.get(f"{API}{c.uuid}/soportes-candidatos/").json()] == [
        str(s.uuid)
    ]


def test_un_admin_aplica_directo_sin_aprobacion(api_admin):
    c = _cuenta(_proveedor())
    assert _pedir(api_admin, c).status_code == 201
    assert not SolicitudPagoProveedor.objects.exists()
    assert not SolicitudAprobacion.objects.filter(tipo_documento=TIPO).exists()


def test_operador_no_aplica_un_debito_a_factura_de_compra_desde_bancos(api_operador, api_admin):
    """La puerta trasera: aplicar el debito del extracto a una factura de compra paga al proveedor."""
    from datetime import date

    from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria

    c = _cuenta(_proveedor())
    cuenta = CuentaBancaria.objects.create(
        nombre="Guardia", banco="DAVIVIENDA", tipo="AHORROS", numero="GP-0001"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta, mes=3, anio=2026, saldo_inicial=0, saldo_final=0
    )
    tx = TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=date(2026, 3, 20),
        descripcion="TRANSFERENCIA VIRTUAL",
        valor=Decimal("-400000"),
        saldo=Decimal("0"),
    )
    base = f"/api/v1/bancos/transacciones/{tx.uuid}"
    cuerpo = {
        "tipo_referencia": "FACTURA_COMPRA",
        "referencia_uuid": str(c.factura_uuid),
        "monto_aplicado": "400000.00",
    }
    r = api_operador.post(f"{base}/aplicaciones/", cuerpo, format="json")
    assert r.status_code == 403 and r.json()["error"] == "pago_proveedor_requiere_admin"
    asignar = {
        "tercero": {"tipo": "PROVEEDOR", "uuid": str(c.proveedor.uuid)},
        "asignaciones": [{"factura_uuid": str(c.factura_uuid), "monto": "400000.00"}],
    }
    r = api_operador.post(f"{base}/asignar-pago/", asignar, format="json")
    assert r.status_code == 403 and r.json()["error"] == "pago_proveedor_requiere_admin"
    assert not PagoProveedor.objects.filter(cuenta_pagar=c).exists()


def _debito(valor="-400000"):
    from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria

    cuenta = CuentaBancaria.objects.create(
        nombre="Guardia", banco="DAVIVIENDA", tipo="AHORROS", numero="GP-0002"
    )
    extracto = ExtractoBancario.objects.create(
        cuenta=cuenta,
        mes=timezone.localdate().month,
        anio=timezone.localdate().year,
        saldo_inicial=0,
        saldo_final=0,
    )
    return TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=timezone.localdate(),
        descripcion="TRANSFERENCIA VIRTUAL",
        valor=Decimal(valor),
        saldo=Decimal("0"),
    )


def test_operador_no_edita_ni_quita_la_aplicacion_a_una_compra(api_operador, api_admin):
    """H13-6: cambiar o quitar el pago ya aplicado tambien es de ADMIN."""
    c = _cuenta(_proveedor())
    tx = _debito("-900000")
    r = api_admin.post(
        f"/api/v1/bancos/transacciones/{tx.uuid}/aplicaciones/",
        {
            "tipo_referencia": "FACTURA_COMPRA",
            "referencia_uuid": str(c.factura_uuid),
            "monto_aplicado": "400000.00",
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    url = f"/api/v1/bancos/aplicaciones/{r.json()['uuid']}/"
    for cambio in (
        {"monto_aplicado": "900000.00"},
        {"monto_aplicado": "100000.00"},
        {"tipo_referencia": "OTRO"},
    ):
        r = api_operador.patch(url, cambio, format="json")
        assert r.status_code == 403 and r.json()["error"] == "pago_proveedor_requiere_admin", cambio
    r = api_operador.delete(url)
    assert r.status_code == 403 and r.json()["error"] == "pago_proveedor_requiere_admin"
    c.refresh_from_db()
    assert c.valor_pagado == Decimal("400000.00")

    assert api_admin.patch(url, {"monto_aplicado": "500000.00"}, format="json").status_code == 200
    assert api_admin.delete(url).status_code == 204
    c.refresh_from_db()
    assert c.valor_pagado == 0


def test_operador_no_paga_ni_reversa_una_compra_conciliando(api_operador, api_admin):
    """H13-6: conciliar el debito contra la factura de compra tambien la paga (y des-conciliar la reversa)."""
    c = _cuenta(_proveedor())
    tx = _debito()
    url = f"/api/v1/bancos/transacciones/{tx.uuid}/conciliar/"
    cuerpo = {"factura_uuid": str(c.factura_uuid)}
    r = api_operador.patch(url, cuerpo, format="json")
    assert r.status_code == 403 and r.json()["error"] == "pago_proveedor_requiere_admin"
    c.refresh_from_db()
    tx.refresh_from_db()
    assert c.valor_pagado == 0 and not tx.conciliado and tx.factura_uuid is None

    assert api_admin.patch(url, cuerpo, format="json").status_code == 200
    c.refresh_from_db()
    assert c.valor_pagado == Decimal("400000.00")
    # Las notas no mueven el pago: el OPERADOR las edita
    r = api_operador.patch(url, {"notas_conciliacion": "revisado"}, format="json")
    assert r.status_code == 200, r.content
    for cambio in ({"conciliado": False}, {"factura_uuid": None}):
        r = api_operador.patch(url, cambio, format="json")
        assert r.status_code == 403, (cambio, r.content)
    c.refresh_from_db()
    assert c.valor_pagado == Decimal("400000.00")
