"""
Pasada de flujos de Gastos (plan_accion_logicanegocio.md): reglas del documento soporte emitido.

- No se crea un gasto con fecha en un periodo contable cerrado (editar y anular ya lo bloqueaban).
- Los datos que fijaron numeracion, retenciones y total (proveedor, resolucion, fecha, subtotal) no
  se cambian por PATCH: se rechaza con el motivo en vez de responder 200 y descartarlos; el
  formulario de edicion con esos datos sin cambios sigue funcionando.
- Un movimiento de inventario inexistente se rechaza tambien al editar.
- Un gasto ya contabilizado no cambia de categoria contable ni se elimina.
- Anular reversa las retenciones (neto cero, el detalle las muestra en cero); eliminar no deja
  retenciones huerfanas.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.contabilidad.models import (
    AsientoContable,
    ConfiguracionRetenciones,
    PeriodoContable,
    Retencion,
)
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor

GASTOS = "/api/v1/gastos/"


@pytest.fixture
def resolucion(db):
    return ResolucionDIAN.objects.create(
        numero_resolucion="RES-EM-1",
        prefijo="DS",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion="2026-01-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2027-01-01",
    )


@pytest.fixture
def proveedor(db):
    prov = Proveedor.objects.create(
        razon_social="Proveedor emitido",
        numero_documento="900555111",
        tipo_documento="NIT",
        activo=True,
    )
    for tipo, pct in (("RETEFUENTE", "4.00"), ("RETEICA", "1.10")):
        ConfiguracionRetenciones.objects.create(
            tipo_tercero="PROVEEDOR",
            nit_tercero="900555111",
            tipo_retencion=tipo,
            porcentaje_por_defecto=Decimal(pct),
            naturaleza="COMPRA",
        )
    return prov


@pytest.fixture
def otro_proveedor(db):
    return Proveedor.objects.create(
        razon_social="Otro proveedor",
        numero_documento="900555222",
        tipo_documento="NIT",
        activo=True,
    )


def _crear(api, resolucion, proveedor, **extra):
    resp = api.post(
        GASTOS,
        {
            "resolucion_dian": resolucion.id,
            "proveedor": proveedor.id,
            "fecha": "2026-05-07",
            "numero_documento_proveedor": "F-1",
            "subtotal": "1000000",
            "descripcion": "gasto",
            "categoria_contable": "SERVICIOS_PROFESIONALES",
            **extra,
        },
        format="json",
    )
    return resp


@pytest.mark.django_db
class TestCreacion:
    def test_periodo_cerrado_rechaza_crear(self, api_admin, resolucion, proveedor):
        PeriodoContable.objects.create(
            periodo="2026-05",
            fecha_inicio=dt.date(2026, 5, 1),
            fecha_fin=dt.date(2026, 5, 31),
            estado="CERRADO",
        )

        resp = _crear(api_admin, resolucion, proveedor)

        assert resp.status_code == 400, resp.content
        assert "CERRADO" in resp.text
        assert not DocumentoSoporte.objects.exists()

    def test_periodo_abierto_permite_crear_y_calcula_el_neto(
        self, api_admin, resolucion, proveedor
    ):
        PeriodoContable.objects.create(
            periodo="2026-05",
            fecha_inicio=dt.date(2026, 5, 1),
            fecha_fin=dt.date(2026, 5, 31),
            estado="ABIERTO",
        )

        resp = _crear(api_admin, resolucion, proveedor)

        assert resp.status_code == 201, resp.content
        datos = resp.json()
        assert Decimal(datos["total_retefuente"]) == Decimal("40000.00")
        assert Decimal(datos["total_reteica"]) == Decimal("11000.00")
        assert Decimal(datos["total"]) == Decimal("949000.00")


@pytest.mark.django_db
class TestEdicionDeDocumentoEmitido:
    @pytest.fixture
    def gasto(self, api_admin, resolucion, proveedor):
        resp = _crear(api_admin, resolucion, proveedor)
        assert resp.status_code == 201, resp.content
        return DocumentoSoporte.objects.get(id=resp.json()["id"])

    @pytest.mark.parametrize(
        ("campo", "valor"),
        [
            ("subtotal", "5"),
            ("fecha", "2026-05-08"),
            ("proveedor", "__otro__"),
            ("resolucion_dian", 0),
        ],
    )
    def test_cambiar_datos_emitidos_se_rechaza(
        self, api_admin, gasto, otro_proveedor, campo, valor
    ):
        if valor == "__otro__":
            valor = otro_proveedor.id
        if campo == "resolucion_dian":
            valor = ResolucionDIAN.objects.create(
                numero_resolucion="RES-EM-2",
                prefijo="DT",
                rango_desde=1,
                rango_hasta=10,
                fecha_resolucion="2026-01-01",
                fecha_inicio="2026-01-01",
                fecha_fin="2027-01-01",
            ).id

        resp = api_admin.patch(f"{GASTOS}{gasto.uuid}/", {campo: valor}, format="json")

        assert resp.status_code == 400, resp.content
        assert campo in resp.text
        gasto.refresh_from_db()
        assert gasto.subtotal == Decimal("1000000.00")
        assert str(gasto.fecha) == "2026-05-07"

    def test_el_formulario_con_los_datos_sin_cambios_se_acepta(
        self, api_admin, gasto, proveedor, resolucion
    ):
        resp = api_admin.patch(
            f"{GASTOS}{gasto.uuid}/",
            {
                "resolucion_dian": resolucion.id,
                "fecha": "2026-05-07",
                "proveedor": proveedor.id,
                "numero_documento_proveedor": "F-1",
                "categoria_contable": "SERVICIOS_PROFESIONALES",
                "descripcion": "editada desde el formulario",
                "subtotal": 1000000,
                "total": 949000,
                "movimiento_inventario_uuid": None,
                "proyecto_uuid": None,
                "facturable": True,
            },
            format="json",
        )

        assert resp.status_code == 200, resp.content
        gasto.refresh_from_db()
        assert gasto.descripcion == "editada desde el formulario"
        assert gasto.facturable is True

    def test_movimiento_inventario_inexistente_se_rechaza_al_editar(self, api_admin, gasto):
        resp = api_admin.patch(
            f"{GASTOS}{gasto.uuid}/",
            {"movimiento_inventario_uuid": "00000000-0000-0000-0000-000000000000"},
            format="json",
        )

        assert resp.status_code == 400, resp.content
        assert "movimiento_inventario_uuid" in resp.text


@pytest.mark.django_db
class TestGastoContabilizado:
    @pytest.fixture
    def gasto(self, api_admin, resolucion, proveedor):
        gasto = DocumentoSoporte.objects.get(
            id=_crear(api_admin, resolucion, proveedor).json()["id"]
        )
        AsientoContable.objects.create(
            numero="ASI-G-1",
            fecha=dt.date(2026, 5, 7),
            descripcion="asiento del gasto",
            estado="BORRADOR",
            documento_origen_app="gastos",
            documento_origen_modelo="DocumentoSoporte",
            documento_origen_id=gasto.id,
        )
        return gasto

    def test_no_cambia_de_categoria_contable(self, api_admin, gasto):
        resp = api_admin.patch(
            f"{GASTOS}{gasto.uuid}/", {"categoria_contable": "COMBUSTIBLE"}, format="json"
        )

        assert resp.status_code == 400, resp.content
        gasto.refresh_from_db()
        assert gasto.categoria_contable == "SERVICIOS_PROFESIONALES"

    def test_si_admite_cambios_que_no_afectan_la_contabilidad(self, api_admin, gasto):
        resp = api_admin.patch(
            f"{GASTOS}{gasto.uuid}/", {"descripcion": "nueva nota"}, format="json"
        )

        assert resp.status_code == 200, resp.content

    def test_gasto_contabilizado_no_se_anula(self, api_admin, gasto):
        """G-10 (Lote 5): con el asiento vigente la anulacion se rechaza."""
        resp = api_admin.post(f"{GASTOS}{gasto.uuid}/anular/", {"motivo": "error"}, format="json")
        assert resp.status_code == 400, resp.content
        assert "asiento" in resp.content.decode().lower()
        gasto.refresh_from_db()
        assert gasto.anulado is False

    def test_eliminar_un_contabilizado_borra_su_asiento(self, api_admin, gasto):
        resp = api_admin.delete(f"{GASTOS}{gasto.uuid}/")

        assert resp.status_code == 200, resp.content
        assert not DocumentoSoporte.objects.filter(pk=gasto.pk).exists()
        assert not AsientoContable.objects.filter(numero="ASI-G-1").exists()


@pytest.mark.django_db
class TestAnularYEliminar:
    @pytest.fixture
    def gasto(self, api_admin, resolucion, proveedor):
        return DocumentoSoporte.objects.get(
            id=_crear(api_admin, resolucion, proveedor).json()["id"]
        )

    def _retenciones(self, gasto):
        return Retencion.objects.filter(
            documento_origen_app="gastos",
            documento_origen_modelo="DocumentoSoporte",
            documento_origen_id=gasto.id,
        )

    def test_anular_reversa_las_retenciones(self, api_admin, gasto):
        assert self._retenciones(gasto).count() == 2

        resp = api_admin.post(
            f"{GASTOS}{gasto.uuid}/anular/", {"motivo": "duplicado"}, format="json"
        )

        assert resp.status_code == 200, resp.content
        neto = sum((r.monto for r in self._retenciones(gasto)), Decimal("0"))
        assert neto == 0
        detalle = api_admin.get(f"{GASTOS}{gasto.uuid}/").json()
        assert Decimal(detalle["total_retefuente"]) == 0
        assert Decimal(detalle["total_reteica"]) == 0

    def test_eliminar_un_anulado_no_deja_retenciones_huerfanas(self, api_admin, gasto):
        api_admin.post(f"{GASTOS}{gasto.uuid}/anular/", {"motivo": "duplicado"}, format="json")

        resp = api_admin.delete(f"{GASTOS}{gasto.uuid}/")

        assert resp.status_code == 200, resp.content
        assert not DocumentoSoporte.objects.filter(pk=gasto.pk).exists()
        assert not self._retenciones(gasto).exists()

    def test_eliminar_un_gasto_activo_se_lleva_sus_retenciones(self, api_admin, gasto):
        assert api_admin.delete(f"{GASTOS}{gasto.uuid}/").status_code == 200
        assert not DocumentoSoporte.objects.filter(pk=gasto.pk).exists()
        assert not self._retenciones(gasto).exists()

    def test_visor_no_anula_ni_elimina(self, api_visor, gasto):
        assert (
            api_visor.post(
                f"{GASTOS}{gasto.uuid}/anular/", {"motivo": "x"}, format="json"
            ).status_code
            == 403
        )
        assert api_visor.delete(f"{GASTOS}{gasto.uuid}/").status_code == 403
