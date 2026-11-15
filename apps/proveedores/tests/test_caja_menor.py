"""D-P7: Caja Menor. OPERADOR registra, ADMIN aprueba/repone/arquea; saldo trasladado; tope configurable."""

import datetime as dt
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import (
    CuentasPagar,
    EgresoCajaMenor,
    FondoCajaMenor,
    PagoProveedor,
    Proveedor,
)

pytestmark = pytest.mark.django_db
BASE = "/api/v1/proveedores/caja-menor"


def _mes(delta=0) -> dt.date:
    hoy = timezone.localdate().replace(day=1)
    mes = hoy.month - 1 - delta
    return dt.date(hoy.year + mes // 12, mes % 12 + 1, 1)


def _abrir(api, monto="500000", **extra):
    return api.post(
        f"{BASE}/fondos/",
        {"periodo": str(timezone.localdate()), "monto_asignado": monto, **extra},
        format="json",
    )


def _egreso(api, fondo, valor="50000", **extra):
    return api.post(
        f"{BASE}/fondos/{fondo}/egresos/",
        {
            "fecha": str(timezone.localdate()),
            "valor": valor,
            "beneficiario": "Papeleria Central",
            "concepto": "Resmas de papel",
            "soporte_tipo": "FACTURA",
            "soporte_referencia": "FE-123",
            **extra,
        },
        format="json",
    )


def _cuenta(saldo="80000.00", fecha=None):
    prov = Proveedor.objects.create(
        razon_social="Proveedor CM", numero_documento="900777111", tipo_documento="NIT"
    )
    f = Factura.objects.create(
        numero="CM-1",
        prefijo="CM",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        fecha_emision=timezone.now(),
        emisor_nit=prov.numero_documento,
        emisor_razon_social=prov.razon_social,
        receptor_nit="800888099",
        receptor_razon_social="Receptor",
        subtotal=Decimal(saldo),
        impuestos=Decimal("0.00"),
        total=Decimal(saldo),
    )
    hoy = timezone.localdate()
    return CuentasPagar.objects.create(
        proveedor=prov,
        numero_factura=f.numero,
        factura_uuid=f.uuid,
        valor_total=f.total,
        fecha_emision=fecha or hoy,
        fecha_vencimiento=hoy + dt.timedelta(days=30),
    )


class TestFondo:
    def test_solo_un_admin_abre_y_el_monto_es_obligatorio_y_positivo(self, api_admin, api_operador):
        assert _abrir(api_operador).status_code == 403
        assert _abrir(api_admin, monto="0").status_code in (400, 422)
        assert api_admin.post(
            f"{BASE}/fondos/", {"periodo": str(timezone.localdate())}, format="json"
        ).status_code in (400, 422)
        r = _abrir(api_admin, monto="500000", tope_egreso="100000")
        assert r.status_code == 201, r.content
        assert r.json()["resumen"]["disponible"] == "500000.00"
        assert _abrir(api_admin).status_code in (400, 422)  # ya existe el del mes

    def test_no_abre_un_mes_futuro(self, api_admin):
        r = api_admin.post(
            f"{BASE}/fondos/",
            {"periodo": str(_mes(-1)), "monto_asignado": "1000"},
            format="json",
        )
        assert r.status_code in (400, 422)

    def test_visor_no_ve_la_caja(self, api_visor):
        assert api_visor.get(f"{BASE}/fondos/").status_code == 403

    def test_custodios_solo_para_admin(self, api_admin, api_operador, api_visor):
        r = api_admin.get(f"{BASE}/fondos/custodios/")
        assert r.status_code == 200, r.content
        assert all({"uuid", "nombre", "rol"} <= set(c) for c in r.json())
        assert api_operador.get(f"{BASE}/fondos/custodios/").status_code == 403
        assert api_visor.get(f"{BASE}/fondos/custodios/").status_code == 403


class TestEgresos:
    def test_operador_registra_pendiente_y_otro_admin_aprueba(
        self, api_admin, api_operador, usuario_operador
    ):
        fondo = _abrir(
            api_admin, custodio_uuid=str(PerfilCRUDService.perfil_de(usuario_operador).uuid)
        )
        uuid = fondo.json()["uuid"]
        r = _egreso(api_operador, uuid)
        assert r.status_code == 201, r.content
        assert r.json()["estado"] == "PENDIENTE"
        det = api_admin.get(f"{BASE}/fondos/{uuid}/").json()
        assert det["resumen"]["disponible"] == "500000.00"  # pendiente no gasta
        assert det["resumen"]["egresos_pendientes"] == "50000.00"
        e = r.json()["uuid"]
        assert api_operador.post(f"{BASE}/egresos/{e}/aprobar/").status_code == 403
        ok = api_admin.post(f"{BASE}/egresos/{e}/aprobar/")
        assert ok.status_code == 200 and ok.json()["estado"] == "APROBADO"
        det = api_admin.get(f"{BASE}/fondos/{uuid}/").json()
        assert det["resumen"]["disponible"] == "450000.00"

    def test_un_operador_ajeno_al_fondo_no_registra(self, api_admin, api_operador):
        uuid = _abrir(api_admin).json()["uuid"]  # el custodio es el ADMIN
        assert _egreso(api_operador, uuid).status_code == 403

    def test_admin_registra_y_nace_aprobado_pero_no_aprueba_lo_de_otro_dos_veces(self, api_admin):
        uuid = _abrir(api_admin).json()["uuid"]
        r = _egreso(api_admin, uuid)
        assert r.status_code == 201 and r.json()["estado"] == "APROBADO"
        assert api_admin.post(f"{BASE}/egresos/{r.json()['uuid']}/aprobar/").status_code in (
            400,
            422,
        )

    def test_validaciones_del_egreso(self, api_admin):
        uuid = _abrir(api_admin, monto="100000", tope_egreso="60000").json()["uuid"]
        assert _egreso(api_admin, uuid, valor="70000").status_code in (400, 422)  # tope
        assert _egreso(api_admin, uuid, valor="0").status_code in (400, 422)
        assert _egreso(api_admin, uuid, soporte_referencia=" ").status_code in (400, 422)
        assert _egreso(api_admin, uuid, beneficiario=" ").status_code in (400, 422)
        manana = str(timezone.localdate() + dt.timedelta(days=1))
        assert _egreso(api_admin, uuid, fecha=manana).status_code in (400, 422)
        assert _egreso(api_admin, uuid, valor="60000").status_code == 201
        # el saldo (100000 - 60000 = 40000) no alcanza para otro de 50000
        assert _egreso(api_admin, uuid, valor="50000").status_code in (400, 422)

    def test_rechazar_exige_motivo_y_anular_libera_el_saldo(
        self, api_admin, api_operador, usuario_operador
    ):
        uuid = _abrir(
            api_admin, custodio_uuid=str(PerfilCRUDService.perfil_de(usuario_operador).uuid)
        ).json()["uuid"]
        e = _egreso(api_operador, uuid).json()["uuid"]
        assert api_admin.post(f"{BASE}/egresos/{e}/rechazar/", {}, format="json").status_code in (
            400,
            422,
        )
        r = api_admin.post(
            f"{BASE}/egresos/{e}/rechazar/", {"motivo": "Sin soporte"}, format="json"
        )
        assert r.status_code == 200 and r.json()["estado"] == "RECHAZADO"
        e2 = _egreso(api_admin, uuid).json()["uuid"]
        assert (
            api_admin.post(
                f"{BASE}/egresos/{e2}/anular/", {"motivo": "x"}, format="json"
            ).status_code
            == 200
        )
        det = api_admin.get(f"{BASE}/fondos/{uuid}/").json()
        assert det["resumen"]["disponible"] == "500000.00"


class TestPagoDeObligaciones:
    def test_el_egreso_que_paga_una_cxp_deja_un_pago_caja_menor_sin_asiento(self, api_admin):
        c = _cuenta()
        uuid = _abrir(api_admin).json()["uuid"]
        r = _egreso(api_admin, uuid, valor="30000", cuenta_pagar_uuid=str(c.uuid))
        assert r.status_code == 201, r.content
        pago = PagoProveedor.objects.get(cuenta_pagar=c)
        assert (
            pago.origen == "CAJA_MENOR" and pago.medio == "EFECTIVO" and pago.contabilizar is False
        )
        assert pago.monto == Decimal("30000.00")
        c.refresh_from_db()
        assert c.saldo == Decimal("50000.00")
        # anular el egreso reversa el pago
        e = r.json()["uuid"]
        assert (
            api_admin.post(
                f"{BASE}/egresos/{e}/anular/", {"motivo": "error"}, format="json"
            ).status_code
            == 200
        )
        c.refresh_from_db()
        assert c.saldo == Decimal("80000.00")

    def test_no_paga_mas_que_el_saldo_ni_una_compra_de_2025(self, api_admin):
        c = _cuenta()
        uuid = _abrir(api_admin).json()["uuid"]
        assert _egreso(
            api_admin, uuid, valor="90000", cuenta_pagar_uuid=str(c.uuid)
        ).status_code in (
            400,
            422,
        )
        c.fecha_emision = dt.date(2025, 6, 1)
        c.save(update_fields=["fecha_emision"])
        assert _egreso(
            api_admin, uuid, valor="1000", cuenta_pagar_uuid=str(c.uuid)
        ).status_code in (
            400,
            422,
        )
        assert not PagoProveedor.objects.exists()


class TestReposicionYCierre:
    def test_solo_se_repone_lo_aprobado_y_no_repuesto(self, api_admin):
        uuid = _abrir(api_admin).json()["uuid"]
        _egreso(api_admin, uuid, valor="100000")
        url = f"{BASE}/fondos/{uuid}/reposiciones/"
        assert api_admin.post(url, {"valor": "150000"}, format="json").status_code in (400, 422)
        assert api_admin.post(url, {"valor": "60000"}, format="json").status_code == 201
        det = api_admin.get(f"{BASE}/fondos/{uuid}/").json()
        assert det["resumen"]["por_reponer"] == "40000.00"
        assert det["resumen"]["disponible"] == "460000.00"

    def test_cierre_con_arqueo_y_traslado_del_sobrante(self, api_admin, usuario_admin):
        uuid = _abrir(api_admin, monto="500000").json()["uuid"]
        _egreso(api_admin, uuid, valor="120000")
        url = f"{BASE}/fondos/{uuid}/cerrar/"
        # esperado 380000: una diferencia sin explicacion se rechaza
        assert api_admin.post(url, {"efectivo_contado": "370000"}, format="json").status_code in (
            400,
            422,
        )
        r = api_admin.post(
            url,
            {"efectivo_contado": "370000", "explicacion": "Faltaron 10000 de vueltas"},
            format="json",
        )
        assert r.status_code == 200, r.content
        assert r.json()["estado"] == "CERRADO" and r.json()["diferencia"] == "-10000.00"
        assert _egreso(api_admin, uuid).status_code in (400, 422)  # cerrado
        # el mes siguiente parte del efectivo contado (el sobrante se traslada)
        f = FondoCajaMenor.objects.get(uuid=uuid)
        f.periodo = _mes(1)
        f.save(update_fields=["periodo"])
        nuevo = _abrir(api_admin, monto="500000")
        assert nuevo.status_code == 201, nuevo.content
        assert nuevo.json()["saldo_inicial"] == "370000.00"
        assert nuevo.json()["resumen"]["entrega_inicial"] == "130000.00"

    def test_no_abre_el_siguiente_con_el_anterior_abierto_ni_con_sobrante_mayor(self, api_admin):
        uuid = _abrir(api_admin).json()["uuid"]
        f = FondoCajaMenor.objects.get(uuid=uuid)
        f.periodo = _mes(1)
        f.save(update_fields=["periodo"])
        assert _abrir(api_admin).status_code in (400, 422)  # el anterior sigue abierto
        api_admin.post(
            f"{BASE}/fondos/{uuid}/cerrar/", {"efectivo_contado": "500000"}, format="json"
        )
        assert _abrir(api_admin, monto="100000").status_code in (400, 422)  # sobrante > monto

    def test_no_cierra_con_egresos_pendientes(self, api_admin, api_operador, usuario_operador):
        uuid = _abrir(
            api_admin, custodio_uuid=str(PerfilCRUDService.perfil_de(usuario_operador).uuid)
        ).json()["uuid"]
        _egreso(api_operador, uuid)
        assert api_admin.post(
            f"{BASE}/fondos/{uuid}/cerrar/", {"efectivo_contado": "500000"}, format="json"
        ).status_code in (400, 422)
        assert EgresoCajaMenor.objects.filter(estado="PENDIENTE").count() == 1
