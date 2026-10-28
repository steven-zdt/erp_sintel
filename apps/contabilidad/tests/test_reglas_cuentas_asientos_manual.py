"""
Regresiones de la pasada de flujos de Contabilidad (cuentas, asientos, contabilizar-manual,
plantillas y retenciones por API):

- C-07: cuentas contables se validan (tipo, nivel 1-6, codigo, nombre, padre por id sin ciclos)
  y con movimientos no cambian de codigo ni de tipo.
- C-08: un asiento rechaza montos negativos y no numericos (antes 201 y 500).
- C-09: PATCH de asiento rechaza un estado inventado y cambios de numero / documento origen.
- C-10: contabilizar-manual exige documento existente y cuentas PUC numericas de nivel 6.
- C-11: plantillas y sus lineas validan sus campos; porcentajes de retencion entre 0 y 100.
- C-12: obtener-por-documento con id no numerico es 400 (antes 500).
"""

import datetime as dt

import pytest

from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
    TipoComprobante,
)
from apps.facturas.models import Factura

CUENTAS = "/api/v1/contabilidad/cuentas-contables/"
ASIENTOS = "/api/v1/contabilidad/asientos-contables/"
PLANTILLAS = "/api/v1/contabilidad/plantillas-contables/"


@pytest.fixture
def cuentas(db):
    return (
        CuentaContable.objects.create(codigo="110505", nombre="Caja", tipo="ACTIVO", nivel=6),
        CuentaContable.objects.create(codigo="413505", nombre="Ingresos", tipo="INGRESO", nivel=6),
    )


@pytest.fixture
def periodo(db):
    return PeriodoContable.objects.create(
        periodo="2098-01",
        fecha_inicio=dt.date(2098, 1, 1),
        fecha_fin=dt.date(2098, 1, 31),
        estado="ABIERTO",
    )


def _mov(codigo, debe, haber):
    return {"cuenta_codigo": codigo, "debe": debe, "haber": haber}


