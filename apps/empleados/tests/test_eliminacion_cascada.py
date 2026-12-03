"""
Eliminacion en cascada de nomina (decision del usuario 2026-11-30): borra el registro en cualquier estado
con todo lo suyo y su contabilidad, anuncia antes lo que va a borrar, guarda una copia, avisa lo pagado o
aceptado por la DIAN, anota los meses cerrados y devuelve los saldos de prestamo. Solo ADMIN.
"""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from django.utils import timezone

from apps.contabilidad.models import AsientoContable, MovimientoContable, PeriodoContable
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.contabilidad.tests.test_fase3_integracion_semilla import _sembrar_catalogos
from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    LiquidacionPrestacion,
    PeriodoNomina,
    ResolucionDIAN,
    TransmisionNominaDIAN,
)
from apps.empleados.tests.test_anular_contabilizada import _con_asiento

BASE = "/api/v1/empleados/"
CONTRATO = BASE + "contratos/{}/"
NOMINA = BASE + "devengos/{}/"
LIQUIDACION = BASE + "liquidaciones-prestaciones/{}/"


def _previa(api, url):
    r = api.get(url + "vista-previa-eliminacion/")
    assert r.status_code == 200, r.content
    return r.json(), {x["modelo"]: x["cantidad"] for x in r.json()["registros"]}


@pytest.mark.django_db
def test_nomina_pagada_se_borra_con_su_asiento_y_queda_copia(api_admin, empresa, settings):
    devengo, asiento = _con_asiento()
    url = NOMINA.format(devengo.uuid)
    previa, cantidades = _previa(api_admin, url)
    assert cantidades["contabilidad.AsientoContable"] == 1
    assert cantidades["contabilidad.MovimientoContable"] == 2
    assert previa["registros"][0]["modelo"] == "empleados.Devengo"
    # la vista previa no borra ni deja copia
    assert Devengo.objects.filter(pk=devengo.pk).exists() and AsientoContable.objects.count() == 1
    assert not list(Path(settings.PRIVATE_MEDIA_ROOT).glob("eliminados/*"))

    r = api_admin.delete(url)

    assert r.status_code == 200, r.content
    assert r.json()["total"] == previa["total"]
    assert not Devengo.objects.filter(pk=devengo.pk).exists()
    assert AsientoContable.objects.count() == 0 and MovimientoContable.objects.count() == 0
    ruta = Path(settings.PRIVATE_MEDIA_ROOT) / "eliminados" / r.json()["copia"]
    modelos = [o["model"] for o in json.loads(ruta.read_text(encoding="utf-8"))["objetos"]]
    assert modelos.count("contabilidad.movimientocontable") == 2
    assert "contabilidad.asientocontable" in modelos and "empleados.devengo" in modelos


@pytest.mark.django_db
def test_contrato_se_borra_con_nominas_liquidaciones_y_asientos(api_admin, empresa):
    devengo, _ = _con_asiento()
    contrato = devengo.contrato
    LiquidacionPrestacion.objects.create(
        empleado=devengo.empleado,
        contrato=contrato,
        tipo_liquidacion="PRIMA",
        fecha_corte="2026-01-31",
        dias_base_calculo=30,
        base_salarial=Decimal("2000000"),
        valor_total=Decimal("100000"),
    )
    url = CONTRATO.format(contrato.uuid)
    _, cantidades = _previa(api_admin, url)
    assert cantidades["empleados.Devengo"] == 1
    assert cantidades["empleados.LiquidacionPrestacion"] == 1

    r = api_admin.delete(url)

    assert r.status_code == 200, r.content
    assert not Contrato.objects.filter(pk=contrato.pk).exists()
    assert not Devengo.objects.exists() and not LiquidacionPrestacion.objects.exists()
    assert AsientoContable.objects.count() == 0
    assert Empleado.objects.filter(pk=devengo.empleado_id).exists()


@pytest.mark.django_db
def test_empleado_con_documento_aceptado_por_la_dian(api_admin, empresa):
    devengo, _ = _con_asiento()
    resolucion = ResolucionDIAN.objects.create(
        numero_resolucion="R1",
        prefijo="N",
        rango_desde=1,
        rango_hasta=9,
        fecha_resolucion="2026-01-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2026-12-31",
    )
    TransmisionNominaDIAN.objects.create(
        devengo=devengo, resolucion=resolucion, numero_documento="N-1", estado_dian="ACEPTADO"
    )

    r = api_admin.delete(f"{BASE}{devengo.empleado.uuid}/")

    assert r.status_code == 200, r.content
    assert any("DIAN" in aviso for aviso in r.json()["avisos"])
    assert not Empleado.objects.filter(pk=devengo.empleado_id).exists()
    assert not Contrato.objects.exists() and not TransmisionNominaDIAN.objects.exists()
    assert ResolucionDIAN.objects.filter(pk=resolucion.pk).exists()


@pytest.mark.django_db
def test_mes_cerrado_queda_anotado(api_admin, empresa):
    devengo, asiento = _con_asiento()
    PeriodoContable.objects.filter(periodo="2026-01").delete()
    periodo = PeriodoContable.objects.create(
        periodo="2026-01", fecha_inicio="2026-01-01", fecha_fin="2026-01-31", estado="CERRADO"
    )

    r = api_admin.delete(NOMINA.format(devengo.uuid))

    assert r.status_code == 200, r.content
    periodo.refresh_from_db()
    assert periodo.estado == "CERRADO" and asiento.numero in periodo.observaciones


