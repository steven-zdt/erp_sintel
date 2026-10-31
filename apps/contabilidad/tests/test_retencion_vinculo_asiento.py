"""
Vinculo retencion -> asiento (hallazgo 2026-10-31).

Hasta esa fecha el Contabilizador nunca llenaba `Retencion.asiento_contable`, y el reporte del F-350
(`retenciones_declaracion_selector`) y la clasificacion por rango de fechas solo miraban esa FK: en produccion
las retenciones salian en $0. Ahora las consultas encuentran el asiento por el documento de origen cuando la
FK esta vacia, y el Contabilizador vincula las retenciones del documento al crear su asiento.
"""

from datetime import date
from decimal import Decimal

import pytest

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from apps.contabilidad.models import AsientoContable, PeriodoContable, ReglaContable, Retencion
from apps.contabilidad.services.retenciones_service import RetencionesService
from apps.contabilidad.services.selectors import retenciones_declaracion_selector

APP, MODELO = "facturas", "Factura"


def _asiento(doc_id, *, fecha="2026-05-06", estado="APROBADO", reversado=False):
    return AsientoContable.objects.create(
        numero=f"VA-{doc_id}-{estado}-{reversado}",
        fecha=fecha,
        descripcion="x",
        estado=estado,
        documento_origen_app=APP,
        documento_origen_modelo=MODELO,
        documento_origen_id=doc_id,
        documento_origen_reversado=reversado,
    )


def _retencion(doc_id, tipo="RETEIVA", monto="40000", porcentaje="15.00"):
    return Retencion.objects.create(
        tipo=tipo,
        porcentaje=Decimal(porcentaje),
        base=Decimal(monto) * 10,
        monto=Decimal(monto),
        documento_origen_app=APP,
        documento_origen_modelo=MODELO,
        documento_origen_id=doc_id,
        naturaleza="COMPRA",
    )


@pytest.mark.django_db
class TestReporteSinVinculo:
    def test_retencion_sin_fk_cuenta_por_el_asiento_aprobado_de_su_documento(self):
        _asiento(263)
        _retencion(263)

        datos = retenciones_declaracion_selector(date(2026, 5, 1), date(2026, 5, 31))

        assert datos["practicadas"]["RETEIVA"]["monto"] == Decimal("40000")

    def test_no_cuenta_si_el_asiento_no_esta_aprobado_esta_fuera_del_mes_o_reversado(self):
        _asiento(1, estado="BORRADOR")
        _retencion(1)
        _asiento(2, fecha="2026-06-02")
        _retencion(2)
        _asiento(3, reversado=True)
        _retencion(3)

        datos = retenciones_declaracion_selector(date(2026, 5, 1), date(2026, 5, 31))

        assert not datos["practicadas"]["RETEIVA"]["monto"]

    def test_la_fk_sigue_mandando_cuando_existe(self):
        propio = AsientoContable.objects.create(
            numero="VA-FK", fecha="2026-04-08", descripcion="x", estado="APROBADO"
        )
        _asiento(5)  # asiento de mayo del mismo documento: no debe arrastrarla a mayo
        r = _retencion(5)
        Retencion.objects.filter(pk=r.pk).update(asiento_contable=propio)

        mayo = retenciones_declaracion_selector(date(2026, 5, 1), date(2026, 5, 31))
        abril = retenciones_declaracion_selector(date(2026, 4, 1), date(2026, 4, 30))

        assert not mayo["practicadas"]["RETEIVA"]["monto"]
        assert abril["practicadas"]["RETEIVA"]["monto"] == Decimal("40000")


@pytest.mark.django_db
def test_clasificar_por_rango_encuentra_retenciones_sin_fk():
    _asiento(10)
    r = _retencion(10, tipo="RETEFUENTE", monto="11000", porcentaje="11.00")

    n = RetencionesService.clasificar_retenciones(
        "HONORARIOS",
        porcentaje=Decimal("11.00"),
        fecha_inicio=date(2026, 5, 1),
        fecha_fin=date(2026, 5, 31),
    )

    r.refresh_from_db()
    assert n == 1 and r.concepto == "HONORARIOS"


@pytest.mark.django_db
def test_contabilizador_vincula_las_retenciones_del_documento():
    PeriodoContable.objects.create(
        periodo="2026-05",
        fecha_inicio=date(2026, 5, 1),
        fecha_fin=date(2026, 5, 31),
        estado="ABIERTO",
    )
    ReglaContable.objects.create(
        tipo_transaccion="COMPRA_GASTO", concepto="GASTO_VA", cuenta_codigo="519595", activo=True
    )
    ReglaContable.objects.create(
        tipo_transaccion="COMPRA_GASTO", concepto="PASIVO_VA", cuenta_codigo="220505", activo=True
    )
    propia = _retencion(20)
    ajena = _retencion(21)
    dto = TransaccionEconomica(
        tipo=TipoTransaccion.COMPRA_GASTO,
        fecha=date(2026, 5, 6),
        descripcion="Compra VA",
        tercero=TerceroSnapshot(
            tipo=TipoTercero.PROVEEDOR, id_origen=1, nit="900111222", razon_social="PROV"
        ),
        lineas=[
            LineaTransaccion(concepto="GASTO_VA", monto=Decimal("100"), lado="DEBE"),
            LineaTransaccion(concepto="PASIVO_VA", monto=Decimal("100"), lado="HABER"),
        ],
        documento_origen=DocumentoOrigen(app_label=APP, modelo=MODELO, id=20, numero="FC-20"),
    )

    asiento = Contabilizador().contabilizar(dto)

    propia.refresh_from_db()
    ajena.refresh_from_db()
    assert propia.asiento_contable_id == asiento.id
    assert ajena.asiento_contable_id is None