@pytest.mark.django_db
class TestCuentasContables:
    @pytest.mark.parametrize(
        "cambio",
        [
            {"codigo": ""},
            {"codigo": "AB 12"},
            {"tipo": "XX"},
            {"nivel": 0},
            {"nivel": 9},
            {"nombre": ""},
            {"cuenta_padre": 99999999},
        ],
    )
    def test_crear_con_datos_invalidos_es_4xx(self, api_admin, cambio):
        cuerpo = {"codigo": "5001", "nombre": "x", "tipo": "GASTO", "nivel": 2, **cambio}
        resp = api_admin.post(CUENTAS, cuerpo, format="json")
        assert 400 <= resp.status_code < 500, resp.content
        assert not CuentaContable.objects.filter(nombre="x").exists()

    def test_crear_con_padre_por_id(self, api_admin):
        padre = api_admin.post(
            CUENTAS, {"codigo": "5", "nombre": "G", "tipo": "GASTO", "nivel": 1}, format="json"
        ).json()
        resp = api_admin.post(
            CUENTAS,
            {
                "codigo": "510506",
                "nombre": "H",
                "tipo": "GASTO",
                "nivel": 6,
                "cuenta_padre": padre["id"],
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        assert CuentaContable.objects.get(codigo="510506").cuenta_padre_id == padre["id"]

    def test_hija_no_puede_tener_nivel_menor_o_igual_al_del_padre(self, api_admin, cuentas):
        resp = api_admin.post(
            CUENTAS,
            {
                "codigo": "11050501",
                "nombre": "H",
                "tipo": "ACTIVO",
                "nivel": 6,
                "cuenta_padre": cuentas[0].id,
            },
            format="json",
        )
        assert 400 <= resp.status_code < 500, resp.content

    def test_cuenta_no_puede_ser_su_propio_padre(self, api_admin, cuentas):
        resp = api_admin.patch(
            f"{CUENTAS}{cuentas[0].uuid}/", {"cuenta_padre": cuentas[0].id}, format="json"
        )
        assert 400 <= resp.status_code < 500, resp.content

    def test_con_movimientos_no_cambia_codigo_ni_tipo(self, api_admin, cuentas):
        asiento = AsientoContable.objects.create(
            numero="C-1", fecha=dt.date(2098, 1, 5), descripcion="x", estado="BORRADOR"
        )
        MovimientoContable.objects.create(
            asiento=asiento, cuenta=cuentas[0], cuenta_codigo="110505", debe=5, haber=0, orden=1
        )
        for cambio in ({"codigo": "110599"}, {"tipo": "PASIVO"}):
            resp = api_admin.patch(f"{CUENTAS}{cuentas[0].uuid}/", cambio, format="json")
            assert resp.status_code == 422, (cambio, resp.content)
        resp = api_admin.patch(
            f"{CUENTAS}{cuentas[0].uuid}/", {"nombre": "Caja general"}, format="json"
        )
        assert resp.status_code == 200, resp.content


@pytest.mark.django_db
class TestAsientosEntradas:
    def _crear(self, api, movs, **extra):
        return api.post(
            ASIENTOS,
            {"fecha": "2098-01-10", "descripcion": "t", "movimientos": movs, **extra},
            format="json",
        )

    def test_monto_negativo_se_rechaza(self, api_admin, cuentas, periodo):
        resp = self._crear(api_admin, [_mov("110505", "-10", "0"), _mov("413505", "0", "-10")])
        assert resp.status_code == 422, resp.content
        assert not AsientoContable.objects.exists()

    def test_monto_no_numerico_es_4xx_no_500(self, api_admin, cuentas, periodo):
        resp = self._crear(api_admin, [_mov("110505", "abc", "0"), _mov("413505", "0", "10")])
        assert 400 <= resp.status_code < 500, resp.content

    def test_estado_inventado_se_rechaza_al_crear_y_al_editar(self, api_admin, cuentas, periodo):
        resp = self._crear(
            api_admin, [_mov("110505", "10", "0"), _mov("413505", "0", "10")], estado="XX"
        )
        assert 400 <= resp.status_code < 500, resp.content
        ok = self._crear(api_admin, [_mov("110505", "10", "0"), _mov("413505", "0", "10")])
        assert ok.status_code == 201, ok.content
        resp = api_admin.patch(f"{ASIENTOS}{ok.json()['uuid']}/", {"estado": "XX"}, format="json")
        assert 400 <= resp.status_code < 500, resp.content
        assert AsientoContable.objects.get(uuid=ok.json()["uuid"]).estado == "BORRADOR"

    def test_numero_y_documento_origen_no_se_cambian(self, api_admin, cuentas, periodo):
        ok = self._crear(api_admin, [_mov("110505", "10", "0"), _mov("413505", "0", "10")])
        uuid, numero = ok.json()["uuid"], ok.json()["numero"]
        for campo, valor in (("numero", "HACK-1"), ("documento_origen_id", 5)):
            resp = api_admin.patch(f"{ASIENTOS}{uuid}/", {campo: valor}, format="json")
            assert 400 <= resp.status_code < 500, (campo, resp.content)
        # reenviar el mismo numero (como hace el formulario) no es un cambio
        resp = api_admin.patch(f"{ASIENTOS}{uuid}/", {"numero": numero}, format="json")
        assert resp.status_code == 200, resp.content


@pytest.mark.django_db
class TestContabilizarManual:
    @pytest.fixture
    def contexto(self, cuentas, periodo):
        tipo = TipoComprobante.objects.create(codigo="CM", nombre="Manual", prefijo="CM")
        factura = Factura.objects.create(
            numero="CM-F1",
            prefijo="CM",
            consecutivo=1,
            tipo="FE",
            naturaleza="VENTA",
            estado="ACEPTADA",
            fecha_emision=dt.date(2098, 1, 10),
            emisor_nit="900123456",
            emisor_razon_social="E",
            receptor_nit="900298074",
            receptor_razon_social="R",
            subtotal=100,
            impuestos=0,
            total=100,
            cufe="cm-cufe-1",
        )
        return {
            "app_label": "facturas",
            "modelo": "Factura",
            "documento_id": factura.id,
            "documento_numero": "CM-F1",
            "tipo_comprobante_id": tipo.id,
            "periodo_uuid": str(periodo.uuid),
            "fecha": "2098-01-10",
            "descripcion": "manual",
            "lineas": [_mov("110505", "100", "0"), _mov("413505", "0", "100")],
        }

    URL = "/api/v1/contabilidad/pendientes/contabilizar-manual/"

    def test_flujo_valido_y_repetido(self, api_admin, contexto):
        assert api_admin.post(self.URL, contexto, format="json").status_code == 201
        assert 400 <= api_admin.post(self.URL, contexto, format="json").status_code < 500

    def test_documento_inexistente(self, api_admin, contexto):
        resp = api_admin.post(self.URL, {**contexto, "documento_id": 99999999}, format="json")
        assert resp.status_code == 422, resp.content

    @pytest.mark.parametrize("codigo", ["ZZ ??", "11"])
    def test_cuenta_no_numerica_o_no_auxiliar(self, api_admin, contexto, codigo):
        lineas = [_mov(codigo, "100", "0"), _mov("413505", "0", "100")]
        resp = api_admin.post(self.URL, {**contexto, "lineas": lineas}, format="json")
        assert resp.status_code == 422, resp.content
        assert not CuentaContable.objects.filter(codigo=codigo).exists()

    def test_abrir_el_formulario_no_crea_plantillas_y_avisa(self, api_admin, contexto):
        from apps.contabilidad.models import PlantillaContable

        resp = api_admin.get(
            "/api/v1/contabilidad/pendientes/render-offcanvas/",
            {"app": "facturas", "modelo": "Factura", "id": contexto["documento_id"]},
        )
        assert resp.status_code == 200, resp.content
        assert not PlantillaContable.objects.exists()
        assert "bloque-plantilla-sugerida" in resp.content.decode()

    def test_sugerir_plantilla_la_crea_borrador_y_se_reutiliza(self, api_admin, contexto):
        from apps.contabilidad.models import PlantillaContable

        cuerpo = {k: contexto[k] for k in ("app_label", "modelo", "documento_id")}
        url = PLANTILLAS + "sugerir-desde-documento/"
        resp = api_admin.post(url, cuerpo, format="json")
        assert resp.status_code == 201, resp.content
        otra = api_admin.post(url, cuerpo, format="json")
        assert otra.status_code == 201
        assert otra.json()["uuid"] == resp.json()["uuid"]
        assert PlantillaContable.objects.filter(activo=False).count() == 1

    def test_sugerir_plantilla_con_id_invalido_es_400(self, api_admin):
        resp = api_admin.post(
            PLANTILLAS + "sugerir-desde-documento/",
            {"app_label": "facturas", "modelo": "Factura", "documento_id": "x"},
            format="json",
        )
        assert resp.status_code == 400


@pytest.mark.django_db
class TestPlantillasYRetenciones:
    def test_plantilla_vacia_se_rechaza(self, api_admin):
        resp = api_admin.post(PLANTILLAS, {}, format="json")
        assert 400 <= resp.status_code < 500, resp.content

    def test_plantilla_tipo_invalido_se_rechaza(self, api_admin):
        resp = api_admin.post(PLANTILLAS, {"nombre": "x", "tipo_transaccion": "ZZZ"}, format="json")
        assert 400 <= resp.status_code < 500, resp.content

    def test_linea_con_porcentaje_fuera_de_rango_o_cuenta_no_auxiliar(self, api_admin, cuentas):
        p = api_admin.post(PLANTILLAS, {"nombre": "V", "tipo_transaccion": "VENTA"}, format="json")
        assert p.status_code == 201, p.content
        url = f"{PLANTILLAS}{p.json()['uuid']}/lineas/"
        for cuerpo in (
            {"cuenta_contable": cuentas[0].id, "porcentaje_aplicar": "150"},
            {"cuenta_contable": cuentas[0].id, "porcentaje_aplicar": "abc"},
            {"cuenta_contable": cuentas[0].id, "naturaleza": "XX"},
            {"cuenta_contable": 99999999},
        ):
            assert 400 <= api_admin.post(url, cuerpo, format="json").status_code < 500, cuerpo
        assert (
            api_admin.post(url, {"cuenta_contable": cuentas[0].id}, format="json").status_code
            == 201
        )

    def test_configuracion_con_porcentaje_fuera_de_rango(self, api_admin):
        cuerpo = {
            "tipo_tercero": "PROVEEDOR",
            "nit_tercero": "97000001",
            "tipo_retencion": "RETEFUENTE",
            "naturaleza": "COMPRA",
        }
        url = "/api/v1/contabilidad/configuraciones-retenciones/"
        for pct in ("150", "-3"):
            resp = api_admin.post(url, {**cuerpo, "porcentaje_por_defecto": pct}, format="json")
            assert 400 <= resp.status_code < 500, (pct, resp.content)
        resp = api_admin.post(url, {**cuerpo, "porcentaje_por_defecto": "4"}, format="json")
        assert resp.status_code == 201, resp.content

    def test_obtener_por_documento_id_no_numerico_es_400(self, api_admin):
        resp = api_admin.get(
            "/api/v1/contabilidad/retenciones/obtener-por-documento/",
            {"app": "gastos", "modelo": "X", "id": "abc"},
        )
        assert resp.status_code == 400, resp.content


@pytest.mark.django_db
class TestPlantillasPorClase:
    def _crear(self, api_admin, clase, activo=True, tipo="GASTO"):
        return api_admin.post(
            PLANTILLAS,
            {"nombre": f"P {clase}", "tipo_transaccion": tipo, "clase": clase, "activo": activo},
            format="json",
        )

    def test_una_activa_por_tipo_y_clase(self, api_admin):
        assert self._crear(api_admin, "Arriendo").status_code == 201
        r = self._crear(api_admin, "PILA")
        assert r.status_code == 201, r.content
        assert 400 <= self._crear(api_admin, "Arriendo").status_code < 500
        assert self._crear(api_admin, "Arriendo", activo=False).status_code == 201

    def test_duplicar_copia_lineas_como_borrador(self, api_admin, cuentas):
        from apps.contabilidad.models import LineaPlantilla, PlantillaContable

        origen = PlantillaContable.objects.create(
            nombre="Origen", tipo_transaccion="GASTO", clase="Arriendo", activo=True
        )
        LineaPlantilla.objects.create(
            plantilla=origen,
            cuenta_contable=cuentas[0],
            naturaleza="DEBE",
            origen_valor="SALDO_BASE",
            orden=1,
        )
        resp = api_admin.post(f"{PLANTILLAS}{origen.uuid}/duplicar/")
        assert resp.status_code == 201, resp.content
        copia = PlantillaContable.objects.get(uuid=resp.json()["uuid"])
        assert copia.activo is False and copia.clase == "Arriendo"
        assert copia.lineas.count() == 1
        assert PlantillaContable.objects.filter(activo=True).count() == 1
