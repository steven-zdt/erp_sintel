"""
Regresiones de la pasada de flujos de Proyectos:

- P-04: el proyecto valida fechas (fin >= inicio), valor de contrato >= 0 y avance 0-100
  (antes se aceptaban en alta y edicion); `fecha_cierre_real` no se edita a mano.
- P-05: items de presupuesto exigen cantidad > 0 y valor unitario >= 0.
- P-06: `fase` / `nuevo_estado` que no son texto responden 400 (antes 500).
"""

import datetime as dt

import pytest

from apps.proyectos.models import Proyecto
from apps.proyectos.tests._helpers import nueva_cotizacion_aprobada

PRY = "/api/v1/proyectos/"
ITEMS = PRY + "items-presupuesto/"
HOY = dt.date.today()


def _cuerpo(**extra):
    base = {
        "nombre": "Proyecto Reg",
        "tipo_servicio": "INSTALACION",
        "valor_contrato_proyectado": "1000000",
        "fecha_inicio": str(HOY),
        "fecha_fin_estimada": str(HOY + dt.timedelta(days=30)),
    }
    # D4 (2026-11-15): el alta exige una cotizacion APROBADA; cada create usa una nueva (unica).
    if "cotizacion_uuid" not in extra:
        base["cotizacion_uuid"] = str(nueva_cotizacion_aprobada().uuid)
    return {**base, **extra}


@pytest.fixture
def proyecto(api_admin):
    resp = api_admin.post(PRY, _cuerpo(), format="json")
    assert resp.status_code == 201, resp.content
    return Proyecto.objects.get(uuid=resp.json()["uuid"])


@pytest.mark.django_db
class TestProyecto:
    @pytest.mark.parametrize(
        "cambio",
        [
            {"fecha_fin_estimada": str(HOY - dt.timedelta(days=3))},
            {"valor_contrato_proyectado": "-1"},
            {"porcentaje_avance": 150},
        ],
    )
    def test_alta_fuera_de_rango_es_400(self, api_admin, cambio):
        resp = api_admin.post(PRY, _cuerpo(**cambio), format="json")
        assert resp.status_code == 400, resp.content
        assert not Proyecto.objects.exists()

    @pytest.mark.parametrize(
        "cambio",
        [
            {"fecha_fin_estimada": str(HOY - dt.timedelta(days=3))},
            {"valor_contrato_proyectado": "-5"},
        ],
    )
    def test_edicion_fuera_de_rango_es_400(self, api_admin, proyecto, cambio):
        resp = api_admin.patch(f"{PRY}{proyecto.uuid}/", cambio, format="json")
        assert resp.status_code == 400, resp.content

    def test_fecha_cierre_real_no_se_edita_a_mano(self, api_admin, proyecto):
        resp = api_admin.patch(
            f"{PRY}{proyecto.uuid}/", {"fecha_cierre_real": str(HOY)}, format="json"
        )
        assert resp.status_code < 500
        proyecto.refresh_from_db()
        assert proyecto.fecha_cierre_real is None

    def test_avance_por_encima_de_100_en_ejecucion(self, api_admin, proyecto):
        Proyecto.objects.filter(pk=proyecto.pk).update(fase_actual="EJECUCION")
        resp = api_admin.patch(f"{PRY}{proyecto.uuid}/", {"porcentaje_avance": 150}, format="json")
        assert resp.status_code == 400, resp.content

    @pytest.mark.parametrize("fase", [["INICIO"], {"a": 1}, 5])
    def test_avanzar_fase_con_valor_no_texto_es_400(self, api_admin, proyecto, fase):
        resp = api_admin.post(f"{PRY}{proyecto.uuid}/avanzar-fase/", {"fase": fase}, format="json")
        assert resp.status_code == 400, resp.content


@pytest.mark.django_db
class TestItemsPresupuesto:
    @pytest.mark.parametrize("cambio", [{"cantidad": "0"}, {"valor_unitario": "-5"}])
    def test_cantidad_y_valor_fuera_de_rango(self, api_admin, proyecto, cambio):
        cuerpo = {
            "proyecto_uuid": str(proyecto.uuid),
            "categoria": "MATERIALES",
            "descripcion": "cable",
            "cantidad": "10",
            "valor_unitario": "1000",
            **cambio,
        }
        resp = api_admin.post(ITEMS, cuerpo, format="json")
        assert resp.status_code == 400, resp.content

    def test_item_valido(self, api_admin, proyecto):
        resp = api_admin.post(
            ITEMS,
            {
                "proyecto_uuid": str(proyecto.uuid),
                "categoria": "MATERIALES",
                "descripcion": "cable",
                "cantidad": "10",
                "valor_unitario": "1000",
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        assert resp.json()["subtotal"] == "10000.00"
