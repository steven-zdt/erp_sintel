"""
Regresiones del Lote 1 de plan_accion_logicanegocio.md (Contabilidad por API):

- C-01: un PATCH que lleva el asiento a APROBADO exige la misma partida doble que `aprobar/`.
- C-02: los movimientos de un asiento APROBADO no se crean, editan ni borran; los de un
  BORRADOR recalculan los totales del asiento.
- C-03: sin reversos (decision del usuario 2026-11-27): un ADMIN elimina un asiento en cualquier estado.
- C-04: cerrar un periodo por PATCH pasa por el checklist de `cerrar/` y registra quien cerro.
- C-05: un periodo CERRADO solo admite cambiar sus observaciones.
- El detalle del periodo no falla cuando ya tiene `cerrado_por` (Perfil sin get_full_name).
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)

ASIENTOS = "/api/v1/contabilidad/asientos-contables/"
MOVIMIENTOS = "/api/v1/contabilidad/movimientos-contables/"
PERIODOS = "/api/v1/contabilidad/periodos-contables/"


@pytest.fixture
def cuentas(db):
    return (
        CuentaContable.objects.create(codigo="110505", nombre="Caja", tipo="ACTIVO", nivel=6),
        CuentaContable.objects.create(codigo="413505", nombre="Ingresos", tipo="INGRESO", nivel=6),
    )


@pytest.fixture
def periodo(db):
    return PeriodoContable.objects.create(
        periodo="2098-01",
        fecha_inicio=dt.date(2098, 1, 1),
        fecha_fin=dt.date(2098, 1, 31),
        estado="ABIERTO",
    )


@pytest.fixture
def despues_del_periodo(monkeypatch):
    """Hoy = dia 1 del mes siguiente al periodo de prueba (un periodo no se cierra antes de terminar)."""
    from django.utils import timezone

    monkeypatch.setattr(timezone, "localdate", lambda *a, **k: dt.date(2098, 12, 1))


def _asiento(cuentas, estado="BORRADOR", debe="100", haber="100", numero="T-1"):
    asiento = AsientoContable.objects.create(
        numero=numero, fecha=dt.date(2098, 1, 10), descripcion="prueba", estado=estado
    )
    MovimientoContable.objects.create(
        asiento=asiento,
        cuenta=cuentas[0],
        cuenta_codigo="110505",
        debe=Decimal(debe),
        haber=0,
        orden=1,
    )
    MovimientoContable.objects.create(
        asiento=asiento,
        cuenta=cuentas[1],
        cuenta_codigo="413505",
        debe=0,
        haber=Decimal(haber),
        orden=2,
    )
    return asiento


@pytest.mark.django_db
class TestAsientoPatchEstado:
    def test_patch_aprobado_descuadrado_se_rechaza(self, api_admin, cuentas):
        asiento = _asiento(cuentas, debe="100", haber="50")

        resp = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"estado": "APROBADO"}, format="json")

        assert resp.status_code == 422, resp.content
        asiento.refresh_from_db()
        assert asiento.estado == "BORRADOR"

    def test_patch_aprobado_cuadrado_aprueba(self, api_admin, cuentas, periodo):
        asiento = _asiento(cuentas)

        resp = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"estado": "APROBADO"}, format="json")

        assert resp.status_code == 200, resp.content
        asiento.refresh_from_db()
        assert asiento.estado == "APROBADO"

    def test_patch_aprobado_sin_movimientos_se_rechaza(self, api_admin, db):
        asiento = AsientoContable.objects.create(
            numero="T-VACIO", fecha=dt.date(2098, 1, 10), descripcion="x", estado="BORRADOR"
        )

        resp = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"estado": "APROBADO"}, format="json")

        assert resp.status_code == 422, resp.content

    def test_aprobar_en_periodo_cerrado_se_rechaza(self, api_admin, cuentas, periodo):
        asiento = _asiento(cuentas)
        PeriodoContable.objects.filter(pk=periodo.pk).update(estado="CERRADO")

        resp = api_admin.post(f"{ASIENTOS}{asiento.uuid}/aprobar/")

        assert resp.status_code == 422, resp.content
        asiento.refresh_from_db()
        assert asiento.estado == "BORRADOR"

    def test_aprobar_sincroniza_totales_y_es_idempotente(self, api_admin, cuentas, periodo):
        asiento = _asiento(cuentas)

        assert api_admin.post(f"{ASIENTOS}{asiento.uuid}/aprobar/").status_code == 200
        assert api_admin.post(f"{ASIENTOS}{asiento.uuid}/aprobar/").status_code == 200

        asiento.refresh_from_db()
        assert asiento.debe_total == Decimal("100") == asiento.haber_total
        assert asiento.total_debe == Decimal("100")

    def test_aprobar_un_asiento_cerrado_no_lo_degrada(self, api_admin, cuentas):
        asiento = _asiento(cuentas, estado="CERRADO")

        resp = api_admin.post(f"{ASIENTOS}{asiento.uuid}/aprobar/")

        assert resp.status_code == 422, resp.content
        asiento.refresh_from_db()
        assert asiento.estado == "CERRADO"


@pytest.mark.django_db
class TestMovimientosDeAsiento:
    @pytest.mark.parametrize("estado", ["APROBADO", "CERRADO"])
    def test_asiento_inmutable_rechaza_crear_editar_y_borrar(self, api_admin, cuentas, estado):
        asiento = _asiento(cuentas, estado=estado)
        mov = asiento.movimientos.order_by("orden").first()

        nuevo = api_admin.post(
            MOVIMIENTOS,
            {"asiento": asiento.id, "cuenta": cuentas[0].id, "debe": "5", "haber": "0", "orden": 3},
            format="json",
        )
        editar = api_admin.patch(f"{MOVIMIENTOS}{mov.id}/", {"debe": "999"}, format="json")
        borrar = api_admin.delete(f"{MOVIMIENTOS}{mov.id}/")

        assert (nuevo.status_code, editar.status_code, borrar.status_code) == (422, 422, 422)
        assert asiento.movimientos.count() == 2
        mov.refresh_from_db()
        assert mov.debe == Decimal("100")

    def test_borrador_recalcula_los_totales(self, api_admin, cuentas):
        asiento = _asiento(cuentas)
        mov = asiento.movimientos.order_by("orden").first()

        resp = api_admin.post(
            MOVIMIENTOS,
            {
                "asiento": asiento.id,
                "cuenta": cuentas[0].id,
                "debe": "40",
                "haber": "0",
                "orden": 3,
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        asiento.refresh_from_db()
        assert (asiento.debe_total, asiento.haber_total) == (Decimal("140"), Decimal("100"))

        assert (
            api_admin.patch(f"{MOVIMIENTOS}{mov.id}/", {"debe": "60"}, format="json").status_code
            == 200
        )
        asiento.refresh_from_db()
        assert asiento.debe_total == Decimal("100")

        assert api_admin.delete(f"{MOVIMIENTOS}{resp.json()['id']}/").status_code == 204
        asiento.refresh_from_db()
        assert (asiento.debe_total, asiento.haber_total) == (Decimal("60"), Decimal("100"))

    def test_linea_con_debito_y_credito_se_rechaza(self, api_admin, cuentas):
        asiento = _asiento(cuentas)

        resp = api_admin.post(
            MOVIMIENTOS,
            {"asiento": asiento.id, "cuenta": cuentas[0].id, "debe": "5", "haber": "5", "orden": 3},
            format="json",
        )

        assert resp.status_code == 422, resp.content

    def test_movimiento_no_cambia_de_asiento(self, api_admin, cuentas):
        a1 = _asiento(cuentas, numero="T-A")
        a2 = _asiento(cuentas, numero="T-B")
        mov = a1.movimientos.order_by("orden").first()

        api_admin.patch(f"{MOVIMIENTOS}{mov.id}/", {"asiento": a2.id, "debe": "70"}, format="json")

        mov.refresh_from_db()
        assert mov.asiento_id == a1.id

    def test_visor_no_escribe(self, api_visor, cuentas):
        asiento = _asiento(cuentas)
        mov = asiento.movimientos.first()

        assert (
            api_visor.patch(f"{MOVIMIENTOS}{mov.id}/", {"debe": "1"}, format="json").status_code
            == 403
        )
        assert api_visor.delete(f"{MOVIMIENTOS}{mov.id}/").status_code == 403


@pytest.mark.django_db
class TestEliminarAsiento:
    @pytest.mark.parametrize("estado", ["APROBADO", "CERRADO"])
    def test_asiento_aprobado_o_cerrado_se_elimina(self, api_admin, cuentas, estado):
        asiento = _asiento(cuentas, estado=estado)

        resp = api_admin.delete(f"{ASIENTOS}{asiento.uuid}/")

        assert resp.status_code == 200, resp.content
        assert not AsientoContable.objects.filter(pk=asiento.pk).exists()
        assert not MovimientoContable.objects.filter(asiento_id=asiento.pk).exists()

    def test_asiento_borrador_se_elimina(self, api_admin, cuentas):
        asiento = _asiento(cuentas)

        assert api_admin.delete(f"{ASIENTOS}{asiento.uuid}/").status_code == 200
        assert not AsientoContable.objects.filter(pk=asiento.pk).exists()

    def test_uuid_inexistente_da_404(self, api_admin, db):
        resp = api_admin.delete(f"{ASIENTOS}00000000-0000-0000-0000-000000000000/")

        assert resp.status_code == 404, resp.content


@pytest.mark.django_db
class TestPeriodoCierre:
    NUEVO = {"periodo": "2098-01", "fecha_inicio": "2098-01-01", "fecha_fin": "2098-01-31"}

    def test_no_se_crea_un_periodo_ya_cerrado(self, api_admin, db):
        resp = api_admin.post(PERIODOS, {**self.NUEVO, "estado": "CERRADO"}, format="json")

        assert resp.status_code == 422, resp.content
        assert not PeriodoContable.objects.exists()

    def test_al_crear_no_se_escriben_los_campos_del_cierre(self, api_admin, db):
        resp = api_admin.post(
            PERIODOS, {**self.NUEVO, "fecha_cierre": "2098-02-01T00:00:00Z"}, format="json"
        )

        assert resp.status_code == 201, resp.content
        periodo = PeriodoContable.objects.get()
        assert (periodo.estado, periodo.fecha_cierre) == ("ABIERTO", None)

    def test_se_crea_tambien_enviando_un_formulario(self, api_admin, db):
        resp = api_admin.post(PERIODOS, self.NUEVO, format="multipart")

        assert resp.status_code == 201, resp.content

    def test_patch_cerrado_cierra_con_checklist_y_registra_quien(
        self, api_admin, usuario_admin, periodo, despues_del_periodo
    ):
        resp = api_admin.patch(f"{PERIODOS}{periodo.uuid}/", {"estado": "CERRADO"}, format="json")

        assert resp.status_code == 200, resp.content
        periodo.refresh_from_db()
        assert periodo.estado == "CERRADO"
        assert periodo.fecha_cierre is not None
        assert periodo.cerrado_por is not None
        assert periodo.cerrado_por.user_id == usuario_admin.id
        # el detalle ya no revienta con cerrado_por (Perfil no tiene get_full_name)
        detalle = api_admin.get(f"{PERIODOS}{periodo.uuid}/")
        assert detalle.status_code == 200, detalle.content
        assert detalle.json()["cerrado_por_nombre"]

    def test_patch_cerrado_respeta_los_bloqueos_del_checklist(
        self, api_admin, periodo, monkeypatch
    ):
        from apps.contabilidad.services.business_service import ContabilidadBusinessService

        monkeypatch.setattr(
            ContabilidadBusinessService,
            "pre_close_validation",
            lambda self, p: {"puede_cerrar": False, "bloqueos": [{"tipo": "prueba"}]},
        )

        resp = api_admin.patch(f"{PERIODOS}{periodo.uuid}/", {"estado": "CERRADO"}, format="json")

        assert resp.status_code == 422, resp.content
        periodo.refresh_from_db()
        assert periodo.estado == "ABIERTO"
        assert periodo.fecha_cierre is None

    def test_cerrar_action_tambien_registra_quien(
        self, api_admin, usuario_admin, periodo, despues_del_periodo
    ):
        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/cerrar/", {}, format="json")

        assert resp.status_code == 200, resp.content
        periodo.refresh_from_db()
        assert periodo.cerrado_por.user_id == usuario_admin.id

    def test_periodo_cerrado_solo_admite_observaciones(self, api_admin, periodo):
        PeriodoContable.objects.filter(pk=periodo.pk).update(estado="CERRADO")
        url = f"{PERIODOS}{periodo.uuid}/"

        resp = api_admin.patch(url, {"fecha_fin": "2098-02-28"}, format="json")
        assert resp.status_code == 422, resp.content
        periodo.refresh_from_db()
        assert periodo.fecha_fin == dt.date(2098, 1, 31)

        assert (
            api_admin.patch(url, {"observaciones": "nota final"}, format="json").status_code == 200
        )
        periodo.refresh_from_db()
        assert periodo.observaciones == "nota final"

    def test_periodo_cerrado_acepta_el_formulario_completo_sin_cambios(self, api_admin, periodo):
        PeriodoContable.objects.filter(pk=periodo.pk).update(estado="CERRADO")

        resp = api_admin.patch(
            f"{PERIODOS}{periodo.uuid}/",
            {
                "periodo": "2098-01",
                "fecha_inicio": "2098-01-01",
                "fecha_fin": "2098-01-31",
                "estado": "CERRADO",
                "observaciones": "igual",
            },
            format="json",
        )

        assert resp.status_code == 200, resp.content

    def test_no_se_reabre_un_periodo_cerrado(self, api_admin, periodo):
        PeriodoContable.objects.filter(pk=periodo.pk).update(estado="CERRADO")

        resp = api_admin.patch(f"{PERIODOS}{periodo.uuid}/", {"estado": "ABIERTO"}, format="json")

        assert resp.status_code == 422, resp.content
        periodo.refresh_from_db()
        assert periodo.estado == "CERRADO"

    def test_campos_de_cierre_no_se_escriben_por_patch(self, api_admin, usuario_admin, periodo):
        api_admin.patch(
            f"{PERIODOS}{periodo.uuid}/",
            {"fecha_cierre": "2098-01-02T00:00:00Z", "cerrado_por": 1, "observaciones": "x"},
            format="json",
        )

        periodo.refresh_from_db()
        assert periodo.fecha_cierre is None
        assert periodo.cerrado_por is None
        assert periodo.observaciones == "x"

    def test_visor_no_cierra(self, api_visor, periodo):
        assert (
            api_visor.patch(
                f"{PERIODOS}{periodo.uuid}/", {"estado": "CERRADO"}, format="json"
            ).status_code
            == 403
        )
        assert (
            api_visor.post(f"{PERIODOS}{periodo.uuid}/cerrar/", {}, format="json").status_code
            == 403
        )


@pytest.mark.django_db
class TestRastroDeAprobacion:
    """Auditoria contabilidad #2 (2026-10-24): un asiento aprobado deja quien lo aprobo y cuando."""

    def test_aprobar_registra_aprobador_y_fecha(self, api_admin, usuario_admin, cuentas, periodo):
        asiento = _asiento(cuentas)
        assert asiento.aprobado_por is None and asiento.fecha_aprobacion is None  # BORRADOR

        r = api_admin.post(f"{ASIENTOS}{asiento.uuid}/aprobar/")
        assert r.status_code == 200, r.content
        asiento.refresh_from_db()
        assert asiento.estado == "APROBADO" and asiento.fecha_aprobacion is not None
        assert asiento.aprobado_por is not None and asiento.aprobado_por.user_id == usuario_admin.id
        detalle = api_admin.get(f"{ASIENTOS}{asiento.uuid}/").json()
        assert detalle["aprobado_por_nombre"] and detalle["fecha_aprobacion"]

    def test_patch_a_aprobado_tambien_deja_el_rastro(
        self, api_admin, usuario_admin, cuentas, periodo
    ):
        asiento = _asiento(cuentas, numero="T-2")
        r = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"estado": "APROBADO"}, format="json")
        assert r.status_code == 200, r.content
        asiento.refresh_from_db()
        assert asiento.aprobado_por.user_id == usuario_admin.id and asiento.fecha_aprobacion

    def test_el_asistente_de_ia_ya_no_existe(self, api_admin):
        r = api_admin.post(
            "/api/v1/contabilidad/pendientes/asistente-ia/",
            {
                "app_label": "gastos",
                "modelo": "DocumentoSoporte",
                "documento_id": 1,
                "subtotal": "1",
                "total": "1",
            },
            format="json",
        )
        assert r.status_code in (404, 405) and "lineas" not in r.content.decode()

    def test_un_periodo_no_se_cierra_antes_de_que_termine(self, api_admin, periodo, monkeypatch):
        from django.utils import timezone

        monkeypatch.setattr(timezone, "localdate", lambda *a, **k: dt.date(2098, 1, 31))
        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/cerrar/", {}, format="json")
        assert resp.status_code in (400, 422), resp.content
        assert "periodo_no_ha_terminado" in resp.content.decode()
        periodo.refresh_from_db()
        assert periodo.estado == "ABIERTO"

        monkeypatch.setattr(timezone, "localdate", lambda *a, **k: dt.date(2098, 2, 1))
        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/cerrar/", {}, format="json")
        assert resp.status_code == 200, resp.content
