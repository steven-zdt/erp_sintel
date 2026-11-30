"""
E-01 (plan_accion_logicanegocio.md): una liquidacion de prestaciones se calcula al crearla; despues
solo se anotan observaciones (antes un PATCH reescribia valor_total, base y desglose).
"""

from decimal import Decimal

import pytest

from apps.empleados.models import Contrato, Empleado, LiquidacionPrestacion

LIQ = "/api/v1/empleados/liquidaciones-prestaciones/"


@pytest.fixture
def liquidacion(db):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento="3003",
        primer_nombre="Eva",
        primer_apellido="Liquida",
        email="eva@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        fecha_ingreso="2026-01-01",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio="2026-01-01",
        salario_mensual=Decimal("2000000"),
        cargo="Analista",
    )
    return LiquidacionPrestacion.objects.create(
        empleado=empleado,
        contrato=contrato,
        tipo_liquidacion="PRIMA_SERVICIOS",
        fecha_corte="2026-06-30",
        dias_base_calculo=180,
        base_salarial=Decimal("2000000"),
        valor_total=Decimal("1000000"),
        desglose_conceptos={"valor_primas": "1000000"},
    )


@pytest.mark.django_db
class TestLiquidacionInmutable:
    def test_patch_de_valores_se_rechaza(self, api_admin, liquidacion):
        resp = api_admin.patch(
            f"{LIQ}{liquidacion.uuid}/",
            {"valor_total": "99999999", "base_salarial": "1", "desglose_conceptos": {}},
            format="json",
        )

        assert resp.status_code == 400, resp.content
        liquidacion.refresh_from_db()
        assert liquidacion.valor_total == Decimal("1000000")
        assert liquidacion.base_salarial == Decimal("2000000")
        assert liquidacion.desglose_conceptos == {"valor_primas": "1000000"}

    def test_no_se_puede_cambiar_empleado_ni_contrato(self, api_admin, liquidacion):
        otro = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="4004",
            primer_nombre="Otro",
            primer_apellido="Empleado",
            email="otro@example.com",
            eps="EPS001",
            afp="AFP001",
            arl="ARL001",
            fecha_ingreso="2026-01-01",
        )

        resp = api_admin.patch(f"{LIQ}{liquidacion.uuid}/", {"empleado_id": otro.id}, format="json")

        assert resp.status_code == 400, resp.content
        liquidacion.refresh_from_db()
        assert liquidacion.empleado_id != otro.id

    def test_observaciones_si_se_anotan_por_patch_y_put(self, api_admin, liquidacion):
        url = f"{LIQ}{liquidacion.uuid}/"

        assert api_admin.patch(url, {"observaciones": "nota 1"}, format="json").status_code == 200
        assert api_admin.put(url, {"observaciones": "nota 2"}, format="json").status_code == 200

        liquidacion.refresh_from_db()
        assert liquidacion.observaciones == "nota 2"
        assert liquidacion.valor_total == Decimal("1000000")

    def test_liquidacion_pagada_se_elimina(self, api_admin, liquidacion):
        LiquidacionPrestacion.objects.filter(pk=liquidacion.pk).update(estado="PAGADO")

        resp = api_admin.delete(f"{LIQ}{liquidacion.uuid}/")

        assert resp.status_code == 200, resp.content
        assert not LiquidacionPrestacion.objects.filter(pk=liquidacion.pk).exists()

    def test_liquidacion_proyectada_se_elimina(self, api_admin, liquidacion):
        assert api_admin.delete(f"{LIQ}{liquidacion.uuid}/").status_code == 200

    def test_visor_no_edita(self, api_visor, liquidacion):
        url = f"{LIQ}{liquidacion.uuid}/"

        assert api_visor.patch(url, {"observaciones": "x"}, format="json").status_code == 403
