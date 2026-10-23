"""UI de Servicios, Activos Fijos y Categorias: tarjetas-filtro, filas clicables y formularios."""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.inventario.models import ActivoFijo, CategoriaItem

pytestmark = pytest.mark.django_db


def test_las_tarjetas_de_activos_filtran_por_estado(client, usuario_admin):
    ActivoFijo.objects.create(
        codigo="A1", nombre="A1", estado="ACTIVO", costo_adquisicion=Decimal("100")
    )
    ActivoFijo.objects.create(
        codigo="A2", nombre="A2", estado="BAJA", costo_adquisicion=Decimal("50")
    )
    client.force_login(usuario_admin)

    html = client.get(reverse("inventario:activo-tabla")).content.decode()

    assert 'data-filtro-act="ACTIVO"' in html
    assert 'data-filtro-act="BAJA"' in html
    assert 'data-filtro-act="MANTENIMIENTO"' not in html  # sin activos en ese estado no hay tarjeta


def test_el_filtro_de_estado_de_activos_responde_por_la_columna_2(api_admin):
    ActivoFijo.objects.create(codigo="A1", nombre="A1", estado="ACTIVO")
    ActivoFijo.objects.create(codigo="A2", nombre="A2", estado="BAJA")

    resp = api_admin.post(
        "/api/v1/inventario/activos/dt/",
        {
            "draw": 1,
            "start": 0,
            "length": 50,
            "search": {"value": ""},
            "order": [],
            "columns": [{}, {}, {"search": {"value": "BAJA"}}, {}],
        },
        format="json",
    )

    assert resp.status_code == 200
    assert {f["codigo"] for f in resp.json()["data"]} == {"A2"}


def test_la_tabla_de_categorias_marca_la_fila_con_su_uuid(client, usuario_admin):
    categoria = CategoriaItem.objects.create(nombre="Cat fila", aplicacion="TODO", descripcion="")
    client.force_login(usuario_admin)

    html = client.get(reverse("inventario:categoria-tabla")).content.decode()

    assert f'data-uuid="{categoria.uuid}"' in html
    assert "Sin descripción" in html


def test_editar_categoria_sin_descripcion_no_muestra_none(api_admin):
    categoria = CategoriaItem.objects.create(nombre="Cat none", aplicacion="TODO", descripcion=None)

    html = api_admin.get(
        f"/api/v1/inventario/categorias/gestor-offcanvas/?id={categoria.uuid}"
    ).content.decode()

    textarea = html.split('id="categoria-descripcion"')[1].split("</textarea>")[0]
    assert "None" not in textarea
