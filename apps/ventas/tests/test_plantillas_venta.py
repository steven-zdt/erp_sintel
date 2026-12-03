"""
Plantillas de gobernanza de venta: una vigente por tipo de persona del cliente (natural / juridica)
mas la general, con lo que debe traer la venta, sus limites de valor, plazo, items e IVA y lo que se
exige para vincularle su factura. Cada venta guarda una copia de las reglas.
"""

import copy
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.clientes.models import Cliente
from apps.core.eliminacion import eliminar_en_cascada
from apps.facturas.models import Factura
from apps.ventas.choices.ambito_plantilla import AMBITOS_PLANTILLA_VENTA
from apps.ventas.models import PlantillaVenta, Venta
from apps.ventas.services.business_service import VentaBusinessService
from apps.ventas.services.crud_service import VentaCRUDService
from apps.ventas.services.plantilla_parametros import (
    ReglasVenta,
    parametros_defecto,
    validar_parametros,
)
from apps.ventas.services.plantilla_service import (
    GobernanzaVenta,
    PlantillaVentaService,
    resolver,
)

VENTAS = "/api/v1/ventas/"
PLANTILLAS = "/api/v1/ventas/plantillas/"


@pytest.fixture
def cliente(db):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900555111",
        razon_social="Cliente Gobernanza SAS",
        regimen_tributario="ORDINARIO",
    )


def _parametros(ambito, **cambios):
    p = copy.deepcopy(PlantillaVenta.objects.get(ambito=ambito, activa=True).parametros)
    for seccion, valores in cambios.items():
        p[seccion].update(valores)
    return p


def _nueva_plantilla(ambito, **cambios):
    """Plantilla propia ya vigente para el ambito (reemplaza a la sembrada)."""
    plantilla = PlantillaVentaService.crear(
        nombre=f"Prueba {ambito}", ambito=ambito, parametros=_parametros(ambito, **cambios)
    )
    return PlantillaVentaService.activar(plantilla)


def _cuerpo(cliente, **extra):
    return {
        "cliente": str(cliente.uuid),
        "fecha_emision": "2026-06-01",
        "items": [
            {
                "descripcion": "Servicio",
                "cantidad": "1",
                "precio_unitario": "1000",
                "porcentaje_iva": "19",
            }
        ],
        **extra,
    }


# ── Esquema, siembra y valores por defecto ─────────────────────────────────────────────────────


@pytest.mark.django_db
def test_siembra_una_plantilla_vigente_por_ambito():
    ambitos = set(PlantillaVenta.objects.filter(activa=True).values_list("ambito", flat=True))
    assert ambitos == {c for c, _ in AMBITOS_PLANTILLA_VENTA}


def test_defecto_es_el_comportamiento_previo():
    d = parametros_defecto()
    assert not any(d["requisitos"].values()) and not any(d["facturacion"].values())
    assert not any(d["limites"].values())


