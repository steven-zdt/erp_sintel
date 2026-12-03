"""
Regresiones del CRUD por API contra lo que documenta Swagger (/api/docs/), halladas con
scripts/smokes/crud_api.py (2026-10-19):

- el esquema OpenAPI documenta los campos que las vistas leen de request.data
  (proyecto_uuid, proveedor_uuid, representante, resolucion_dian, items de la venta);
- endpoints que exponian escritura sin rol (VISOR) o CRUD generico que respondia 500;
- PATCH que respondian 200 sin persistir o 404 siempre.
"""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator

pytestmark = pytest.mark.django_db


@pytest.fixture(scope="module")
def esquema():
    return SchemaGenerator().get_schema(request=None, public=True)


def _props_entrada(esquema, ruta, metodo="post"):
    contenido = esquema["paths"][ruta][metodo]["requestBody"]["content"]["application/json"]
    nombre = contenido["schema"]["$ref"].rsplit("/", 1)[-1]
    props = esquema["components"]["schemas"][nombre]["properties"]
    return {k for k, v in props.items() if not v.get("readOnly")}


# --------------------------------------------------------------------------- #
# Esquema: lo que las vistas exigen aparece como campo de entrada en Swagger
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("ruta", "campos"),
    [
        ("/api/v1/proyectos/items-presupuesto/", {"proyecto_uuid"}),
        ("/api/v1/proyectos/cotizaciones-costos/", {"proyecto_uuid"}),
        ("/api/v1/proyectos/inversiones-inicio/", {"proyecto_uuid"}),
        ("/api/v1/proyectos/tareas-diarias/", {"proyecto_uuid"}),
        ("/api/v1/proveedores/representantes/", {"proveedor_uuid"}),
        ("/api/v1/proveedores/cuentas-pagar/", {"proveedor_uuid"}),
        ("/api/v1/proveedores/", {"representante"}),
        ("/api/v1/gastos/", {"resolucion_dian", "fecha", "subtotal"}),
        ("/api/v1/ventas/", {"cliente", "fecha_emision", "items"}),
    ],
)
def test_esquema_documenta_campos_que_la_vista_lee(esquema, ruta, campos):
    assert campos <= _props_entrada(esquema, ruta)


def test_esquema_cxp_no_pide_el_proveedor_dos_veces(esquema):
    assert "proveedor" not in _props_entrada(esquema, "/api/v1/proveedores/cuentas-pagar/")


def test_esquema_sin_operaciones_que_responden_405(esquema):
    paths = esquema["paths"]
    assert "post" not in paths["/api/v1/bancos/transacciones/"]
    assert "patch" not in paths["/api/v1/bancos/transacciones/{uuid}/"]
    assert "post" not in paths["/api/v1/contabilidad/pendientes/"]
    assert "patch" not in paths["/api/v1/inventario/historial-servicios/{uuid}/"]
    assert "estado" not in _props_entrada(esquema, "/api/v1/proyectos/tareas-diarias/")


# --------------------------------------------------------------------------- #
# Permisos: VISOR solo lee
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("post", "/api/v1/cotizaciones/configuracion/"),
        ("delete", "/api/v1/facturas/notas-credito/{u}/"),
        ("patch", "/api/v1/facturas/items-factura/{u}/"),
        ("delete", "/api/v1/facturas/items-factura/{u}/"),
        ("patch", "/api/v1/bancos/transacciones/{u}/conciliar/"),
        ("patch", "/api/v1/bancos/aplicaciones/{u}/"),
        ("delete", "/api/v1/bancos/aplicaciones/{u}/"),
    ],
)
def test_visor_no_escribe(api_visor, metodo, ruta):
    r = getattr(api_visor, metodo)(ruta.format(u=uuid.uuid4()), {}, format="json")
    assert r.status_code == 403


def test_operador_concilia_transacciones(api_operador):
    # 404 (no existe) y no 403: el OPERADOR si tiene permiso de escritura.
    r = api_operador.patch(f"/api/v1/bancos/transacciones/{uuid.uuid4()}/conciliar/", {})
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# Endpoints que respondian 500 o un KeyError
# --------------------------------------------------------------------------- #


def test_transacciones_bancarias_no_se_crean_por_crud_generico(api_admin):
    assert api_admin.post("/api/v1/bancos/transacciones/", {}, format="json").status_code == 405


def test_pendientes_contables_no_se_crean_por_api(api_admin):
    assert api_admin.post("/api/v1/contabilidad/pendientes/", {}, format="json").status_code == 405


def test_resolucion_de_venta_incompleta_responde_el_campo(api_admin):
    hoy = timezone.now().date().isoformat()
    payload = {"numero_resolucion": "18760000001", "fecha_resolucion": hoy, "rango_desde": 1}
    r = api_admin.post("/api/v1/ventas/resoluciones/", payload, format="json")
    assert r.status_code in (400, 422)
    assert "fecha_hasta" in r.json() and "rango_hasta" in r.json()


