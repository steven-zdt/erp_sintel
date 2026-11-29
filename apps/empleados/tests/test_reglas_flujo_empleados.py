"""
Regresiones de las reglas del flujo Empleado -> Contrato -> Periodo -> Nomina -> Retiro
encontradas con scripts/smokes/empleados_flujo.py (heredadas del CRM):

- Un PATCH parcial de contrato no borra el saldo de prestamos ni reactiva un contrato cancelado.
- Un contrato INACTIVO solo admite cambiar su estado.
- Un PATCH parcial de nomina conserva otros devengos, descuentos y horas extras.
- Anular dos veces una nomina responde 4xx (antes 500).
- Una nomina aprobada/pagada o de un periodo aprobado/pagado/cerrado no se elimina.
- Editar y borrar periodos es solo de ADMIN; un periodo cerrado solo admite observaciones.
- Un empleado retirado no reescribe fecha ni motivo de retiro.
- Un empleado con liquidaciones no se elimina (mensaje explicito).
- La cuota de prestamo de una nomina baja el saldo del contrato; editarla ajusta la diferencia y
  eliminarla o anularla la devuelve. Una cuota mayor que el saldo disponible no se guarda.
- Pagar la liquidacion definitiva salda el prestamo que descuenta; si el prestamo cambio, no se paga.
"""

from decimal import Decimal

import pytest

from apps.empleados.models import (
    Contrato,
    Devengo,
    Empleado,
    LiquidacionPrestacion,
    PeriodoNomina,
    ResolucionDIAN,
)
from apps.empleados.services.eliminacion_definitiva import EliminacionDefinitivaService

BASE = "/api/v1/empleados/"
CONTRATOS = BASE + "contratos/"
DEVENGOS = BASE + "devengos/"
PERIODOS = BASE + "periodos-nomina/"


@pytest.fixture
def resolucion(db):
    return ResolucionDIAN.objects.create(
        numero_resolucion="18760000001",
        prefijo="NE",
        rango_desde=1,
        rango_hasta=1000,
        fecha_resolucion="2024-01-01",
        fecha_inicio="2024-01-01",
        fecha_fin="2030-12-31",
        vigente=True,
    )


