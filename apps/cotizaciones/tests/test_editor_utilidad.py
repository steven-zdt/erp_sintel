"""
La utilidad % de cada item es la que el usuario establece (pedido del 2026-11-30): el editor no la
reemplaza por el valor del campo general al abrir o guardar; solo cambia cuando la persona la escribe.
"""

# ruff: noqa: F811 -- `perfil` es el fixture importado

import re
from decimal import Decimal
from pathlib import Path

import pytest

from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.tests.test_plantillas_cotizacion import COTIZACIONES, _cuerpo, perfil  # noqa: F401

EDITOR_JS = (
    Path(__file__).resolve().parents[1] / "static/cotizaciones/js/features/cotizacion_editor.js"
)
CAMPO = re.compile(r'id="cot-utilidad-global" value="([^"]*)"')


def _funcion(js, nombre):
    return re.search(rf"\n    {nombre}: function.*?\n    }},\n", js, re.S).group(0)


def test_cada_fila_calcula_y_guarda_con_su_propia_utilidad():
    js = EDITOR_JS.read_text(encoding="utf-8")
    assert "cot-utilidad-global" not in _funcion(js, "calculateRow")
    assert "porcentaje_utilidad: parseFloat(row.querySelector('.item-utilidad').value)" in js
    assert "item-utilidad" in _funcion(js, "addRow")


@pytest.mark.django_db
def test_el_campo_general_no_trae_un_valor_al_abrir_una_guardada(
    client, usuario_admin, api_admin, perfil
):
    client.force_login(usuario_admin)
    nueva = client.get("/ui/cotizaciones/editor/draft/").content.decode()
    assert CAMPO.search(nueva).group(1) == "20.00"

    uuid = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json").json()["uuid"]
    guardada = client.get(f"/ui/cotizaciones/editor/{uuid}/").content.decode()
    assert CAMPO.search(guardada).group(1) == ""


@pytest.mark.django_db
def test_el_servidor_conserva_la_utilidad_de_cada_item(api_admin, perfil):
    items = [
        {
            "tipo_item": "SERVICIO",
            "descripcion": f"Item {u}",
            "cantidad": "1",
            "costo_unitario": "1000",
            "porcentaje_utilidad": u,
        }
        for u in ("0.00", "33.33", "68.04")
    ]
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, items=items), format="json")
    assert r.status_code == 201, r.content
    url = f"{COTIZACIONES}{r.json()['uuid']}/"
    cot = Cotizacion.objects.get(uuid=r.json()["uuid"])

    def utilidades():
        return sorted(i.porcentaje_utilidad for i in cot.items.all())

    esperadas = [Decimal("0.00"), Decimal("33.33"), Decimal("68.04")]
    assert utilidades() == esperadas
    # Editar sin enviar la utilidad (solo la descripcion) tampoco la toca
    cambios = [{"id": i.id, "descripcion": "Editado"} for i in cot.items.all()]
    r = api_admin.patch(url, {"items": cambios}, format="json")
    assert r.status_code == 200, r.content
    assert utilidades() == esperadas


@pytest.mark.django_db
def test_un_item_sin_descripcion_se_rechaza(api_admin, perfil):
    items = [
        {
            "tipo_item": "SERVICIO",
            "descripcion": "   ",
            "cantidad": "1",
            "costo_unitario": "0",
            "porcentaje_utilidad": "0.00",
        }
    ]
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, items=items), format="json")
    assert r.status_code == 400, r.content


def test_el_editor_descarta_filas_vacias_y_se_cierra_al_guardar():
    js = EDITOR_JS.read_text(encoding="utf-8")
    guardar = _funcion(js, "save")
    assert "filasValidas" in guardar
    assert "handleOffcanvas('#offcanvas-container', 'hide')" in guardar