# --------------------------------------------------------------------------- #
# Contratos de sub-recursos y PATCH que no persistian
# --------------------------------------------------------------------------- #


@pytest.fixture
def proyecto(empresa):
    from apps.proyectos.models import Proyecto

    hoy = timezone.now().date()
    return Proyecto.objects.create(
        nombre="Proyecto API",
        tipo_servicio="PROYECTO_INTEGRAL",
        fase_actual="EJECUCION",
        valor_contrato_proyectado=Decimal("1000000.00"),
        fecha_inicio=hoy,
        fecha_fin_estimada=hoy + timedelta(days=30),
    )


def test_subrecurso_sin_proyecto_uuid_es_400_del_campo(api_admin, proyecto):
    hoy = timezone.now().date().isoformat()
    payload = {"titulo": "Tarea", "fecha_inicio": hoy, "fecha_fin": hoy}
    r = api_admin.post("/api/v1/proyectos/tareas-diarias/", payload, format="json")
    assert r.status_code in (400, 422)
    assert "proyecto_uuid" in r.json()


def test_tarea_diaria_patch_titulo_persiste(api_admin, proyecto):
    hoy = timezone.now().date().isoformat()
    payload = {
        "proyecto_uuid": str(proyecto.uuid),
        "titulo": "Original",
        "fecha_inicio": hoy,
        "fecha_fin": hoy,
    }
    r = api_admin.post("/api/v1/proyectos/tareas-diarias/", payload, format="json")
    assert r.status_code == 201, r.content
    url = f"/api/v1/proyectos/tareas-diarias/{r.json()['uuid']}/"

    assert api_admin.patch(url, {"titulo": "Editado"}, format="json").status_code == 200
    assert api_admin.get(url).json()["titulo"] == "Editado"


def test_cxp_se_crea_con_proveedor_uuid_y_se_edita(api_admin, empresa):
    from apps.proveedores.models import Proveedor

    proveedor = Proveedor.objects.create(
        razon_social="Proveedor CxP API", numero_documento="800900901", tipo_documento="NIT"
    )
    hoy = timezone.now().date()
    payload = {
        "proveedor_uuid": str(proveedor.uuid),
        "numero_factura": "FA-API-1",
        "fecha_emision": hoy.isoformat(),
        "fecha_vencimiento": (hoy + timedelta(days=30)).isoformat(),
        "valor_total": "1000.00",
    }
    r = api_admin.post("/api/v1/proveedores/cuentas-pagar/", payload, format="json")
    assert r.status_code == 201, r.content
    url = f"/api/v1/proveedores/cuentas-pagar/{r.json()['uuid']}/"

    r = api_admin.patch(url, {"observaciones": "editada por API"}, format="json")
    assert r.status_code == 200, r.content  # antes: 404 siempre (queryset none())
    assert api_admin.get(url).json()["observaciones"] == "editada por API"


def test_error_de_representante_sin_repr_de_python(api_admin, empresa):
    from apps.proveedores.models import Proveedor, Representante

    proveedor = Proveedor.objects.create(
        razon_social="Proveedor Rep", numero_documento="800900902", tipo_documento="NIT"
    )
    rep = Representante.objects.create(
        proveedor=proveedor,
        nombre_completo="Unico Principal",
        tipo_documento="CC",
        numero_documento="1020304050",
        es_principal=True,
    )
    # Lote B3 (2026-11-30): ya no se rechaza borrar al unico principal; la vista previa lo avisa.
    previa = api_admin.get(
        f"/api/v1/proveedores/representantes/{rep.uuid}/vista-previa-eliminacion/"
    )
    assert previa.status_code == 200
    assert any("principal" in aviso for aviso in previa.json()["avisos"])
    r = api_admin.delete(f"/api/v1/proveedores/representantes/{rep.uuid}/")
    assert r.status_code == 200
    assert "ErrorDetail" not in r.content.decode()


# --------------------------------------------------------------------------- #
# Perfil perezoso: un cliente solo-API (sin abrir el workspace) no queda bloqueado
# --------------------------------------------------------------------------- #


def test_traslado_crea_el_perfil_si_falta(usuario_admin):
    from rest_framework.test import APIRequestFactory

    from apps.inventario.api.viewsets import TrasladoInventarioViewSet
    from apps.perfil.models import Perfil

    assert not Perfil.objects.filter(user=usuario_admin).exists()
    request = APIRequestFactory().post("/")
    request.user = usuario_admin
    perfil_id = TrasladoInventarioViewSet()._get_usuario_id(request)
    assert Perfil.objects.get(user=usuario_admin).id == perfil_id
