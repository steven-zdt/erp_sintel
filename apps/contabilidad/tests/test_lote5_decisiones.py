"""
Lote 5 (decisiones recomendadas) en Contabilidad y Gastos:

- C-06: un periodo con asientos en BORRADOR no se cierra.
- C-13: las retenciones son de solo lectura.
- C-14: los reportes aceptan `periodo=YYYY-MM` y rechazan uno invalido.
- G-10: un gasto contabilizado no se anula mientras su asiento este vigente.
- G-11: emitir un gasto exige resolucion vigente y dentro de sus fechas.
- G-12: el extractor no contabiliza gastos con `activo=False`.
"""

import datetime as dt

import pytest

from apps.contabilidad.models import AsientoContable, PeriodoContable, Retencion

ASIENTOS = "/api/v1/contabilidad/asientos-contables/"
PERIODOS = "/api/v1/contabilidad/periodos-contables/"
RETENCIONES = "/api/v1/contabilidad/retenciones/"


@pytest.fixture
def periodo(db):
    return PeriodoContable.objects.create(
        periodo="2098-03",
        fecha_inicio=dt.date(2098, 3, 1),
        fecha_fin=dt.date(2098, 3, 31),
        estado="ABIERTO",
    )


@pytest.fixture
def despues_del_periodo(monkeypatch):
    """Hoy = dia 1 del mes siguiente al periodo de prueba (un periodo no se cierra antes de terminar)."""
    from django.utils import timezone

    monkeypatch.setattr(timezone, "localdate", lambda *a, **k: dt.date(2098, 12, 1))


@pytest.mark.django_db
class TestCierreConBorradores:
    def test_periodo_con_borrador_no_se_cierra(self, api_admin, periodo, despues_del_periodo):
        asiento = AsientoContable.objects.create(
            numero="L5-1",
            fecha=dt.date(2098, 3, 10),
            descripcion="borrador",
            estado="BORRADOR",
            periodo_contable=periodo,
        )
        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/cerrar/", {}, format="json")
        assert resp.status_code in (400, 422), resp.content
        assert "asientos_en_borrador" in resp.content.decode()
        periodo.refresh_from_db()
        assert periodo.estado == "ABIERTO"

        asiento.delete()
        resp = api_admin.post(f"{PERIODOS}{periodo.uuid}/cerrar/", {}, format="json")
        assert resp.status_code == 200, resp.content


@pytest.mark.django_db
class TestRetencionesSoloLectura:
    def test_no_se_crean_editan_ni_borran_a_mano(self, api_admin):
        ret = Retencion.objects.create(
            tipo="RETEFUENTE",
            porcentaje=2,
            base=100,
            monto=2,
            naturaleza="VENTA",
            documento_origen_app="ventas",
            documento_origen_modelo="Venta",
            documento_origen_id=1,
        )
        cuerpo = {"tipo": "RETEIVA", "porcentaje": "3", "base": "10", "monto": "1"}
        assert api_admin.post(RETENCIONES, cuerpo, format="json").status_code == 405
        assert (
            api_admin.patch(
                f"{RETENCIONES}{ret.uuid}/", {"reversada": True}, format="json"
            ).status_code
            == 405
        )
        assert api_admin.delete(f"{RETENCIONES}{ret.uuid}/").status_code == 405
        ret.refresh_from_db()
        assert ret.reversada is False
        assert api_admin.get(f"{RETENCIONES}{ret.uuid}/").status_code == 200


@pytest.mark.django_db
class TestReportesPorPeriodo:
    @pytest.mark.parametrize("ruta", ["reporte-balance-prueba/", "reporte-estado-resultados/"])
    def test_periodo_valido_e_invalido(self, api_admin, ruta):
        assert api_admin.get(f"{ASIENTOS}{ruta}?periodo=2098-03").status_code == 200
        for malo in ("zz", "2098-13", "2098-3", "98-01"):
            assert api_admin.get(f"{ASIENTOS}{ruta}?periodo={malo}").status_code == 400
        assert api_admin.get(f"{ASIENTOS}{ruta}").status_code == 400
        assert (
            api_admin.get(
                f"{ASIENTOS}{ruta}?fecha_inicio=2098-03-01&fecha_fin=2098-03-31"
            ).status_code
            == 200
        )
