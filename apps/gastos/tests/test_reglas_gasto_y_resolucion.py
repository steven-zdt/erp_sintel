"""
Regresiones del Lote 3 de plan_accion_logicanegocio.md (Gastos):

- G-01: un `movimiento_inventario_uuid` inexistente es un 400, no un 500.
- G-02: un gasto anulado no se edita.
- G-03: PUT/PATCH de una resolucion DIAN guardan (antes respondian 200 sin guardar); con
  documentos emitidos no se cambia su numeracion ni se recorta el rango; una sola vigente.
"""

import uuid
from decimal import Decimal

import pytest

from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor

GASTOS = "/api/v1/gastos/"
RESOLUCIONES = "/api/v1/gastos/resoluciones/"


@pytest.fixture
def resolucion(db):
    return ResolucionDIAN.objects.create(
        numero_resolucion="RES-G-1",
        prefijo="DS",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion="2026-01-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2027-01-01",
        vigente=True,
    )


@pytest.fixture
def proveedor(db):
    return Proveedor.objects.create(
        razon_social="Proveedor Gastos",
        numero_documento="900222333",
        tipo_documento="NIT",
        activo=True,
    )


def _payload_gasto(resolucion, proveedor, **doc):
    return {
        "descripcion": "gasto de prueba",
        "documento_soporte": {
            "resolucion": resolucion.id,
            "fecha": "2026-05-07",
            "proveedor": proveedor.id,
            "numero_documento_proveedor": "FACT-1",
            "subtotal": 100000.0,
            **doc,
        },
    }


@pytest.mark.django_db
class TestGasto:
    def test_movimiento_inventario_inexistente_da_400(self, api_admin, resolucion, proveedor):
        resp = api_admin.post(
            GASTOS,
            _payload_gasto(resolucion, proveedor, movimiento_inventario_uuid=str(uuid.uuid4())),
            format="json",
        )

        assert resp.status_code in (400, 422), resp.content
        assert "movimiento_inventario_uuid" in resp.text
        assert not DocumentoSoporte.objects.exists()

    def test_gasto_anulado_no_se_edita(self, api_admin, resolucion, proveedor):
        resp = api_admin.post(GASTOS, _payload_gasto(resolucion, proveedor), format="json")
        assert resp.status_code == 201, resp.content
        gasto = DocumentoSoporte.objects.get(id=resp.json()["id"])
        DocumentoSoporte.objects.filter(pk=gasto.pk).update(anulado=True)

        resp = api_admin.patch(
            f"{GASTOS}{gasto.uuid}/", {"descripcion": "cambio sobre anulado"}, format="json"
        )

        assert 400 <= resp.status_code < 500, resp.content
        gasto.refresh_from_db()
        assert gasto.descripcion != "cambio sobre anulado"

    def test_gasto_vigente_si_se_edita(self, api_admin, resolucion, proveedor):
        resp = api_admin.post(GASTOS, _payload_gasto(resolucion, proveedor), format="json")
        gasto = DocumentoSoporte.objects.get(id=resp.json()["id"])

        resp = api_admin.patch(f"{GASTOS}{gasto.uuid}/", {"descripcion": "editado"}, format="json")

        assert resp.status_code == 200, resp.content
        gasto.refresh_from_db()
        assert gasto.descripcion == "editado"