def test_validar_parametros_rechaza_lo_invalido():
    for malo in (
        {"inventada": {"x": 1}},
        {"requisitos": {"no_existe": True}},
        {"requisitos": {"proyecto": "si"}},
        {"limites": {"valor_maximo": -1}},
        {"limites": {"plazo_maximo_dias": 99999}},
        {"limites": {"iva_maximo_pct": 101}},
        {"limites": {"items_maximos": True}},
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    assert validar_parametros(None) == parametros_defecto()
    assert ReglasVenta({"limites": {"valor_maximo": 5}}).dec("limites", "valor_maximo") == 5


# ── Resolucion y versionado ────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resolver_prefiere_la_del_tipo_y_cae_a_la_general():
    plantilla, _ = resolver("JURIDICA")
    assert plantilla.ambito == "JURIDICA"
    PlantillaVenta.objects.filter(ambito="JURIDICA").delete()
    plantilla, _ = resolver("JURIDICA")
    assert plantilla.ambito == "GENERAL"
    PlantillaVenta.objects.all().delete()
    plantilla, reglas = resolver("JURIDICA")
    assert plantilla is None and reglas.datos == parametros_defecto()


@pytest.mark.django_db
def test_duplicar_activar_y_eliminar():
    base = PlantillaVenta.objects.get(ambito="NATURAL", activa=True)
    copia = PlantillaVentaService.duplicar(base)
    assert copia.version == base.version + 1 and not copia.activa
    PlantillaVentaService.activar(copia)
    base.refresh_from_db()
    assert copia.activa and not base.activa
    eliminar_en_cascada(base)
    eliminar_en_cascada(copia)  # la vigente tambien se borra (con aviso)
    assert not PlantillaVenta.objects.filter(pk__in=[base.pk, copia.pk]).exists()


# ── Creacion y edicion ─────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_requisitos_al_crear_y_copia_en_la_venta(api_admin, cliente):
    plantilla = _nueva_plantilla("JURIDICA", requisitos={"fecha_vencimiento": True})
    r = api_admin.post(VENTAS, _cuerpo(cliente), format="json")
    assert r.status_code == 400 and "fecha_vencimiento" in str(r.json()), r.content

    r = api_admin.post(VENTAS, _cuerpo(cliente, fecha_vencimiento="2026-06-30"), format="json")
    assert r.status_code == 201, r.content
    venta = r.json()
    assert venta["plantilla"] == str(plantilla.uuid)
    assert venta["plantilla_snapshot"]["parametros"]["requisitos"]["fecha_vencimiento"] is True

    # Editar la plantilla no cambia lo ya creado
    PlantillaVentaService.actualizar(
        plantilla,
        {"parametros": _parametros("JURIDICA", requisitos={"fecha_vencimiento": False})},
    )
    guardada = Venta.objects.get(uuid=venta["uuid"])
    assert guardada.plantilla_snapshot["parametros"]["requisitos"]["fecha_vencimiento"] is True


@pytest.mark.django_db
def test_plantilla_por_tipo_de_persona_del_cliente(api_admin, cliente):
    _nueva_plantilla("NATURAL", requisitos={"proyecto": True})
    # El cliente es juridico: la regla de natural no le aplica
    r = api_admin.post(VENTAS, _cuerpo(cliente), format="json")
    assert r.status_code == 201, r.content
    assert r.json()["plantilla_snapshot"]["ambito"] == "JURIDICA"
    natural = Cliente.objects.create(
        tipo_persona="NATURAL",
        tipo_documento="CC",
        numero_documento="1010101010",
        razon_social="Cliente Natural",
        regimen_tributario="NO_RESP",
    )
    r = api_admin.post(VENTAS, _cuerpo(natural), format="json")
    assert r.status_code == 400 and "proyecto" in str(r.json()), r.content


@pytest.mark.django_db
def test_limites_de_valor_plazo_items_e_iva(api_admin, cliente):
    _nueva_plantilla(
        "JURIDICA",
        limites={
            "valor_maximo": 5000,
            "plazo_maximo_dias": 30,
            "items_maximos": 2,
            "iva_maximo_pct": 19,
        },
    )
    item = {"descripcion": "x", "cantidad": "1", "precio_unitario": "1000", "porcentaje_iva": "19"}
    casos = {
        "valor": _cuerpo(cliente, items=[{**item, "precio_unitario": "9000"}]),
        "plazo": _cuerpo(cliente, fecha_vencimiento="2026-09-01"),
        "items": _cuerpo(cliente, items=[item, item, item]),
        "iva": _cuerpo(cliente, items=[{**item, "porcentaje_iva": "25"}]),
    }
    for nombre, cuerpo in casos.items():
        r = api_admin.post(VENTAS, cuerpo, format="json")
        assert r.status_code == 400, (nombre, r.content)
    r = api_admin.post(VENTAS, _cuerpo(cliente, fecha_vencimiento="2026-06-20"), format="json")
    assert r.status_code == 201, r.content


@pytest.mark.django_db
def test_editar_rige_por_la_copia_y_solo_valida_lo_enviado(api_admin, cliente):
    _nueva_plantilla("JURIDICA", requisitos={"observaciones": True})
    r = api_admin.post(VENTAS, _cuerpo(cliente, observaciones="nota"), format="json")
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{VENTAS}{uuid}/", {"fecha_vencimiento": "2026-07-01"}, format="json")
    assert r.status_code == 200, r.content
    r = api_admin.patch(f"{VENTAS}{uuid}/", {"observaciones": ""}, format="json")
    assert r.status_code == 400 and "observaciones" in str(r.json()), r.content
    # Una venta anterior a las plantillas (sin copia) no se valida
    Venta.objects.filter(uuid=uuid).update(plantilla=None, plantilla_snapshot=None)
    r = api_admin.patch(f"{VENTAS}{uuid}/", {"observaciones": ""}, format="json")
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_flujo_automatico_guarda_la_copia_sin_validar(cliente):
    _nueva_plantilla("JURIDICA", requisitos={"proyecto": True}, limites={"valor_maximo": 1})
    venta = VentaCRUDService.crear_venta(
        cliente=cliente,
        data={"fecha_emision": "2026-06-01"},
        items_data=[{"descripcion": "x", "cantidad": "1", "precio_unitario": "5000"}],
    )
    assert venta.plantilla.ambito == "JURIDICA"
    assert venta.plantilla_snapshot["parametros"]["requisitos"]["proyecto"] is True


def test_total_de_items_incluye_iva():
    total = GobernanzaVenta.total_de_items(
        [{"cantidad": "2", "precio_unitario": "1000", "porcentaje_iva": "19"}]
    )
    assert total == Decimal("2380")


# ── Facturacion ────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_vincular_factura_exige_lo_de_la_plantilla(tenant1, api_admin, cliente):
    _nueva_plantilla("JURIDICA", facturacion={"exige_proyecto": True})
    r = api_admin.post(VENTAS, _cuerpo(cliente), format="json")
    venta = Venta.objects.get(uuid=r.json()["uuid"])
    factura = Factura.objects.create(
        numero="GOB-FE-1",
        consecutivo=1,
        fecha_emision="2026-06-01",
        emisor_nit=tenant1.nit,
        emisor_razon_social=tenant1.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social="Cliente",
        naturaleza=Factura.Naturaleza.VENTA,
        estado=Factura.Estado.ACEPTADA,
    )
    r = api_admin.post(
        f"{VENTAS}{venta.uuid}/vincular-factura/",
        {"factura_uuid": str(factura.uuid)},
        format="json",
    )
    assert r.status_code == 400 and "plantilla_exige_requisitos" in str(r.json()), r.content
    # El vinculo automatico (reconciliacion masiva) no se detiene por estas reglas
    ok, _, _ = VentaBusinessService.vincular_factura_existente(venta, str(factura.uuid))
    assert ok


# ── API ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_api_crud_permisos_y_aplicable(api_admin, api_operador, api_visor):
    cuerpo = {
        "nombre": "API natural",
        "ambito": "NATURAL",
        "parametros": {"requisitos": {"proyecto": True}},
    }
    assert api_operador.post(PLANTILLAS, cuerpo, format="json").status_code == 403
    assert api_visor.get(PLANTILLAS).status_code == 200

    r = api_admin.post(PLANTILLAS, cuerpo, format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{PLANTILLAS}{uuid}/", {"descripcion": "motivo"}, format="json")
    assert r.status_code == 200 and r.json()["descripcion"] == "motivo", r.content
    assert api_admin.post(f"{PLANTILLAS}{uuid}/activar/", {}, format="json").status_code == 200

    r = api_operador.get(PLANTILLAS + "aplicable/", {"tipo": "NATURAL"})
    assert r.status_code == 200
    assert r.json()["parametros"]["requisitos"]["proyecto"] is True
    r = api_operador.get(PLANTILLAS + "esquema/")
    assert r.status_code == 200 and r.json()["esquema"]