@pytest.mark.django_db
def test_liquidacion_definitiva_pagada_devuelve_el_prestamo(api_admin, empresa):
    devengo, _ = _con_asiento()
    contrato = devengo.contrato
    liquidacion = LiquidacionPrestacion.objects.create(
        empleado=devengo.empleado,
        contrato=contrato,
        tipo_liquidacion="LIQUIDACION_DEFINITIVA",
        fecha_corte="2026-01-31",
        dias_base_calculo=30,
        base_salarial=Decimal("2000000"),
        otras_deducciones=Decimal("300000"),
        valor_total=Decimal("700000"),
        estado="PAGADO",
    )
    Contrato.objects.filter(pk=contrato.pk).update(prestamos_empresa=0)

    r = api_admin.delete(LIQUIDACION.format(liquidacion.uuid))

    assert r.status_code == 200, r.content
    contrato.refresh_from_db()
    assert contrato.prestamos_empresa == Decimal("300000")


@pytest.mark.django_db
@pytest.mark.parametrize("cliente", ["api_operador", "api_visor"])
def test_solo_admin(request, empresa, cliente):
    devengo, _ = _con_asiento()
    api = request.getfixturevalue(cliente)
    for url in (
        NOMINA.format(devengo.uuid),
        CONTRATO.format(devengo.contrato.uuid),
        f"{BASE}{devengo.empleado.uuid}/",
    ):
        assert api.delete(url).status_code == 403
        assert api.get(url + "vista-previa-eliminacion/").status_code == 403
    assert Devengo.objects.filter(pk=devengo.pk).exists()


def _periodo_pagado(empresa):
    """Periodo pagado con dos nominas contabilizadas y su unico asiento de pago."""
    _sembrar_catalogos()
    hoy = timezone.localdate()
    periodo = PeriodoNomina.objects.create(
        periodo_mes=hoy.strftime("%Y-%m"),
        fecha_inicio=hoy.replace(day=1),
        fecha_fin=hoy,
        fecha_pago=hoy,
        estado="PAGADO",
        fecha_pago_real=hoy,
    )
    nominas = []
    for documento, base, aporte, neto in (
        ("1033300001", "1000000", "40000", "920000"),
        ("1033300002", "500000", "20000", "460000"),
    ):
        empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento=documento,
            primer_nombre="Ana",
            primer_apellido=documento,
            email=f"{documento}@example.com",
            eps="EPS004",
            afp="AFP001",
            arl="ARL002",
            fecha_ingreso="2024-01-01",
        )
        contrato = Contrato.objects.create(
            empleado=empleado,
            tipo="INDEF",
            fecha_inicio="2024-01-01",
            salario_mensual=Decimal("2000000"),
        )
        nominas.append(
            Devengo.objects.create(
                empleado=empleado,
                contrato=contrato,
                periodo=periodo,
                periodo_mes=periodo.periodo_mes,
                fecha_pago=hoy,
                salario_base=Decimal(base),
                salud_empleado=Decimal(aporte),
                pension_empleado=Decimal(aporte),
                neto_pagar=Decimal(neto),
                estado_pago="PAGADO",
            )
        )
    ContabilidadBusinessService().ejecutar_integracion_completa()
    return periodo, nominas


def _pagado_del_periodo(periodo):
    asiento = AsientoContable.objects.get(
        documento_origen_app="empleados",
        documento_origen_modelo="PeriodoNomina",
        documento_origen_id=periodo.pk,
    )
    return sum(m.haber for m in asiento.movimientos.filter(cuenta_codigo="111005"))


@pytest.mark.django_db
def test_borrar_una_nomina_pagada_rehace_el_asiento_del_pago(api_admin, empresa):
    periodo, (primera, segunda) = _periodo_pagado(empresa)
    assert _pagado_del_periodo(periodo) == Decimal("1380000")

    r = api_admin.delete(NOMINA.format(primera.uuid))

    assert r.status_code == 200, r.content
    assert _pagado_del_periodo(periodo) == Decimal("460000")

    # sin nominas no queda nada que pagar
    r = api_admin.delete(NOMINA.format(segunda.uuid))
    assert r.status_code == 200, r.content
    assert not AsientoContable.objects.filter(documento_origen_app="empleados").exists()


@pytest.mark.django_db
def test_borrar_el_periodo_pagado_no_deja_asientos(api_admin, empresa):
    periodo, _ = _periodo_pagado(empresa)
    url = f"{BASE}periodos-nomina/{periodo.uuid}/"
    antes = AsientoContable.objects.count()
    _, cantidades = _previa(api_admin, url)
    assert cantidades["contabilidad.AsientoContable"] == antes
    assert AsientoContable.objects.count() == antes

    r = api_admin.delete(url)

    assert r.status_code == 200, r.content
    assert AsientoContable.objects.count() == 0 and not Devengo.objects.exists()


@pytest.mark.django_db
def test_editar_una_nomina_pagada_rehace_sus_asientos(api_admin, empresa):
    """Pedido del usuario 2026-12-01: la nomina aprobada o pagada se edita y su contabilidad se rehace."""
    periodo, (primera, segunda) = _periodo_pagado(empresa)
    antes_pago = _pagado_del_periodo(periodo)
    filtro = {"documento_origen_app": "empleados", "documento_origen_modelo": "Devengo"}
    asientos_antes = AsientoContable.objects.filter(
        **filtro, documento_origen_id=primera.pk
    ).count()

    r = api_admin.patch(NOMINA.format(primera.uuid), {"dias_laborados": "15"}, format="json")

    assert r.status_code == 200, r.content
    primera.refresh_from_db()
    assert primera.estado_pago == "PAGADO"
    assert primera.dias_laborados == Decimal("15")
    assert _pagado_del_periodo(periodo) != antes_pago
    assert (
        AsientoContable.objects.filter(**filtro, documento_origen_id=primera.pk).count()
        == asientos_antes
    )