@pytest.mark.django_db
class TestEdicionDeResolucion:
    def test_patch_guarda_los_cambios(self, api_admin, resolucion):
        resp = api_admin.patch(
            f"{RESOLUCIONES}{resolucion.uuid}/", {"clave_tecnica": "CLAVE-NUEVA"}, format="json"
        )

        assert resp.status_code == 200, resp.content
        resolucion.refresh_from_db()
        assert resolucion.clave_tecnica == "CLAVE-NUEVA"
        assert resp.json()["clave_tecnica"] == "CLAVE-NUEVA"

    def test_put_del_formulario_guarda(self, api_admin, resolucion):
        resp = api_admin.put(
            f"{RESOLUCIONES}{resolucion.uuid}/",
            {
                "numero_resolucion": "RES-G-1",
                "prefijo": "DX",
                "rango_desde": 1,
                "rango_hasta": 500,
                "fecha_resolucion": "2026-01-01",
                "fecha_inicio": "2026-01-01",
                "fecha_fin": "2027-06-30",
                "clave_tecnica": "",
                "vigente": True,
            },
            format="json",
        )

        assert resp.status_code == 200, resp.content
        resolucion.refresh_from_db()
        assert (resolucion.prefijo, resolucion.rango_hasta) == ("DX", 500)
        assert str(resolucion.fecha_fin) == "2027-06-30"

    def test_rangos_y_fechas_incoherentes_se_rechazan(self, api_admin, resolucion):
        url = f"{RESOLUCIONES}{resolucion.uuid}/"

        malo_rango = api_admin.patch(url, {"rango_hasta": 1}, format="json")
        malas_fechas = api_admin.patch(url, {"fecha_fin": "2025-12-31"}, format="json")

        assert 400 <= malo_rango.status_code < 500, malo_rango.content
        assert 400 <= malas_fechas.status_code < 500, malas_fechas.content
        resolucion.refresh_from_db()
        assert resolucion.rango_hasta == 100

    def test_con_documentos_no_cambia_la_numeracion_ni_se_recorta_el_rango(
        self, api_admin, resolucion, proveedor
    ):
        for n in (1, 2, 3):
            DocumentoSoporte.objects.create(
                resolucion_dian=resolucion,
                consecutivo=n,
                proveedor=proveedor,
                fecha="2026-05-07",
                numero_documento_proveedor=f"F-{n}",
                subtotal=Decimal("1000"),
                total=Decimal("1000"),
            )
        url = f"{RESOLUCIONES}{resolucion.uuid}/"

        for cuerpo in ({"prefijo": "ZZ"}, {"rango_desde": 2}, {"numero_resolucion": "OTRA"}):
            resp = api_admin.patch(url, cuerpo, format="json")
            assert 400 <= resp.status_code < 500, (cuerpo, resp.content)
        recorte = api_admin.patch(url, {"rango_hasta": 2}, format="json")
        assert 400 <= recorte.status_code < 500, recorte.content

        ampliar = api_admin.patch(url, {"rango_hasta": 200}, format="json")
        assert ampliar.status_code == 200, ampliar.content
        resolucion.refresh_from_db()
        assert (resolucion.prefijo, resolucion.rango_hasta) == ("DS", 200)

    def test_numero_duplicado_se_rechaza(self, api_admin, resolucion):
        ResolucionDIAN.objects.create(
            numero_resolucion="RES-G-2",
            prefijo="D2",
            rango_desde=1,
            rango_hasta=10,
            fecha_resolucion="2026-01-01",
            fecha_inicio="2026-01-01",
            fecha_fin="2027-01-01",
            vigente=False,
        )

        resp = api_admin.patch(
            f"{RESOLUCIONES}{resolucion.uuid}/", {"numero_resolucion": "RES-G-2"}, format="json"
        )

        assert 400 <= resp.status_code < 500, resp.content

    def test_marcar_vigente_desmarca_a_las_demas(self, api_admin, resolucion):
        otra = ResolucionDIAN.objects.create(
            numero_resolucion="RES-G-3",
            prefijo="D3",
            rango_desde=1,
            rango_hasta=10,
            fecha_resolucion="2026-01-01",
            fecha_inicio="2026-01-01",
            fecha_fin="2027-01-01",
            vigente=False,
        )

        resp = api_admin.patch(f"{RESOLUCIONES}{otra.uuid}/", {"vigente": True}, format="json")

        assert resp.status_code == 200, resp.content
        resolucion.refresh_from_db()
        otra.refresh_from_db()
        assert (otra.vigente, resolucion.vigente) == (True, False)

    def test_visor_no_edita(self, api_visor, resolucion):
        url = f"{RESOLUCIONES}{resolucion.uuid}/"

        assert api_visor.patch(url, {"clave_tecnica": "x"}, format="json").status_code == 403
        assert api_visor.put(url, {}, format="json").status_code == 403
