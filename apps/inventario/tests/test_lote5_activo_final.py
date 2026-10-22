"""Lote 5, I-01/I-08: un activo BAJA/VENDIDO solo admite editar la descripcion."""

import pytest

from apps.inventario.models import ActivoFijo

ACT = "/api/v1/inventario/activos/"


@pytest.mark.django_db
@pytest.mark.parametrize("estado", ["BAJA", "VENDIDO"])
def test_activo_en_estado_final(api_admin, estado):
    activo = ActivoFijo.objects.create(
        codigo=f"L5-{estado}", nombre="Taladro", ubicacion="Bodega", estado=estado
    )
    for cambio in ({"estado": "ACTIVO"}, {"nombre": "Otro"}, {"ubicacion": "Sede 2"}):
        resp = api_admin.patch(f"{ACT}{activo.uuid}/", cambio, format="json")
        assert resp.status_code == 400, (cambio, resp.content)
    resp = api_admin.patch(f"{ACT}{activo.uuid}/", {"descripcion": "Nota final"}, format="json")
    assert resp.status_code == 200, resp.content
    activo.refresh_from_db()
    assert activo.estado == estado
    assert activo.descripcion == "Nota final"


@pytest.mark.django_db
def test_activo_en_uso_se_edita_normal(api_admin):
    activo = ActivoFijo.objects.create(codigo="L5-USO", nombre="Taladro", estado="ACTIVO")
    resp = api_admin.patch(f"{ACT}{activo.uuid}/", {"nombre": "Taladro 2"}, format="json")
    assert resp.status_code == 200, resp.content
