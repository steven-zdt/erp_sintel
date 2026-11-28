"""D2 (decision del usuario 2026-11-07): el VISOR es un rol de solo consulta y LEE los reportes
contables; no escribe nada. Estas pruebas fijan ese contrato."""

import pytest

REPORTES = [
    "reporte-balance-prueba",
    "reporte-estado-resultados",
    "reporte-situacion-financiera",
    "reporte-flujo-efectivo",
    "reporte-conciliaciones",
]
BASE = "/api/v1/contabilidad/asientos-contables/"
RANGO = {"fecha_inicio": "2026-01-01", "fecha_fin": "2026-12-31", "corte": "2026-12-31"}


@pytest.mark.django_db
@pytest.mark.parametrize("reporte", REPORTES)
def test_visor_lee_los_reportes(api_visor, reporte):
    r = api_visor.get(f"{BASE}{reporte}/", RANGO)
    assert r.status_code == 200, (reporte, r.status_code, r.content[:200])


@pytest.mark.django_db
def test_visor_no_escribe_en_contabilidad(api_visor):
    assert api_visor.post(f"{BASE}aprobar-mes/", {}, format="json").status_code == 403
    assert (
        api_visor.post("/api/v1/contabilidad/cuentas-contables/", {}, format="json").status_code
        == 403
    )