def _empleado(api, numero="1001", **extra):
    resp = api.post(
        BASE,
        {
            "tipo_documento": "CC",
            "numero_documento": numero,
            "primer_nombre": "Ana",
            "primer_apellido": "Prueba",
            "email": f"ana{numero}@example.com",
            "fecha_ingreso": "2026-01-01",
            "eps": "EPS001",
            "afp": "AFP001",
            "arl": "ARL001",
            "nivel_riesgo_arl": "I",
            **extra,
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    return resp.json()


def _contrato(api, empleado_id, **extra):
    resp = api.post(
        CONTRATOS,
        {
            "empleado": empleado_id,
            "tipo": "INDEF",
            "salario_mensual": "1500000.00",
            "fecha_inicio": "2026-01-01",
            "cargo": "Analista",
            "estado": "ACTIVO",
            **extra,
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    return resp.json()


def _nomina(api, empleado_id, contrato_id, **extra):
    resp = api.post(
        DEVENGOS,
        {
            "empleado": empleado_id,
            "contrato": contrato_id,
            "periodo_mes": "2026-03",
            "fecha_inicio": "2026-03-01",
            "fecha_fin": "2026-03-15",
            "fecha_pago": "2026-03-31",
            "dias_laborados": "15",
            **extra,
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content
    return resp.json()


@pytest.mark.django_db
class TestContratoPatchParcial:
    def test_patch_parcial_conserva_prestamos_y_estado(self, api_admin, empresa):
        emp = _empleado(api_admin)
        con = _contrato(
            api_admin, emp["id"], prestamos_empresa="50000", auxilio_transporte="200000"
        )

        resp = api_admin.patch(f"{CONTRATOS}{con['uuid']}/", {"cargo": "Senior"}, format="json")

        assert resp.status_code == 200, resp.content
        contrato = Contrato.objects.get(uuid=con["uuid"])
        assert contrato.prestamos_empresa == Decimal("50000")
        assert contrato.auxilio_transporte == Decimal("200000")
        assert contrato.estado == "ACTIVO"

    def test_contrato_inactivo_no_se_edita_ni_se_reactiva(self, api_admin, empresa):
        emp = _empleado(api_admin)
        con = _contrato(api_admin, emp["id"])
        assert api_admin.post(f"{CONTRATOS}{con['uuid']}/cancelar/").status_code == 200

        resp = api_admin.patch(f"{CONTRATOS}{con['uuid']}/", {"cargo": "Otro"}, format="json")

        assert resp.status_code == 400, resp.content
        contrato = Contrato.objects.get(uuid=con["uuid"])
        assert contrato.estado == "INACTIVO"
        assert contrato.activo is False
        # sigue permitido crear un nuevo contrato ACTIVO para el empleado
        _contrato(api_admin, emp["id"], cargo="Nuevo")

    def test_contrato_inactivo_se_puede_reactivar_con_estado(self, api_admin, empresa):
        emp = _empleado(api_admin)
        con = _contrato(api_admin, emp["id"])
        api_admin.post(f"{CONTRATOS}{con['uuid']}/cancelar/")

        resp = api_admin.patch(f"{CONTRATOS}{con['uuid']}/", {"estado": "ACTIVO"}, format="json")

        assert resp.status_code == 200, resp.content
        assert Contrato.objects.get(uuid=con["uuid"]).estado == "ACTIVO"


@pytest.mark.django_db
class TestNomina:
    def _preparar(self, api):
        emp = _empleado(api)
        con = _contrato(api, emp["id"])
        return emp, con

    def test_patch_parcial_conserva_otros_devengos_y_descuentos(
        self, api_admin, empresa, resolucion
    ):
        emp, con = self._preparar(api_admin)
        dev = _nomina(
            api_admin,
            emp["id"],
            con["id"],
            otros_devengos="100000",
            descuentos_operativos="20000",
            horas_extras_diurnas="4",
        )
        neto_inicial = Decimal(dev["neto_pagar"])

        resp = api_admin.patch(
            f"{DEVENGOS}{dev['uuid']}/", {"observaciones": "nota"}, format="json"
        )

        assert resp.status_code == 200, resp.content
        devengo = Devengo.objects.get(uuid=dev["uuid"])
        assert devengo.otros_devengos == Decimal("100000")
        assert devengo.descuentos_operativos == Decimal("20000")
        assert devengo.horas_extras_diurnas == Decimal("4")
        assert devengo.neto_pagar == neto_inicial

    def test_patch_con_valor_explicito_recalcula(self, api_admin, empresa, resolucion):
        emp, con = self._preparar(api_admin)
        dev = _nomina(api_admin, emp["id"], con["id"])

        resp = api_admin.patch(
            f"{DEVENGOS}{dev['uuid']}/", {"otros_devengos": "50000"}, format="json"
        )

        assert resp.status_code == 200, resp.content
        assert Decimal(resp.json()["neto_pagar"]) == Decimal(dev["neto_pagar"]) + Decimal("50000")

    def test_anular_dos_veces_no_da_500(self, api_admin, empresa, resolucion):
        emp, con = self._preparar(api_admin)
        dev = _nomina(api_admin, emp["id"], con["id"])
        url = f"{DEVENGOS}{dev['uuid']}/anular/"

        assert api_admin.post(url).status_code == 200
        resp = api_admin.post(url)

        assert 400 <= resp.status_code < 500, resp.content

    def test_nomina_pagada_no_se_elimina(self, api_admin, empresa, resolucion):
        emp, con = self._preparar(api_admin)
        dev = _nomina(api_admin, emp["id"], con["id"])
        Devengo.objects.filter(uuid=dev["uuid"]).update(estado_pago="PAGADO")

        resp = api_admin.delete(f"{DEVENGOS}{dev['uuid']}/")

        assert resp.status_code == 400, resp.content
        assert Devengo.objects.filter(uuid=dev["uuid"]).exists()

    @pytest.mark.parametrize("estado", ["APROBADO", "PAGADO", "CERRADO"])
    def test_nomina_de_periodo_cerrado_no_se_elimina(self, api_admin, empresa, resolucion, estado):
        emp, con = self._preparar(api_admin)
        dev = _nomina(api_admin, emp["id"], con["id"])
        periodo = PeriodoNomina.objects.create(
            periodo_mes="2026-03",
            fecha_inicio="2026-03-01",
            fecha_fin="2026-03-31",
            fecha_pago="2026-03-31",
            estado=estado,
        )
        Devengo.objects.filter(uuid=dev["uuid"]).update(periodo=periodo)

        resp = api_admin.delete(f"{DEVENGOS}{dev['uuid']}/")

        assert resp.status_code == 400, resp.content
        assert Devengo.objects.filter(uuid=dev["uuid"]).exists()

    def test_nomina_pendiente_se_elimina(self, api_admin, empresa, resolucion):
        emp, con = self._preparar(api_admin)
        dev = _nomina(api_admin, emp["id"], con["id"])

        resp = api_admin.delete(f"{DEVENGOS}{dev['uuid']}/")

        assert resp.status_code == 200, resp.content
        assert not Devengo.objects.filter(uuid=dev["uuid"]).exists()


@pytest.mark.django_db
class TestPeriodoPermisosYEdicion:
    @pytest.fixture
    def periodo(self, db):
        return PeriodoNomina.objects.create(
            periodo_mes="2026-04",
            fecha_inicio="2026-04-01",
            fecha_fin="2026-04-30",
            fecha_pago="2026-04-30",
        )

    @pytest.mark.parametrize("cliente", ["api_visor", "api_operador"])
    def test_editar_y_borrar_solo_admin(self, request, periodo, cliente):
        api = request.getfixturevalue(cliente)
        url = f"{PERIODOS}{periodo.uuid}/"

        assert api.patch(url, {"observaciones": "x"}, format="json").status_code == 403
        assert api.delete(url).status_code == 403
        assert PeriodoNomina.objects.filter(pk=periodo.pk).exists()

    def test_admin_edita_y_borra_periodo_abierto(self, api_admin, periodo):
        url = f"{PERIODOS}{periodo.uuid}/"

        assert api_admin.patch(url, {"observaciones": "x"}, format="json").status_code == 200
        assert api_admin.delete(url).status_code in (200, 204)

    def test_periodo_cerrado_solo_admite_observaciones(self, api_admin, periodo):
        PeriodoNomina.objects.filter(pk=periodo.pk).update(estado="CERRADO")
        url = f"{PERIODOS}{periodo.uuid}/"

        resp = api_admin.patch(url, {"fecha_pago": "2026-05-15"}, format="json")
        assert 400 <= resp.status_code < 500, resp.content
        periodo.refresh_from_db()
        assert str(periodo.fecha_pago) == "2026-04-30"

        resp = api_admin.patch(url, {"observaciones": "nota final"}, format="json")
        assert resp.status_code == 200, resp.content


@pytest.mark.django_db
class TestRetiroYEliminacion:
    def test_retirado_no_reescribe_el_retiro(self, api_admin, empresa):
        emp = _empleado(api_admin)
        url = f"{BASE}{emp['uuid']}/"
        retiro = {"estado": "RETIRADO", "motivo_retiro": "RENUNCIA", "fecha_retiro": "2026-03-01"}
        assert api_admin.patch(url, retiro, format="json").status_code == 200

        resp = api_admin.patch(url, {**retiro, "fecha_retiro": "2026-03-20"}, format="json")

        assert resp.status_code in (400, 422), resp.content
        assert str(Empleado.objects.get(uuid=emp["uuid"]).fecha_retiro) == "2026-03-01"
        # editar otros datos de un retirado, o repetir los mismos datos de retiro, sigue permitido
        assert api_admin.patch(url, {"telefono": "3000000000"}, format="json").status_code == 200
        assert api_admin.patch(url, retiro, format="json").status_code == 200

    def test_empleado_con_liquidaciones_no_se_elimina(self, api_admin, empresa):
        empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="2002",
            primer_nombre="Luis",
            primer_apellido="Retirado",
            email="luis@example.com",
            eps="EPS001",
            afp="AFP001",
            arl="ARL001",
            fecha_ingreso="2026-01-01",
            estado="RETIRADO",
            fecha_retiro="2026-03-01",
            motivo_retiro="RENUNCIA",
        )
        contrato = Contrato.objects.create(
            empleado=empleado,
            tipo="INDEF",
            fecha_inicio="2026-01-01",
            fecha_fin="2026-03-01",
            salario_mensual=Decimal("1500000"),
            cargo="Analista",
            estado="INACTIVO",
            activo=False,
        )
        LiquidacionPrestacion.objects.create(
            empleado=empleado,
            contrato=contrato,
            tipo_liquidacion="LIQUIDACION_DEFINITIVA",
            fecha_corte="2026-03-01",
            dias_base_calculo=60,
            base_salarial=Decimal("1500000"),
            valor_total=Decimal("500000"),
        )

        resp = api_admin.delete(f"{BASE}{empleado.uuid}/")

        assert resp.status_code == 409, resp.content
        assert "liquidaciones" in resp.json()["detail"]
        assert Empleado.objects.filter(pk=empleado.pk).exists()


@pytest.mark.django_db
class TestPrestamoDelContrato:
    @staticmethod
    def _preparar(api, numero, saldo="100000", cuota="40000"):
        emp = _empleado(api, numero=numero)
        con = _contrato(api, emp["id"], prestamos_empresa=saldo)
        nomina = _nomina(api, emp["id"], con["id"], prestamos=cuota)
        return emp, con, nomina

    @staticmethod
    def _saldo(con):
        return Contrato.objects.get(uuid=con["uuid"]).prestamos_empresa

    def test_registrar_resta_y_eliminar_devuelve(self, api_admin, empresa, resolucion):
        _, con, nomina = self._preparar(api_admin, "1099")
        assert self._saldo(con) == Decimal("60000")

        resp = api_admin.delete(f"{DEVENGOS}{nomina['uuid']}/")

        assert resp.status_code in (200, 204), resp.content
        assert not Devengo.objects.filter(uuid=nomina["uuid"]).exists()
        assert self._saldo(con) == Decimal("100000")

    def test_editar_ajusta_la_diferencia_y_otro_campo_no_toca_el_saldo(
        self, api_admin, empresa, resolucion
    ):
        _, con, nomina = self._preparar(api_admin, "1100")
        url = f"{DEVENGOS}{nomina['uuid']}/"

        resp = api_admin.patch(url, {"prestamos": "70000"}, format="json")
        assert resp.status_code == 200, resp.content
        assert self._saldo(con) == Decimal("30000")

        resp = api_admin.patch(url, {"observaciones": "sin cambio de cuota"}, format="json")
        assert resp.status_code == 200, resp.content
        assert self._saldo(con) == Decimal("30000")

        resp = api_admin.patch(url, {"prestamos": "0"}, format="json")
        assert resp.status_code == 200, resp.content
        assert self._saldo(con) == Decimal("100000")

    def test_anular_devuelve_una_sola_vez(self, api_admin, empresa, resolucion):
        _, con, nomina = self._preparar(api_admin, "1101")
        url = f"{DEVENGOS}{nomina['uuid']}/anular/"

        assert api_admin.post(url).status_code == 200
        assert self._saldo(con) == Decimal("100000")
        assert api_admin.post(url).status_code in (400, 422)
        assert self._saldo(con) == Decimal("100000")

    def test_una_cuota_mayor_que_el_saldo_no_se_guarda(self, api_admin, empresa, resolucion):
        emp = _empleado(api_admin, numero="1102")
        con = _contrato(api_admin, emp["id"], prestamos_empresa="30000")
        datos = {
            "empleado": emp["id"],
            "contrato": con["id"],
            "periodo_mes": "2026-03",
            "fecha_inicio": "2026-03-01",
            "fecha_fin": "2026-03-15",
            "fecha_pago": "2026-03-31",
            "dias_laborados": "15",
            "prestamos": "50000",
        }

        resp = api_admin.post(DEVENGOS, datos, format="json")

        assert resp.status_code in (400, 422), resp.content
        assert "prestamo disponible" in resp.content.decode()
        assert not Devengo.objects.filter(empleado_id=emp["id"]).exists()
        assert self._saldo(con) == Decimal("30000")
        resolucion.refresh_from_db()
        assert resolucion.consecutivo == resolucion.rango_desde  # no consumio numero de nomina

    def test_editar_por_encima_del_saldo_no_cambia_nada(self, api_admin, empresa, resolucion):
        _, con, nomina = self._preparar(api_admin, "1106")
        url = f"{DEVENGOS}{nomina['uuid']}/"

        resp = api_admin.patch(url, {"prestamos": "100001"}, format="json")

        assert resp.status_code in (400, 422), resp.content
        assert Devengo.objects.get(uuid=nomina["uuid"]).prestamos == Decimal("40000")
        assert self._saldo(con) == Decimal("60000")
        # el tope incluye lo que esta nomina ya resto
        assert api_admin.patch(url, {"prestamos": "100000"}, format="json").status_code == 200
        assert self._saldo(con) == Decimal("0")

    def test_una_nomina_anterior_que_no_resto_nada_no_infla_el_saldo(
        self, api_admin, empresa, resolucion
    ):
        _, con, nomina = self._preparar(api_admin, "1103")
        Devengo.objects.filter(uuid=nomina["uuid"]).update(prestamo_abonado=0)

        assert api_admin.delete(f"{DEVENGOS}{nomina['uuid']}/").status_code in (200, 204)

        assert self._saldo(con) == Decimal("60000")

    def test_la_eliminacion_definitiva_tambien_devuelve(self, api_admin, empresa, resolucion):
        _, con, nomina = self._preparar(api_admin, "1104")

        EliminacionDefinitivaService.nomina(
            Devengo.objects.get(uuid=nomina["uuid"]), "Prueba de eliminacion definitiva"
        )

        assert self._saldo(con) == Decimal("100000")

    def test_la_vista_previa_de_una_edicion_cuenta_la_cuota_ya_restada(
        self, api_admin, empresa, resolucion
    ):
        _, con, nomina = self._preparar(api_admin, "1105", saldo="40000", cuota="40000")
        contrato = Contrato.objects.get(uuid=con["uuid"])
        datos = {"contrato": contrato.id, "dias_laborados": "15", "prestamos": "40000"}
        url = DEVENGOS + "preview-calculo/"

        assert api_admin.post(url, datos).status_code == 400  # nomina nueva: ya no queda saldo
        resp = api_admin.post(url, {**datos, "devengo_uuid": nomina["uuid"]})

        assert resp.status_code == 200, resp.content
        assert api_admin.post(url, {**datos, "devengo_uuid": "no-es-uuid"}).status_code == 400


LIQUIDACIONES = BASE + "liquidaciones-prestaciones/"


@pytest.mark.django_db
class TestLiquidacionSaldaElPrestamo:
    @staticmethod
    def _retirar(api, numero, saldo):
        emp = _empleado(api, numero=numero)
        con = _contrato(api, emp["id"], prestamos_empresa=saldo)
        _nomina(api, emp["id"], con["id"])  # sin nominas no se genera la definitiva
        retiro = {"estado": "RETIRADO", "motivo_retiro": "RENUNCIA", "fecha_retiro": "2026-06-30"}
        resp = api.patch(f"{BASE}{emp['uuid']}/", retiro, format="json")
        assert resp.status_code == 200, resp.content
        liquidacion = LiquidacionPrestacion.objects.get(contrato_id=con["id"])
        return liquidacion, f"{LIQUIDACIONES}{liquidacion.uuid}/marcar-pagado/"

    def test_al_pagarla_el_prestamo_queda_en_cero_una_sola_vez(
        self, api_admin, empresa, resolucion
    ):
        liquidacion, url = self._retirar(api_admin, "3001", "100000")
        assert liquidacion.otras_deducciones == Decimal("100000")
        assert liquidacion.contrato.prestamos_empresa == Decimal("100000")  # proyectada no salda

        resp = api_admin.post(url)

        assert resp.status_code == 200, resp.content
        assert resp.json()["estado"] == "PAGADO"
        assert Contrato.objects.get(pk=liquidacion.contrato_id).prestamos_empresa == Decimal("0")
        assert api_admin.post(url).status_code in (400, 422)

    def test_si_el_prestamo_cambio_despues_de_calcularla_no_se_paga(
        self, api_admin, empresa, resolucion
    ):
        liquidacion, url = self._retirar(api_admin, "3002", "100000")
        Contrato.objects.filter(pk=liquidacion.contrato_id).update(prestamos_empresa=150000)

        resp = api_admin.post(url)

        assert resp.status_code in (400, 422), resp.content
        assert "generela de nuevo" in resp.content.decode()
        liquidacion.refresh_from_db()
        assert liquidacion.estado == "PROYECTADO"
        assert liquidacion.contrato.prestamos_empresa == Decimal("150000")

    def test_lo_que_la_liquidacion_no_cubre_se_sigue_debiendo(self, api_admin, empresa, resolucion):
        liquidacion, url = self._retirar(api_admin, "3003", "90000000")
        assert liquidacion.valor_total < 0

        assert api_admin.post(url).status_code == 200

        saldo = Contrato.objects.get(pk=liquidacion.contrato_id).prestamos_empresa
        assert saldo == -liquidacion.valor_total

    def test_una_prima_pagada_no_toca_el_prestamo(self, api_admin, empresa):
        emp = _empleado(api_admin, numero="3004")
        con = _contrato(api_admin, emp["id"], prestamos_empresa="100000")
        prima = LiquidacionPrestacion.objects.create(
            empleado_id=emp["id"],
            contrato_id=con["id"],
            tipo_liquidacion="PRIMA_SERVICIOS",
            fecha_corte="2026-06-30",
            dias_base_calculo=180,
            base_salarial=Decimal("1500000"),
            valor_total=Decimal("750000"),
        )

        assert api_admin.post(f"{LIQUIDACIONES}{prima.uuid}/marcar-pagado/").status_code == 200

        assert Contrato.objects.get(pk=con["id"]).prestamos_empresa == Decimal("100000")

    def test_solo_el_admin_marca_el_pago(self, api_admin, api_operador, empresa, resolucion):
        liquidacion, url = self._retirar(api_admin, "3005", "100000")

        assert api_operador.post(url).status_code == 403

        liquidacion.refresh_from_db()
        assert liquidacion.estado == "PROYECTADO"
