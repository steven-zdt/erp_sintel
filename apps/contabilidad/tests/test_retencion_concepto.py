"""
Concepto de la retencion en la fuente: `retenciones/clasificar/` (solo ADMIN, solo cambia `concepto`) y su
efecto en `reporte-retenciones` (`por_concepto`, `sin_clasificar`).
"""

from decimal import Decimal

import pytest

from apps.contabilidad.models import AsientoContable, Retencion
from apps.contabilidad.services.retenciones_service import RetencionesService

CLASIFICAR = "/api/v1/contabilidad/retenciones/clasificar/"
REPORTE = "/api/v1/contabilidad/asientos-contables/reporte-retenciones/"


def _ret(n, porcentaje, monto, *, fecha="2026-09-10", tipo="RETEFUENTE", naturaleza="COMPRA"):
    asiento = AsientoContable.objects.create(
        numero=f"CN-{n}", fecha=fecha, descripcion="x", estado="APROBADO"
    )
    return Retencion.objects.create(
        tipo=tipo,
        porcentaje=Decimal(porcentaje),
        base=Decimal(monto) * 10,
        monto=Decimal(monto),
        documento_origen_app="gastos",
        documento_origen_modelo="DocumentoSoporte",
        documento_origen_id=n,
        asiento_contable=asiento,
        naturaleza=naturaleza,
    )


@pytest.mark.django_db
class TestClasificarRetenciones:
    def test_por_tarifa_solo_toca_el_concepto(self, api_admin):
        a = _ret(1, "11.00", "110000")
        b = _ret(2, "11.00", "55000")
        c = _ret(3, "4.00", "20000")

        r = api_admin.post(CLASIFICAR, {"concepto": "HONORARIOS", "porcentaje": "11.00"})

        assert r.status_code == 200, r.content
        assert r.json() == {"actualizadas": 2}
        for x in (a, b, c):
            x.refresh_from_db()
        assert (a.concepto, b.concepto, c.concepto) == ("HONORARIOS", "HONORARIOS", "")
        assert (a.monto, a.base, a.porcentaje) == (
            Decimal("110000"),
            Decimal("1100000"),
            Decimal("11"),
        )

    def test_no_pisa_lo_ya_clasificado_salvo_que_se_pida(self, api_admin):
        a = _ret(1, "4.00", "1000")
        api_admin.post(CLASIFICAR, {"concepto": "SERVICIOS", "porcentaje": "4.00"})

        sin_pisar = api_admin.post(CLASIFICAR, {"concepto": "COMPRAS", "porcentaje": "4.00"})
        pisando = api_admin.post(
            CLASIFICAR,
            {"concepto": "COMPRAS", "porcentaje": "4.00", "solo_sin_clasificar": False},
        )

        a.refresh_from_db()
        assert sin_pisar.json()["actualizadas"] == 0
        assert pisando.json()["actualizadas"] == 1
        assert a.concepto == "COMPRAS"

    def test_por_uuids_y_rango_de_fechas(self, api_admin):
        septiembre = _ret(1, "4.00", "100", fecha="2026-09-10")
        octubre = _ret(2, "4.00", "100", fecha="2026-10-10")

        r = api_admin.post(
            CLASIFICAR,
            {
                "concepto": "SERVICIOS",
                "porcentaje": "4.00",
                "fecha_inicio": "2026-10-01",
                "fecha_fin": "2026-10-31",
            },
        )
        por_uuid = api_admin.post(
            CLASIFICAR, {"concepto": "COMPRAS", "uuids": [str(septiembre.uuid)]}
        )

        septiembre.refresh_from_db()
        octubre.refresh_from_db()
        assert r.json()["actualizadas"] == 1 and octubre.concepto == "SERVICIOS"
        assert por_uuid.json()["actualizadas"] == 1 and septiembre.concepto == "COMPRAS"

    def test_solo_retefuente_y_nunca_reversadas(self, api_admin):
        reteiva = _ret(1, "15.00", "300", tipo="RETEIVA")
        reversada = _ret(2, "4.00", "100")
        Retencion.objects.filter(pk=reversada.pk).update(reversada=True)

        api_admin.post(CLASIFICAR, {"concepto": "SERVICIOS", "porcentaje": "15.00"})
        api_admin.post(CLASIFICAR, {"concepto": "SERVICIOS", "porcentaje": "4.00"})

        reteiva.refresh_from_db()
        reversada.refresh_from_db()
        assert reteiva.concepto == "" and reversada.concepto == ""

    def test_validaciones_y_permisos(self, api_admin, api_operador, api_visor):
        assert (
            api_admin.post(CLASIFICAR, {"concepto": "INVENTADO", "porcentaje": "4"}).status_code
            == 400
        )
        assert api_admin.post(CLASIFICAR, {"concepto": "SERVICIOS"}).status_code == 400
        assert (
            api_admin.post(
                CLASIFICAR,
                {"concepto": "SERVICIOS", "porcentaje": "4", "fecha_inicio": "2026-01-01"},
            ).status_code
            == 400
        )
        for cliente in (api_operador, api_visor):
            r = cliente.post(CLASIFICAR, {"concepto": "SERVICIOS", "porcentaje": "4"})
            assert r.status_code == 403

    def test_el_servicio_ignora_concepto_en_retenciones_que_no_son_retefuente(self, db):
        r = RetencionesService.crear_retencion(
            tipo="RETEIVA",
            porcentaje=Decimal("15"),
            base=Decimal("100"),
            documento_origen_app="gastos",
            documento_origen_modelo="DocumentoSoporte",
            documento_origen_id=99,
            naturaleza="COMPRA",
            concepto="SERVICIOS",
        )
        assert r.concepto == ""


@pytest.mark.django_db
def test_el_reporte_agrupa_por_concepto_y_cuenta_las_sin_clasificar(api_admin):
    _ret(1, "11.00", "110000")
    _ret(2, "4.00", "20000")
    _ret(3, "4.00", "10000")
    api_admin.post(CLASIFICAR, {"concepto": "HONORARIOS", "porcentaje": "11.00"})

    rtf = api_admin.get(REPORTE, {"periodo": "2026-09"}).json()["practicadas"]["RETEFUENTE"]

    por = {c["concepto"]: c for c in rtf["por_concepto"]}
    assert por["HONORARIOS"]["monto"] == "110000.00"
    assert por["SIN_CLASIFICAR"]["monto"] == "30000.00"
    assert por["SIN_CLASIFICAR"]["documentos"] == 2
    assert rtf["sin_clasificar"] == 2
    assert rtf["monto"] == "140000.00"
