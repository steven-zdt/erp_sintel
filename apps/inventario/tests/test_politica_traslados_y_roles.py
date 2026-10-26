"""Decisiones del usuario (auditoria inventario, 2026-10-24): los traslados siguen la politica de aprobacion
(ADMIN -> aprobado solo; OPERADOR -> lo aprueba un ADMIN) y el OPERADOR registra productos y movimientos."""

from decimal import Decimal

import pytest

from apps.empresa.models import Sede
from apps.inventario.models import MovimientoInventario, Producto
from apps.inventario.services.business_service import KardexService

TRASLADOS = "/api/v1/inventario/traslados/"
PRODUCTOS = "/api/v1/inventario/productos/"
MOVIMIENTOS = "/api/v1/inventario/movimientos/"


@pytest.fixture
def escenario(db):
    origen = Sede.objects.create(nombre="Origen POL")
    destino = Sede.objects.create(nombre="Destino POL")
    producto = Producto.objects.create(
        codigo="POL-1", nombre="Producto POL", stock_actual=Decimal("0")
    )
    KardexService.registrar_movimiento(
        producto_id=producto.id,
        tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
        cantidad=Decimal("50"),
        sede_id=origen.id,
    )
    return origen, destino, producto


def _cuerpo(origen, destino, producto):
    return {
        "producto": str(producto.uuid),
        "cantidad": "5",
        "sede_origen": str(origen.uuid),
        "sede_destino": str(destino.uuid),
        "motivo": "politica",
    }


@pytest.mark.django_db
def test_traslado_de_admin_queda_aprobado_y_el_de_operador_lo_aprueba_un_admin(
    api_admin, api_operador, api_visor, escenario
):
    origen, destino, producto = escenario
    cuerpo = _cuerpo(origen, destino, producto)
    assert api_visor.post(TRASLADOS, cuerpo, format="json").status_code in (403, 405)

    r = api_admin.post(TRASLADOS, cuerpo, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["estado"] == "APROBADO"  # el ADMIN lo crea y queda aprobado solo

    r = api_operador.post(TRASLADOS, cuerpo, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["estado"] == "SOLICITADO"  # el OPERADOR solicita y espera
    uuid = r.json()["uuid"]
    # El OPERADOR no aprueba, ni envia, ni recibe, ni cancela
    for accion in ("aprobar", "enviar", "recibir", "cancelar"):
        assert api_operador.post(f"{TRASLADOS}{uuid}/{accion}/").status_code in (403, 405), accion
    # El ADMIN (otra persona) lo aprueba
    r = api_admin.post(f"{TRASLADOS}{uuid}/aprobar/")
    assert r.status_code == 200, r.content
    assert r.json()["estado"] == "APROBADO"


@pytest.mark.django_db
def test_operador_registra_productos_y_movimientos_pero_no_borra(
    api_operador, api_admin, api_visor, escenario
):
    origen, _destino, producto = escenario
    nuevo = {"codigo": "OP-NUEVO", "nombre": "Producto del operador", "unidad": "UND"}
    assert api_visor.post(PRODUCTOS, nuevo, format="json").status_code in (403, 405)
    r = api_operador.post(PRODUCTOS, nuevo, format="json")
    assert r.status_code == 201, r.content
    puuid = Producto.objects.get(codigo="OP-NUEVO").uuid
    r = api_operador.patch(
        f"{PRODUCTOS}{puuid}/", {"nombre": "Editado por operador"}, format="json"
    )
    assert r.status_code == 200, r.content
    assert api_operador.delete(f"{PRODUCTOS}{puuid}/").status_code in (403, 405)

    mov = {
        "producto": str(producto.uuid),
        "tipo": "ENTRADA_AJUSTE",
        "cantidad": "3",
        "sede": str(origen.uuid),
        "observaciones": "ajuste del operador",
    }
    r = api_operador.post(MOVIMIENTOS, mov, format="json")
    assert r.status_code == 201, r.content
    muuid = MovimientoInventario.objects.get(observaciones="ajuste del operador").uuid
    assert api_operador.patch(
        f"{MOVIMIENTOS}{muuid}/", {"observaciones": "x"}, format="json"
    ).status_code in (403, 405)
    assert api_operador.delete(f"{MOVIMIENTOS}{muuid}/").status_code in (403, 405)
    assert (
        api_admin.patch(
            f"{MOVIMIENTOS}{muuid}/", {"observaciones": "ok"}, format="json"
        ).status_code
        == 200
    )
