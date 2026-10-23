"""UI de Productos: tarjetas, filtro de stock y formularios (categoria y descripcion al editar).

Regresion: el formulario de edicion pintaba las categorias con su id entero mientras el JS las
reemplazaba por opciones con UUID: la categoria actual no se reconocia y al guardar se borraba.
"""

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.inventario.models import ActivoFijo, CategoriaItem, Producto, Servicio

pytestmark = pytest.mark.django_db

DT = "/api/v1/inventario/productos/dt/"
OFF_PRODUCTO = "/api/v1/inventario/productos/gestor-offcanvas/"
OFF_ACTIVO = "/api/v1/inventario/activos/gestor-offcanvas/"
OFF_SERVICIO = "/api/v1/inventario/servicios/gestor-offcanvas/"


@pytest.fixture
def categoria():
    return CategoriaItem.objects.create(nombre="Categoria UI", aplicacion="TODO")


def _producto(codigo, stock, minimo, costo="100", activo=True, categoria=None, **extra):
    return Producto.objects.create(
        codigo=codigo,
        nombre=f"Producto {codigo}",
        categoria=categoria,
        unidad="UND",
        precio_venta=Decimal("200"),
        costo_promedio=Decimal(costo),
        stock_actual=Decimal(stock),
        stock_minimo=Decimal(minimo),
        activo=activo,
        **extra,
    )


def _dt(api, **params):
    resp = api.post(
        DT,
        {"draw": 1, "start": 0, "length": 50, "search": {"value": ""}, "order": [], "columns": []},
        format="json",
        **({"QUERY_STRING": "&".join(f"{k}={v}" for k, v in params.items())} if params else {}),
    )
    assert resp.status_code == 200, resp.content
    return {fila["codigo"] for fila in resp.json()["data"]}


@pytest.fixture
def catalogo():
    _producto("AGOTADO", 0, 5)
    _producto("BAJO", 3, 5)
    _producto("EN-MINIMO", 5, 5)  # exactamente en el minimo cuenta como bajo
    _producto("OK", 20, 5)
    _producto("INACTIVO-BAJO", 1, 5, activo=False)


def test_las_tarjetas_cuentan_solo_activos_y_valoran_el_inventario(client, usuario_admin, catalogo):
    client.force_login(usuario_admin)

    ctx = client.get(reverse("inventario:producto-tabla")).context

    assert ctx["total"] == 5
    assert ctx["activos"] == 4
    assert ctx["inactivos"] == 1
    assert ctx["sin_existencias"] == 1
    assert ctx["stock_bajo"] == 2  # BAJO y EN-MINIMO
    assert ctx["en_orden"] == 1
    # 0*100 + 3*100 + 5*100 + 20*100: el inactivo no suma
    assert ctx["valor_total"] == Decimal("2800")


def test_el_filtro_de_stock_coincide_con_cada_tarjeta(api_admin, catalogo):
    assert _dt(api_admin, stock="sin") == {"AGOTADO"}
    assert _dt(api_admin, stock="bajo") == {"BAJO", "EN-MINIMO"}
    assert _dt(api_admin, stock="ok") == {"OK"}


def test_sin_filtro_o_con_uno_desconocido_se_ve_todo(api_admin, catalogo):
    todos = {"AGOTADO", "BAJO", "EN-MINIMO", "OK", "INACTIVO-BAJO"}

    assert _dt(api_admin) == todos
    assert _dt(api_admin, stock="otra-cosa") == todos


def test_editar_producto_preselecciona_su_categoria_por_uuid(api_admin, categoria):
    producto = _producto("CAT", 1, 1, categoria=categoria)

    html = api_admin.get(f"{OFF_PRODUCTO}?id={producto.uuid}").content.decode()

    assert f'<option value="{categoria.uuid}" selected>' in html
    assert (
        f'value="{categoria.id}"'
        not in html.split('id="producto-categoria"')[1].split("</select>")[0]
    )


def test_editar_producto_sin_descripcion_no_muestra_none(api_admin):
    producto = _producto("SIN-DESC", 1, 1, descripcion=None)

    html = api_admin.get(f"{OFF_PRODUCTO}?id={producto.uuid}").content.decode()

    textarea = html.split('id="producto-descripcion"')[1].split("</textarea>")[0]
    assert "None" not in textarea


def test_editar_activo_preselecciona_su_categoria_por_uuid(api_admin, categoria):
    activo = ActivoFijo.objects.create(
        codigo="ACT-UI", nombre="Activo UI", categoria=categoria, costo_adquisicion=Decimal("1000")
    )

    html = api_admin.get(f"{OFF_ACTIVO}?id={activo.uuid}").content.decode()

    assert f'<option value="{categoria.uuid}" selected>' in html


def test_editar_servicio_sin_descripcion_no_muestra_none(api_admin):
    servicio = Servicio.objects.create(
        codigo="SRV-UI", nombre="Servicio UI", precio_venta=Decimal("1000"), descripcion=None
    )

    html = api_admin.get(f"{OFF_SERVICIO}?id={servicio.uuid}").content.decode()

    textarea = html.split('id="servicio-descripcion"')[1].split("</textarea>")[0]
    assert "None" not in textarea
