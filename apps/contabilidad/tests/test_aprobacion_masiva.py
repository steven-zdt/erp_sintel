"""Aprobacion masiva de asientos por mes (`POST asientos-contables/aprobar-mes/`)."""

from datetime import date
from decimal import Decimal

import pytest

from apps.contabilidad.guarda import periodo_cerrado_autorizado
from apps.contabilidad.models import AsientoContable, MovimientoContable, PeriodoContable

pytestmark = pytest.mark.django_db

D = Decimal
URL = "/api/v1/contabilidad/asientos-contables/aprobar-mes/"
_n = iter(range(1, 10_000))


def _asiento(fecha, debe=100, haber=100, estado="BORRADOR", con_movimientos=True):
    asiento = AsientoContable.objects.create(
        numero=f"AM-{next(_n)}", fecha=fecha, descripcion="prueba aprobacion masiva", estado=estado
    )
    if con_movimientos:
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo="111005", debe=D(debe), haber=D(0)
        )
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo="413501", debe=D(0), haber=D(haber)
        )
    return asiento


def test_sin_confirmar_solo_informa_y_no_cambia_nada(api_admin):
    _asiento(date(2026, 3, 5))
    _asiento(date(2026, 3, 20), haber=90)  # descuadrado
    _asiento(date(2026, 4, 1))  # otro mes
    r = api_admin.post(URL, {"periodo": "2026-03"}, format="json")
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["borradores"] == 2 and cuerpo["confirmado"] is False
    assert cuerpo["desde"] == "2026-03-01" and cuerpo["hasta"] == "2026-03-31"
    assert len(cuerpo["no_cuadran"]) == 1 and cuerpo["aprobados"] == 0
    assert AsientoContable.objects.filter(estado="BORRADOR").count() == 3


def test_confirmar_aprueba_el_mes_e_informa_los_que_fallan(api_admin, usuario_admin):
    PeriodoContable.objects.create(
        periodo="2026-03", fecha_inicio=date(2026, 3, 1), fecha_fin=date(2026, 3, 31)
    )
    buenos = [_asiento(date(2026, 3, 5)), _asiento(date(2026, 3, 31))]
    malo = _asiento(date(2026, 3, 20), haber=90)
    sin_movs = _asiento(date(2026, 3, 21), con_movimientos=False)
    otro_mes = _asiento(date(2026, 4, 1))
    ya = _asiento(date(2026, 3, 9), estado="APROBADO")
    r = api_admin.post(URL, {"periodo": "2026-03", "confirmar": True}, format="json")
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["aprobados"] == 2
    assert {f["numero"] for f in cuerpo["fallidos"]} == {malo.numero, sin_movs.numero}
    motivos = {f["numero"]: f["motivo"] for f in cuerpo["fallidos"]}
    assert "Desbalance" in motivos[malo.numero]
    assert all("ErrorDetail" not in m for m in motivos.values())
    for a in buenos:
        a.refresh_from_db()
        assert a.estado == "APROBADO" and a.aprobado_por_id is not None
    for a in (malo, sin_movs, otro_mes):
        a.refresh_from_db()
        assert a.estado == "BORRADOR"
    ya.refresh_from_db()
    assert ya.estado == "APROBADO"


def test_un_periodo_cerrado_no_se_aprueba(api_admin):
    PeriodoContable.objects.create(
        periodo="2026-05",
        fecha_inicio=date(2026, 5, 1),
        fecha_fin=date(2026, 5, 31),
        estado="CERRADO",
    )
    with periodo_cerrado_autorizado():  # estado de partida: un borrador que quedo en un mes cerrado
        a = _asiento(date(2026, 5, 10))
    previa = api_admin.post(URL, {"periodo": "2026-05"}, format="json").json()
    assert previa["periodo_cerrado"] is True
    r = api_admin.post(URL, {"periodo": "2026-05", "confirmar": True}, format="json")
    assert r.status_code in (400, 422)
    a.refresh_from_db()
    assert a.estado == "BORRADOR"


def test_periodo_invalido(api_admin):
    for malo in ("2026-13", "marzo", "2026-3", ""):
        assert api_admin.post(URL, {"periodo": malo}, format="json").status_code in (400, 422)
    assert api_admin.post(URL, {}, format="json").status_code in (400, 422)


def test_solo_el_admin_puede(api_operador, api_visor):
    a = _asiento(date(2026, 3, 5))
    for cliente in (api_operador, api_visor):
        r = cliente.post(URL, {"periodo": "2026-03", "confirmar": True}, format="json")
        assert r.status_code == 403
    a.refresh_from_db()
    assert a.estado == "BORRADOR"
