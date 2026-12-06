"""Tipo de suministro del proveedor (materiales, equipos, mano de obra, otros): catalogo unico alineado con
Proyectos, obligatorio al crear (no al editar a los historicos), filtros del directorio y creacion automatica
sin bloqueo (decision del usuario 2026-12-06)."""

import pytest

from apps.core.tipos_suministro import (
    CODIGOS_SUMINISTRO,
    COINCIDE,
    NO_DECLARA,
    SIN_CLASIFICAR,
    evaluar_suministro,
    normalizar_tipos_suministro,
)
from apps.proveedores.models import Proveedor
from apps.proveedores.services.business_service import ProveedorBusinessService
from apps.proyectos.models import ItemPresupuestoProyecto

pytestmark = pytest.mark.django_db

URL = "/api/v1/proveedores/"


def _payload(documento="900700001", **extra):
    datos = {
        "tipo_persona": "JURIDICA",
        "tipo_documento": "NIT",
        "numero_documento": documento,
        "razon_social": f"Proveedor {documento}",
        "regimen_tributario": "ORDINARIO",
        "representante": {
            "tipo_documento": "CC",
            "numero_documento": "10203040",
            "nombre_completo": "Rep Legal",
        },
    }
    datos.update(extra)
    return datos


def test_el_catalogo_es_el_mismo_que_el_del_presupuesto_de_proyectos():
    assert set(CODIGOS_SUMINISTRO) == {c for c, _ in ItemPresupuestoProyecto.Categoria.choices}


def test_normalizar_ordena_quita_repetidos_y_rechaza_desconocidos():
    assert normalizar_tipos_suministro(["EQUIPOS", "materiales", "EQUIPOS"]) == [
        "MATERIALES",
        "EQUIPOS",
    ]
    assert normalizar_tipos_suministro("") == []
    with pytest.raises(ValueError):
        normalizar_tipos_suministro(["HERRAMIENTAS"])


def test_evaluar_suministro_avisa_sin_decidir():
    assert evaluar_suministro("EQUIPOS", ["EQUIPOS", "OTROS"]) == COINCIDE
    assert evaluar_suministro("EQUIPOS", ["MATERIALES"]) == NO_DECLARA
    assert evaluar_suministro("EQUIPOS", []) == SIN_CLASIFICAR
    assert evaluar_suministro("", ["EQUIPOS"]) is None


def test_crear_sin_tipo_de_suministro_se_rechaza(api_admin):
    r = api_admin.post(URL, _payload(), format="json")
    assert r.status_code == 400
    assert "tipos_suministro" in r.json()


def test_crear_con_tipos_los_guarda_normalizados(api_admin):
    r = api_admin.post(
        URL,
        _payload("900700002", tipos_suministro=["EQUIPOS", "MATERIALES", "EQUIPOS"]),
        format="json",
    )
    assert r.status_code == 201, r.content
    assert r.json()["tipos_suministro"] == ["MATERIALES", "EQUIPOS"]
    assert Proveedor.objects.get(numero_documento="900700002").tipos_suministro == [
        "MATERIALES",
        "EQUIPOS",
    ]


def test_tipo_desconocido_se_rechaza(api_admin):
    r = api_admin.post(URL, _payload("900700003", tipos_suministro=["HERRAMIENTAS"]), format="json")
    assert r.status_code == 400
    assert "tipos_suministro" in r.json()


def test_editar_un_historico_sin_clasificar_no_obliga_a_clasificarlo(api_admin):
    # Historico: sin copia de plantilla (se creo antes de las reglas) y sin tipo de suministro.
    p = Proveedor.objects.create(
        razon_social="Historico", numero_documento="900700004", tipo_documento="NIT"
    )
    r = api_admin.patch(f"{URL}{p.uuid}/", {"telefono_contacto": "3001112222"}, format="json")
    assert r.status_code == 200, r.content
    r = api_admin.patch(f"{URL}{p.uuid}/", {"tipos_suministro": ["MANO_OBRA"]}, format="json")
    assert r.status_code == 200 and r.json()["tipos_suministro"] == ["MANO_OBRA"]


def test_un_proveedor_con_plantilla_no_puede_quedar_sin_tipo_al_enviar_el_campo(api_admin):
    r = api_admin.post(URL, _payload("900700009", tipos_suministro=["EQUIPOS"]), format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    # Editar otro dato no toca la regla...
    assert api_admin.patch(f"{URL}{uuid}/", {"ciudad": "Bogota"}, format="json").status_code == 200
    # ...pero vaciar el tipo SI se rechaza (la plantilla lo exige).
    r = api_admin.patch(f"{URL}{uuid}/", {"tipos_suministro": []}, format="json")
    assert r.status_code == 400 and "tipos_suministro" in r.json()


def test_la_creacion_automatica_desde_factura_nace_sin_clasificar():
    proveedor, creado = ProveedorBusinessService.resolver_o_crear_desde_factura_compra(
        "900700005", "Proveedor desde XML"
    )
    assert creado and proveedor.tipos_suministro == []


def test_filtros_del_directorio(api_admin):
    Proveedor.objects.create(
        razon_social="Cables SA",
        numero_documento="900700006",
        tipo_documento="NIT",
        tipos_suministro=["MATERIALES"],
    )
    Proveedor.objects.create(
        razon_social="Equipos SA",
        numero_documento="900700007",
        tipo_documento="NIT",
        tipos_suministro=["EQUIPOS", "MATERIALES"],
    )
    Proveedor.objects.create(
        razon_social="Sin dato SA", numero_documento="900700008", tipo_documento="NIT"
    )

    def nombres(query):
        cuerpo = api_admin.get(f"{URL}{query}").json()
        filas = cuerpo["results"] if isinstance(cuerpo, dict) else cuerpo
        return {f["razon_social"] for f in filas}

    assert nombres("?suministra=MATERIALES") == {"Cables SA", "Equipos SA"}
    assert nombres("?suministra=EQUIPOS") == {"Equipos SA"}
    assert nombres("?filtro=SIN_CLASIFICAR") == {"Sin dato SA"}
