"""
Plantillas de gobernanza de movimiento: una vigente por tipo de movimiento manual del Kardex (mas la
general) que fija que debe traer el movimiento, los topes de cantidad y valor y el control del costo.
Cada movimiento guarda una copia de las reglas con las que se creo.
"""

import copy
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.inventario.choices.ambito_plantilla import (
    AMBITOS_PLANTILLA_MOVIMIENTO,
    TIPOS_MOVIMIENTO_MANUAL,
)
from apps.inventario.models import MovimientoInventario, PlantillaMovimiento, Producto
from apps.inventario.services.business_service import KardexService
from apps.inventario.services.plantilla_parametros import (
    ReglasMovimiento,
    parametros_defecto,
    validar_parametros,
)
from apps.inventario.services.plantilla_service import PlantillaMovimientoService, resolver

MOVIMIENTOS = "/api/v1/inventario/movimientos/"
PLANTILLAS = "/api/v1/inventario/plantillas/"
Tipo = MovimientoInventario.TipoMovimiento


@pytest.fixture
def producto(db):
    p = Producto.objects.create(codigo="GOB-1", nombre="Producto gobernado")
    KardexService.registrar_movimiento(
        producto_id=p.id,
        tipo=Tipo.ENTRADA_AJUSTE,
        cantidad=Decimal("100"),
        costo_unitario=Decimal("10"),
    )
    p.refresh_from_db()
    return p


def _parametros(ambito, **cambios):
    p = copy.deepcopy(PlantillaMovimiento.objects.get(ambito=ambito, activa=True).parametros)
    for seccion, valores in cambios.items():
        p[seccion].update(valores)
    return p


def _nueva_plantilla(ambito, **cambios):
    """Plantilla propia ya vigente para el ambito (reemplaza a la sembrada)."""
    plantilla = PlantillaMovimientoService.crear(
        nombre=f"Prueba {ambito}", ambito=ambito, parametros=_parametros(ambito, **cambios)
    )
    return PlantillaMovimientoService.activar(plantilla)


def _cuerpo(producto, tipo=Tipo.SALIDA_CONSUMO, **extra):
    return {"producto": str(producto.uuid), "tipo": tipo, "cantidad": "2", **extra}


# ── Esquema, siembra y valores por defecto ─────────────────────────────────────────────────────


def test_los_tipos_manuales_coinciden_con_el_modelo():
    codigos = {c for c, _ in TIPOS_MOVIMIENTO_MANUAL}
    assert codigos <= set(Tipo.values)
    assert not codigos & {Tipo.TRASLADO_SALIDA, Tipo.TRASLADO_ENTRADA}


@pytest.mark.django_db
def test_siembra_una_plantilla_vigente_por_ambito():
    ambitos = set(PlantillaMovimiento.objects.filter(activa=True).values_list("ambito", flat=True))
    assert ambitos == {c for c, _ in AMBITOS_PLANTILLA_MOVIMIENTO}


def test_defecto_es_el_comportamiento_previo():
    d = parametros_defecto()
    assert not any(d["requisitos"].values())
    assert d["cantidad"]["cantidad_maxima"] == 0
    assert d["costo"] == {
        "costo_obligatorio": False,
        "variacion_costo_max_pct": 0,
        "valor_maximo": 0,
    }


