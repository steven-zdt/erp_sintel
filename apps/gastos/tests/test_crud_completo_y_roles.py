"""CRUD completo de Gastos por API y reparto de roles (decision del usuario, 2026-10-24):
OPERADOR crea y anula gastos; eliminar fisicamente (solo un gasto anulado) es de ADMIN."""

import pytest

from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor

GASTOS = "/api/v1/gastos/"


@pytest.fixture
def resolucion(db):
    return ResolucionDIAN.objects.create(
        numero_resolucion="RES-CRUD-1",
        prefijo="DS",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion="2026-01-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2027-12-31",
    )


@pytest.fixture
def proveedor(db):
    return Proveedor.objects.create(
        razon_social="Proveedor CRUD gastos",
        numero_documento="900777888",
        tipo_documento="NIT",
        activo=True,
    )


def _cuerpo(resolucion, proveedor, **extra):
    return {
        "resolucion_dian": resolucion.id,
        "proveedor": proveedor.id,
        "fecha": "2026-05-07",
        "numero_documento_proveedor": "F-CRUD-1",
        "subtotal": "500000",
        "descripcion": "gasto crud",
        "categoria_contable": "SERVICIOS_PROFESIONALES",
        **extra,
    }


@pytest.mark.django_db
def test_crud_completo_del_operador_y_eliminacion_del_admin(
    api_operador, api_admin, api_visor, resolucion, proveedor
):
    # CREATE: el VISOR no; el OPERADOR si
    assert api_visor.post(GASTOS, _cuerpo(resolucion, proveedor), format="json").status_code == 403
    r = api_operador.post(GASTOS, _cuerpo(resolucion, proveedor), format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]

    # LIST y READ
    lista = api_operador.get(GASTOS)
    assert lista.status_code == 200
    assert uuid in str(lista.json())
    detalle = api_operador.get(f"{GASTOS}{uuid}/")
    assert detalle.status_code == 200 and detalle.json()["descripcion"] == "gasto crud"

    # UPDATE parcial de un dato que no fijo numeracion ni retenciones
    r = api_operador.patch(f"{GASTOS}{uuid}/", {"descripcion": "editada"}, format="json")
    assert r.status_code == 200, r.content
    assert api_operador.get(f"{GASTOS}{uuid}/").json()["descripcion"] == "editada"

    # DELETE: un gasto vigente no se elimina (ni el ADMIN); hay que anularlo antes
    assert api_admin.delete(f"{GASTOS}{uuid}/").status_code == 400
    # ANULAR: el OPERADOR puede, y exige motivo
    assert api_operador.post(f"{GASTOS}{uuid}/anular/", {}, format="json").status_code == 400
    r = api_operador.post(f"{GASTOS}{uuid}/anular/", {"motivo": "error de captura"}, format="json")
    assert r.status_code == 200, r.content
    assert DocumentoSoporte.objects.get(uuid=uuid).anulado is True

    # DELETE fisico: solo ADMIN (el OPERADOR y el VISOR no)
    assert api_operador.delete(f"{GASTOS}{uuid}/").status_code == 403
    assert api_visor.delete(f"{GASTOS}{uuid}/").status_code == 403
    assert api_admin.delete(f"{GASTOS}{uuid}/").status_code in (200, 204)
    assert not DocumentoSoporte.objects.filter(uuid=uuid).exists()


@pytest.mark.django_db
def test_error_inesperado_al_crear_no_filtra_detalles_internos(
    api_admin, resolucion, proveedor, monkeypatch
):
    """Auditoria gastos #1: el 500 de `create` ya no devuelve str(e) al cliente."""
    from apps.gastos.services import business_service as bs

    def roto(*_a, **_k):
        raise RuntimeError("secreto-interno-xyz")

    monkeypatch.setattr(bs.GastoBusinessService, "procesar_gasto", staticmethod(roto))
    r = api_admin.post(GASTOS, _cuerpo(resolucion, proveedor), format="json")
    assert r.status_code == 500
    assert "secreto-interno-xyz" not in r.content.decode()
