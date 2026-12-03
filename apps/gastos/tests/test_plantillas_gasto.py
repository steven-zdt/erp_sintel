"""
Plantillas de gobernanza de gasto: una vigente por tipo de gasto (categoria contable) que fija que
debe traer el documento, que impuestos admite y que retenciones se practican. Cada gasto guarda una
copia de las reglas con las que se creo.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.contabilidad.models import ConfiguracionRetenciones
from apps.gastos.models import DocumentoSoporte, PlantillaGasto, ResolucionDIAN
from apps.gastos.services.plantilla_parametros import ReglasGasto, validar_parametros
from apps.gastos.services.plantilla_service import PlantillaGastoService, resolver
from apps.proveedores.models import Proveedor

GASTOS = "/api/v1/gastos/"
PLANTILLAS = "/api/v1/gastos/plantillas/"
HOY = dt.date.today()


@pytest.fixture
def resolucion(db):
    return ResolucionDIAN.objects.create(
        numero_resolucion="PLG-1",
        prefijo="PG",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion=HOY - dt.timedelta(days=60),
        fecha_inicio=HOY - dt.timedelta(days=30),
        fecha_fin=HOY + dt.timedelta(days=300),
        vigente=True,
    )


@pytest.fixture
def proveedor(db):
    p = Proveedor.objects.create(
        razon_social="Prov Plantilla", numero_documento="900777222", tipo_documento="NIT"
    )
    ConfiguracionRetenciones.objects.create(
        tipo_tercero="PROVEEDOR",
        nit_tercero=p.numero_documento,
        naturaleza="COMPRA",
        tipo_retencion="RETEFUENTE",
        porcentaje_por_defecto=Decimal("4.00"),
    )
    return p


def _crear(api, resolucion, proveedor, **extra):
    cuerpo = {
        "resolucion_dian": resolucion.id,
        "proveedor": proveedor.id,
        "fecha": str(HOY),
        "subtotal": "1000000",
        "descripcion": "Gasto de prueba",
        **extra,
    }
    return api.post(GASTOS, cuerpo, format="json")


def _plantilla(ambito, **secciones):
    """Reemplaza la plantilla vigente del ambito por una con los parametros dados."""
    PlantillaGasto.objects.filter(ambito=ambito, activa=True).update(activa=False)
    return PlantillaGasto.objects.create(
        nombre=f"Prueba {ambito}",
        version=PlantillaGasto.objects.count() + 100,
        ambito=ambito,
        parametros=validar_parametros(secciones),
        activa=True,
    )


@pytest.mark.django_db
class TestSiembraYResolucion:
    def test_hay_una_plantilla_vigente_general_y_una_por_tipo(self):
        from apps.gastos.choices.categoria_contable import CATEGORIA_CONTABLE_CHOICES

        ambitos = set(PlantillaGasto.objects.filter(activa=True).values_list("ambito", flat=True))
        assert ambitos == {"GENERAL", *(c for c, _ in CATEGORIA_CONTABLE_CHOICES)}

    def test_el_tipo_toma_su_plantilla_y_sin_plantilla_propia_la_general(self):
        plantilla, reglas = resolver("HONORARIOS")
        assert plantilla.ambito == "HONORARIOS"
        assert reglas.flag("requisitos", "descripcion") is True
        PlantillaGasto.objects.filter(ambito="HONORARIOS").delete()
        assert resolver("HONORARIOS")[0].ambito == "GENERAL"

    def test_sin_ninguna_plantilla_se_usan_los_valores_por_defecto(self):
        PlantillaGasto.objects.all().delete()
        plantilla, reglas = resolver("OTROS")
        assert plantilla is None
        assert reglas.flag("impuestos", "retefuente_aplica") is True
        assert reglas.dec("limites", "monto_maximo") == 0

    def test_parametros_invalidos_se_rechazan_con_su_ruta(self):
        from rest_framework.exceptions import ValidationError

        with pytest.raises(ValidationError) as exc:
            validar_parametros({"impuestos": {"iva_max_pct": 150, "inventado": 1}})
        detalle = exc.value.detail["parametros"]
        assert "impuestos.iva_max_pct" in detalle
        assert "impuestos.inventado" in detalle


@pytest.mark.django_db
class TestCreacionDeGastos:
    def test_el_gasto_guarda_su_plantilla_y_una_copia_de_las_reglas(
        self, api_admin, resolucion, proveedor
    ):
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="HONORARIOS")
        assert r.status_code == 201, r.content
        gasto = DocumentoSoporte.objects.get(uuid=r.json()["uuid"])
        assert gasto.plantilla.ambito == "HONORARIOS"
        assert gasto.plantilla_snapshot["ambito"] == "HONORARIOS"
        assert r.json()["plantilla_snapshot"]["nombre"] == gasto.plantilla.nombre

    def test_editar_la_plantilla_no_cambia_gastos_ya_creados(
        self, api_admin, resolucion, proveedor
    ):
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS")
        gasto = DocumentoSoporte.objects.get(uuid=r.json()["uuid"])
        antes = gasto.plantilla_snapshot
        _plantilla("OTROS", requisitos={"proyecto": True})
        gasto.refresh_from_db()
        assert gasto.plantilla_snapshot == antes
        assert gasto.plantilla_snapshot["parametros"]["requisitos"]["proyecto"] is False

    def test_requisito_faltante_rechaza_el_gasto(self, api_admin, resolucion, proveedor):
        _plantilla("OTROS", requisitos={"proyecto": True, "movimiento_inventario": True})
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS")
        assert r.status_code == 400
        mensaje = r.json()["message"]
        assert "proyecto_uuid" in mensaje and "movimiento_inventario_uuid" in mensaje
        assert DocumentoSoporte.objects.count() == 0

    def test_tipo_que_exige_descripcion(self, api_admin, resolucion, proveedor):
        r = _crear(
            api_admin, resolucion, proveedor, categoria_contable="HONORARIOS", descripcion=""
        )
        assert r.status_code == 400
        assert "descripcion" in r.json()["message"]

    def test_iva_no_permitido_y_tope_de_iva(self, api_admin, resolucion, proveedor):
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="TRIBUTARIOS", iva="190000")
        assert r.status_code == 400
        assert "iva" in r.json()["message"]

        _plantilla("OTROS", impuestos={"iva_max_pct": 19})
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS", iva="200000")
        assert r.status_code == 400
        ok = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS", iva="190000")
        assert ok.status_code == 201, ok.content

    def test_monto_maximo(self, api_admin, resolucion, proveedor):
        _plantilla("OTROS", limites={"monto_maximo": 500000})
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS")
        assert r.status_code == 400
        assert "subtotal" in r.json()["message"]

    def test_la_plantilla_decide_si_se_practica_la_retencion_del_tercero(
        self, api_admin, resolucion, proveedor
    ):
        con = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS")
        assert Decimal(str(con.json()["total_retefuente"])) == Decimal("40000")

        _plantilla("OTROS", impuestos={"retefuente_aplica": False})
        sin = _crear(
            api_admin,
            resolucion,
            proveedor,
            categoria_contable="OTROS",
            numero_documento_proveedor="B2",
        )
        assert sin.status_code == 201, sin.content
        assert Decimal(str(sin.json()["total_retefuente"])) == 0
        assert Decimal(str(sin.json()["total"])) == Decimal("1000000")

    def test_base_minima_de_retencion(self, api_admin, resolucion, proveedor):
        _plantilla("OTROS", impuestos={"retefuente_base_minima": 2000000})
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS")
        assert r.status_code == 201, r.content
        assert Decimal(str(r.json()["total_retefuente"])) == 0

    def test_los_tipos_fiscales_no_retienen(self, api_admin, resolucion, proveedor):
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="SEGURIDAD_SOCIAL")
        assert r.status_code == 201, r.content
        assert Decimal(str(r.json()["total_retefuente"])) == 0


@pytest.mark.django_db
class TestEdicion:
    def test_editar_bajo_las_reglas_con_las_que_se_creo(self, api_admin, resolucion, proveedor):
        _plantilla("OTROS", requisitos={"descripcion": True})
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS")
        assert r.status_code == 201, r.content
        uid = r.json()["uuid"]
        borrar = api_admin.patch(f"{GASTOS}{uid}/", {"descripcion": ""}, format="json")
        assert borrar.status_code == 400
        assert "descripcion" in str(borrar.json())

    def test_cambiar_de_tipo_toma_la_plantilla_del_tipo_nuevo(
        self, api_admin, resolucion, proveedor
    ):
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="OTROS")
        uid = r.json()["uuid"]
        ok = api_admin.patch(f"{GASTOS}{uid}/", {"categoria_contable": "HONORARIOS"}, format="json")
        assert ok.status_code == 200, ok.content
        gasto = DocumentoSoporte.objects.get(uuid=uid)
        assert gasto.plantilla.ambito == "HONORARIOS"
        assert gasto.plantilla_snapshot["ambito"] == "HONORARIOS"

    def test_gasto_anterior_a_las_plantillas_se_edita_sin_validar(
        self, api_admin, resolucion, proveedor
    ):
        r = _crear(api_admin, resolucion, proveedor, categoria_contable="HONORARIOS")
        uid = r.json()["uuid"]
        DocumentoSoporte.objects.filter(uuid=uid).update(plantilla=None, plantilla_snapshot=None)
        ok = api_admin.patch(f"{GASTOS}{uid}/", {"descripcion": ""}, format="json")
        assert ok.status_code == 200, ok.content


@pytest.mark.django_db
class TestApiPlantillas:
    def test_listar_y_esquema(self, api_visor):
        lista = api_visor.get(PLANTILLAS)
        assert lista.status_code == 200
        assert len(lista.json()) == 34
        esquema = api_visor.get(f"{PLANTILLAS}esquema/")
        assert esquema.status_code == 200
        assert {s["seccion"] for s in esquema.json()["esquema"]} == {
            "requisitos",
            "impuestos",
            "limites",
        }

    def test_visor_y_operador_no_escriben(self, api_visor, api_operador):
        for cliente in (api_visor, api_operador):
            r = cliente.post(PLANTILLAS, {"nombre": "X", "ambito": "OTROS"}, format="json")
            assert r.status_code == 403

    def test_ciclo_crear_duplicar_activar_eliminar(self, api_admin):
        vigente = PlantillaGasto.objects.get(ambito="COMBUSTIBLE", activa=True)
        nueva = api_admin.post(f"{PLANTILLAS}{vigente.uuid}/duplicar/", {}, format="json")
        assert nueva.status_code == 201
        assert nueva.json()["activa"] is False and nueva.json()["version"] == 2
        uid = nueva.json()["uuid"]

        editada = api_admin.patch(
            f"{PLANTILLAS}{uid}/", {"parametros": {"requisitos": {"proyecto": True}}}, format="json"
        )
        assert editada.status_code == 200
        assert editada.json()["parametros"]["requisitos"]["proyecto"] is True

        assert api_admin.post(f"{PLANTILLAS}{uid}/activar/").status_code == 200
        vigente.refresh_from_db()
        assert vigente.activa is False
        assert resolver("COMBUSTIBLE")[1].flag("requisitos", "proyecto") is True
        assert api_admin.delete(f"{PLANTILLAS}{vigente.uuid}/").status_code == 200
        assert api_admin.delete(f"{PLANTILLAS}{uid}/").status_code == 200  # tambien la vigente

    def test_aplicable_devuelve_las_reglas_de_un_tipo(self, api_operador):
        r = api_operador.get(f"{PLANTILLAS}aplicable/?categoria=HONORARIOS")
        assert r.status_code == 200
        assert r.json()["plantilla"]["nombre"].startswith("Gasto:")
        assert r.json()["parametros"]["requisitos"]["descripcion"] is True

    def test_ambito_invalido(self, api_admin):
        r = api_admin.post(PLANTILLAS, {"nombre": "Z", "ambito": "NOEXISTE"}, format="json")
        assert r.status_code in (400, 422)

    def test_servicio_versiona_por_nombre(self):
        a = PlantillaGastoService.crear(nombre="Mi regla", ambito="OTROS")
        b = PlantillaGastoService.crear(nombre="Mi regla", ambito="OTROS")
        assert (a.version, b.version) == (1, 2)
        assert ReglasGasto(a.parametros).flag("impuestos", "iva_permitido") is True