def test_validar_parametros_rechaza_lo_invalido():
    for malo in (
        {"inventada": {"x": 1}},
        {"requisitos": {"no_existe": True}},
        {"requisitos": {"observaciones": "si"}},
        {"cantidad": {"cantidad_maxima": -1}},
        {"costo": {"variacion_costo_max_pct": 101}},
        {"costo": {"valor_maximo": True}},
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    assert validar_parametros(None) == parametros_defecto()
    assert (
        ReglasMovimiento({"cantidad": {"cantidad_maxima": 5}}).dec("cantidad", "cantidad_maxima")
        == 5
    )


# ── Resolucion y versionado ────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resolver_prefiere_la_del_tipo_y_cae_a_la_general():
    plantilla, _ = resolver(Tipo.SALIDA_BAJA)
    assert plantilla.ambito == Tipo.SALIDA_BAJA
    PlantillaMovimiento.objects.filter(ambito=Tipo.SALIDA_BAJA).delete()
    plantilla, _ = resolver(Tipo.SALIDA_BAJA)
    assert plantilla.ambito == "GENERAL"
    PlantillaMovimiento.objects.all().delete()
    plantilla, reglas = resolver(Tipo.SALIDA_BAJA)
    assert plantilla is None and reglas.datos == parametros_defecto()


@pytest.mark.django_db
def test_duplicar_activar_y_eliminar():
    base = PlantillaMovimiento.objects.get(ambito=Tipo.SALIDA_BAJA, activa=True)
    copia = PlantillaMovimientoService.duplicar(base)
    assert copia.version == base.version + 1 and not copia.activa
    PlantillaMovimientoService.activar(copia)
    base.refresh_from_db()
    assert copia.activa and not base.activa
    with pytest.raises(ValidationError):
        PlantillaMovimientoService.eliminar(copia)  # la vigente no se borra
    PlantillaMovimientoService.eliminar(base)


# ── Validacion en el registro manual ───────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_observaciones_obligatorias_y_copia_en_el_movimiento(api_admin, producto):
    plantilla = _nueva_plantilla(Tipo.SALIDA_CONSUMO, requisitos={"observaciones": True})
    r = api_admin.post(MOVIMIENTOS, _cuerpo(producto), format="json")
    assert r.status_code in (400, 422), r.content
    assert "observaciones" in str(r.json())

    r = api_admin.post(MOVIMIENTOS, _cuerpo(producto, observaciones="uso en taller"), format="json")
    assert r.status_code == 201, r.content
    mov = MovimientoInventario.objects.get(uuid=r.json()["id"])
    assert mov.plantilla_id == plantilla.id
    assert mov.plantilla_snapshot["parametros"]["requisitos"]["observaciones"] is True

    # Editar la plantilla no cambia lo ya registrado
    PlantillaMovimientoService.actualizar(
        plantilla,
        {"parametros": _parametros(Tipo.SALIDA_CONSUMO, requisitos={"observaciones": False})},
    )
    mov.refresh_from_db()
    assert mov.plantilla_snapshot["parametros"]["requisitos"]["observaciones"] is True


@pytest.mark.django_db
def test_cantidad_maxima_y_valor_maximo(api_admin, producto):
    _nueva_plantilla(
        Tipo.SALIDA_CONSUMO, cantidad={"cantidad_maxima": 5}, costo={"valor_maximo": 30}
    )
    r = api_admin.post(MOVIMIENTOS, _cuerpo(producto, cantidad="6"), format="json")
    assert r.status_code in (400, 422) and "cantidad" in str(r.json())
    # 4 x costo promedio 10 = 40 > 30
    r = api_admin.post(MOVIMIENTOS, _cuerpo(producto, cantidad="4"), format="json")
    assert r.status_code in (400, 422) and "valor" in str(r.json()).lower()
    r = api_admin.post(MOVIMIENTOS, _cuerpo(producto, cantidad="3"), format="json")
    assert r.status_code == 201, r.content


@pytest.mark.django_db
def test_variacion_de_costo_frente_al_promedio(api_admin, producto):
    _nueva_plantilla(
        Tipo.ENTRADA_COMPRA, costo={"variacion_costo_max_pct": 20, "costo_obligatorio": True}
    )
    sin_costo = _cuerpo(producto, tipo=Tipo.ENTRADA_COMPRA)
    r = api_admin.post(MOVIMIENTOS, sin_costo, format="json")
    assert r.status_code in (400, 422) and "costo_unitario" in str(r.json())
    r = api_admin.post(MOVIMIENTOS, {**sin_costo, "costo_unitario": "15"}, format="json")
    assert r.status_code in (400, 422) and "costo" in str(r.json()).lower()
    r = api_admin.post(MOVIMIENTOS, {**sin_costo, "costo_unitario": "11"}, format="json")
    assert r.status_code == 201, r.content


@pytest.mark.django_db
def test_flujos_automaticos_no_se_validan_pero_guardan_la_copia(producto):
    _nueva_plantilla(Tipo.SALIDA_VENTA, requisitos={"observaciones": True})
    mov = KardexService.registrar_movimiento(
        producto_id=producto.id, tipo=Tipo.SALIDA_VENTA, cantidad=Decimal("1")
    )
    assert mov.plantilla.ambito == Tipo.SALIDA_VENTA
    assert mov.plantilla_snapshot["parametros"]["requisitos"]["observaciones"] is True


@pytest.mark.django_db
def test_edicion_respeta_la_copia_y_movimientos_viejos_no_se_validan(producto):
    _nueva_plantilla(Tipo.SALIDA_CONSUMO, cantidad={"cantidad_maxima": 5})
    mov = KardexService.registrar_movimiento(
        producto_id=producto.id, tipo=Tipo.SALIDA_CONSUMO, cantidad=Decimal("2"), gobernar=True
    )
    with pytest.raises(ValidationError):
        KardexService.actualizar_movimiento(movimiento=mov, nueva_cantidad=Decimal("9"))
    # Un movimiento anterior a las plantillas (sin copia) no se valida
    MovimientoInventario.objects.filter(pk=mov.pk).update(plantilla=None, plantilla_snapshot=None)
    mov.refresh_from_db()
    KardexService.actualizar_movimiento(movimiento=mov, nueva_cantidad=Decimal("9"))


# ── API ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_api_crud_permisos_y_aplicable(api_admin, api_operador, api_visor):
    cuerpo = {
        "nombre": "API baja",
        "ambito": Tipo.SALIDA_BAJA,
        "parametros": {"requisitos": {"observaciones": True}},
    }
    assert api_operador.post(PLANTILLAS, cuerpo, format="json").status_code == 403
    assert api_visor.get(PLANTILLAS).status_code == 200

    r = api_admin.post(PLANTILLAS, cuerpo, format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{PLANTILLAS}{uuid}/", {"descripcion": "motivo"}, format="json")
    assert r.status_code == 200 and r.json()["descripcion"] == "motivo", r.content
    assert api_admin.post(f"{PLANTILLAS}{uuid}/activar/", {}, format="json").status_code == 200

    r = api_operador.get(PLANTILLAS + "aplicable/", {"tipo": Tipo.SALIDA_BAJA})
    assert r.status_code == 200
    assert r.json()["parametros"]["requisitos"]["observaciones"] is True
    r = api_operador.get(PLANTILLAS + "esquema/")
    assert r.status_code == 200 and r.json()["esquema"]
