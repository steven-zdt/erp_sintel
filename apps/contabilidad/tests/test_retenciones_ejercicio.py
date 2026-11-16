"""Ejercicios anuales, cierre de Fase 4 (lado codigo).

- H6: el listado de retenciones (list/dt) se filtra por el periodo de trabajo usando la fecha del
  asiento (misma fecha de negocio que el F-350), con respaldo a `created_at` cuando aun no se
  contabiliza; el detalle por uuid NO se filtra.
- Aviso "ejercicio no contabilizado": los reportes contables de un ejercicio SOLO_CONSULTA
  (2024/2025) muestran una advertencia de que las cifras no son un cierre contable del año.
"""

from decimal import Decimal

import pytest
from django.template.loader import render_to_string
from django.test import override_settings

from apps.contabilidad.models import AsientoContable, Retencion
from apps.core.models import Ejercicio

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("empresa")]

RET = "/api/v1/contabilidad/retenciones/"
REPORTE = "/api/v1/contabilidad/asientos-contables/reporte/"
PARTIAL = "contabilidad/partials/aviso_ejercicio_no_contabilizado.html"


@pytest.fixture(autouse=True)
def _filtro_activo():
    with override_settings(EJERCICIO_FILTRAR_LISTADOS=True):
        yield


def _asiento(numero, fecha):
    return AsientoContable.objects.create(
        numero=numero, fecha=fecha, descripcion=numero, estado="APROBADO"
    )


def _retencion(asiento=None, *, n, monto="20000"):
    return Retencion.objects.create(
        tipo="RETEFUENTE",
        porcentaje=Decimal("4.00"),
        base=Decimal("500000"),
        monto=Decimal(monto),
        documento_origen_app="gastos",
        documento_origen_modelo="DocumentoSoporte",
        documento_origen_id=n,
        asiento_contable=asiento,
        naturaleza="COMPRA",
    )


def _uuids(resp):
    return {r["uuid"] for r in resp.json()["results"]}


class TestRetencionesPorEjercicio:
    def test_listado_filtra_por_fecha_del_asiento(self, api_admin):
        r25 = _retencion(_asiento("AS-25", "2025-06-10"), n=1)
        r26 = _retencion(_asiento("AS-26", "2026-06-10"), n=2)

        assert _uuids(api_admin.get(f"{RET}?ejercicio=2025")) == {str(r25.uuid)}
        assert _uuids(api_admin.get(f"{RET}?ejercicio=2026")) == {str(r26.uuid)}
        assert _uuids(api_admin.get(f"{RET}?ejercicio=todos")) == {str(r25.uuid), str(r26.uuid)}

    def test_sin_asiento_cae_en_created_at(self, api_admin):
        # Sin asiento todavia: el respaldo `created_at` (hoy = 2026) la clasifica en el ejercicio actual.
        r = _retencion(None, n=3)
        assert str(r.uuid) in _uuids(api_admin.get(f"{RET}?ejercicio=2026"))
        assert str(r.uuid) not in _uuids(api_admin.get(f"{RET}?ejercicio=2025"))

    def test_detalle_por_uuid_no_se_filtra(self, api_admin):
        r25 = _retencion(_asiento("AS-25b", "2025-06-10"), n=4)
        # Estando en 2026, el detalle de una retencion de 2025 sigue accesible.
        resp = api_admin.get(f"{RET}{r25.uuid}/?ejercicio=2026")
        assert resp.status_code == 200
        assert resp.json()["uuid"] == str(r25.uuid)


class TestAvisoEjercicioNoContabilizado:
    def test_propiedad_es_solo_consulta(self):
        assert Ejercicio.objects.get(anio=2025).es_solo_consulta is True
        assert Ejercicio.objects.get(anio=2026).es_solo_consulta is False

    def test_banner_en_ejercicio_solo_consulta(self):
        html = render_to_string(PARTIAL, {"ejercicio_actual": Ejercicio.objects.get(anio=2025)})
        assert "solo consulta" in html.lower()
        assert "2025" in html

    def test_sin_banner_en_ejercicio_que_contabiliza(self):
        html = render_to_string(PARTIAL, {"ejercicio_actual": Ejercicio.objects.get(anio=2026)})
        assert html.strip() == ""

    def test_banner_en_la_pantalla_de_reportes(self, api_admin):
        # La pantalla de reportes (DRF + SafeTemplateHTMLRenderer) recibe `ejercicio_actual` del
        # context processor y muestra/oculta el aviso segun el periodo de trabajo.
        r25 = api_admin.get(f"{REPORTE}?ejercicio=2025")
        assert "solo consulta" in r25.content.decode().lower()
        r26 = api_admin.get(f"{REPORTE}?ejercicio=2026")
        assert "solo consulta" not in r26.content.decode().lower()
