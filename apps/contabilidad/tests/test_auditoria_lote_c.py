"""
Auditoria contable 2026-11-27, lote C:

- CTB-03: el libro de un periodo cerrado no admite cambios, venga de donde venga; se reabre con motivo.
- CTB-10: el cierre exige conciliacion bancaria (o una excepcion justificada) y existe cierre anual.
"""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import transaction
from django.test import Client
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.bancos.models import CuentaBancaria, ExtractoBancario
from apps.contabilidad.guarda import periodo_cerrado_autorizado
from apps.contabilidad.models import (
    AsientoContable,
    BitacoraPeriodo,
    CuentaContable,
    ImpuestoDocumento,
    MovimientoContable,
    PeriodoContable,
)
from apps.contabilidad.services import estados_financieros as ef
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.contabilidad.services.cierre_anual_service import CierreAnualService
from apps.contabilidad.services.selectors import (
    auxiliar_terceros_selector,
    estado_resultados_selector,
)
from apps.core.models import Ejercicio

ASIENTOS = "/api/v1/contabilidad/asientos-contables/"
PERIODOS = "/api/v1/contabilidad/periodos-contables/"
ANUAL = PERIODOS + "cierre-anual/"
D = Decimal
ENERO = dt.date(2026, 1, 15)
FEBRERO = dt.date(2026, 2, 15)
INICIO, FIN = dt.date(2026, 1, 1), dt.date(2026, 12, 31)
MOTIVO = "Falta registrar un soporte del mes"


@pytest.fixture
def semillas(empresa):
    for comando in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante"):
        call_command(comando, verbosity=0)
    call_command("seed_periodos_contables", year="2026", verbosity=0)


def _asiento(numero, fecha, debe, haber, valor, estado="APROBADO", nit=""):
    asiento = AsientoContable.objects.create(
        numero=numero,
        fecha=fecha,
        descripcion="lote C",
        estado=estado,
        periodo_contable=PeriodoContable.objects.filter(
            fecha_inicio__lte=fecha, fecha_fin__gte=fecha
        ).first(),
        debe_total=D(valor),
        haber_total=D(valor),
        total_debe=D(valor),
        total_haber=D(valor),
    )
    for orden, (codigo, d, h) in enumerate(((debe, valor, 0), (haber, 0, valor)), start=1):
        MovimientoContable.objects.create(
            asiento=asiento,
            cuenta=CuentaContable.objects.get(codigo=codigo),
            cuenta_codigo=codigo,
            debe=D(d),
            haber=D(h),
            tercero_nit=nit or None,
            orden=orden,
        )
    return asiento


def _cerrar_sin_controles(*periodos):
    """Deja periodos en CERRADO como estado de partida de una prueba."""
    consulta = PeriodoContable.objects.all()
    if periodos:
        consulta = consulta.filter(periodo__in=periodos)
    consulta.update(estado="CERRADO")


def _periodo(codigo="2026-01"):
    return PeriodoContable.objects.get(periodo=codigo)


def _url(codigo, accion):
    return f"{PERIODOS}{_periodo(codigo).uuid}/{accion}/"


# ── CTB-03 guarda ────────────────────────────────────────────────────────────
@pytest.fixture
def en_cerrado(semillas):
    asiento = _asiento("LC-1", ENERO, "110505", "413501", 100)
    ImpuestoDocumento.objects.create(
        asiento=asiento,
        tipo="IVA",
        base=D(100),
        porcentaje=D(19),
        valor=D(19),
        cuenta_codigo="240801",
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id=1,
    )
    abierto = _asiento("LC-2", FEBRERO, "110505", "413501", 50)
    _cerrar_sin_controles("2026-01")
    return asiento, abierto


def _rechaza(operacion):
    with pytest.raises(ValidationError) as error, transaction.atomic():
        operacion()
    assert "periodo" in error.value.detail
    return error


@pytest.mark.django_db
class TestGuarda:
    def test_no_se_crea_un_asiento_en_un_mes_cerrado(self, en_cerrado):
        _rechaza(lambda: _asiento("LC-3", ENERO, "110505", "413501", 10))
        _rechaza(
            lambda: AsientoContable.objects.bulk_create(
                [AsientoContable(numero="LC-4", fecha=ENERO, descripcion="x")]
            )
        )
        assert AsientoContable.objects.count() == 2

    def test_no_se_cambia_ni_se_borra_un_asiento(self, en_cerrado):
        asiento, _abierto = en_cerrado
        filtro = AsientoContable.objects.filter(pk=asiento.pk)

        asiento.descripcion = "otra"
        _rechaza(asiento.save)
        _rechaza(lambda: filtro.update(estado="BORRADOR"))
        _rechaza(asiento.delete)
        _rechaza(filtro.delete)
        _rechaza(AsientoContable.objects.all().delete)

        assert AsientoContable.objects.get(pk=asiento.pk).descripcion == "lote C"
        assert MovimientoContable.objects.count() == 4

    def test_no_se_mueve_un_asiento_hacia_ni_desde_un_mes_cerrado(self, en_cerrado):
        asiento, abierto = en_cerrado

        abierto.fecha = ENERO
        _rechaza(abierto.save)
        asiento.fecha = FEBRERO
        _rechaza(asiento.save)
        _rechaza(lambda: AsientoContable.objects.filter(pk=abierto.pk).update(fecha=ENERO))
        _rechaza(lambda: MovimientoContable.objects.filter(asiento=abierto).update(asiento=asiento))

    def test_no_se_tocan_sus_movimientos_ni_impuestos(self, en_cerrado):
        asiento, _abierto = en_cerrado
        linea = asiento.movimientos.first()
        impuesto = asiento.impuestos_documento.get()
        lineas = MovimientoContable.objects.filter(asiento=asiento)

        linea.debe = D(999)
        _rechaza(linea.save)
        _rechaza(linea.delete)
        _rechaza(lambda: lineas.update(debe=D(1)))
        _rechaza(lineas.delete)
        _rechaza(
            lambda: MovimientoContable.objects.bulk_create(
                [MovimientoContable(asiento=asiento, cuenta_codigo="110505", debe=D(1))]
            )
        )
        _rechaza(lambda: MovimientoContable.objects.bulk_update([linea], ["debe"]))
        _rechaza(impuesto.delete)
        _rechaza(lambda: ImpuestoDocumento.objects.filter(pk=impuesto.pk).update(valor=D(0)))

    def test_el_mes_abierto_sigue_normal(self, en_cerrado):
        _asiento_cerrado, abierto = en_cerrado

        AsientoContable.objects.filter(pk=abierto.pk).update(estado="BORRADOR")
        MovimientoContable.objects.filter(asiento=abierto).delete()
        AsientoContable.objects.get(pk=abierto.pk).delete()

        assert AsientoContable.objects.count() == 1

    def test_un_periodo_cerrado_no_se_reabre_por_fuera_del_servicio(self, en_cerrado):
        periodo = _periodo()
        filtro = PeriodoContable.objects.filter(pk=periodo.pk)

        periodo.estado = "ABIERTO"
        _rechaza(periodo.save)
        _rechaza(lambda: filtro.update(estado="ABIERTO"))
        _rechaza(lambda: filtro.update(fecha_fin=dt.date(2026, 1, 10)))
        _cerrar_sin_controles("2026-03")  # sin asientos: PROTECT no es lo que lo impide
        _rechaza(_periodo("2026-03").delete)
        _rechaza(PeriodoContable.objects.filter(periodo="2026-03").delete)

        periodo = _periodo()
        periodo.observaciones = "nota"
        periodo.save()
        assert _periodo().estado == "CERRADO"

    def test_la_autorizacion_es_explicita_y_se_cierra_al_salir(self, en_cerrado):
        asiento, _abierto = en_cerrado

        with periodo_cerrado_autorizado():
            AsientoContable.objects.filter(pk=asiento.pk).update(descripcion="autorizado")

        _rechaza(lambda: AsientoContable.objects.filter(pk=asiento.pk).update(descripcion="no"))

    def test_la_api_responde_422(self, api_admin, en_cerrado):
        asiento, _abierto = en_cerrado
        borrador = {
            "fecha": ENERO.isoformat(),
            "descripcion": "en cerrado",
            "movimientos": [
                {"cuenta_codigo": "110505", "debe": "10", "haber": "0"},
                {"cuenta_codigo": "413501", "debe": "0", "haber": "10"},
            ],
        }

        resp = api_admin.post(ASIENTOS, borrador, format="json")

        assert resp.status_code == 422, resp.content


# ── CTB-03 reapertura ────────────────────────────────────────────────────────
@pytest.mark.django_db
class TestReapertura:
    def test_un_admin_reabre_con_motivo_y_queda_registrado(
        self, api_admin, usuario_admin, semillas
    ):
        _cerrar_sin_controles("2026-01", "2026-02")

        resp = api_admin.post(_url("2026-01", "reabrir"), {"motivo": MOTIVO})

        assert resp.status_code == 200, resp.content
        assert resp.data["estado"] == "ABIERTO" and resp.data["fecha_cierre"] is None
        assert _periodo("2026-02").estado == "CERRADO"
        registro = BitacoraPeriodo.objects.get()
        assert (registro.accion, registro.motivo) == ("REAPERTURA", MOTIVO)
        assert registro.usuario.user == usuario_admin
        assert resp.data["bitacora"][0]["usuario_nombre"] == "Ana"
        _asiento("LC-5", ENERO, "110505", "413501", 10)

    def test_se_vuelve_a_cerrar_y_queda_el_historial(self, api_admin, semillas):
        _cerrar_sin_controles("2026-01")
        api_admin.post(_url("2026-01", "reabrir"), {"motivo": MOTIVO})

        resp = api_admin.post(_url("2026-01", "cerrar"), {"observaciones": "listo"})

        assert resp.status_code == 200, resp.content
        assert [r["accion"] for r in resp.data["bitacora"]] == ["CIERRE", "REAPERTURA"]

    @pytest.mark.parametrize("motivo", ["", "corto", "          "])
    def test_sin_motivo_no(self, api_admin, semillas, motivo):
        _cerrar_sin_controles("2026-01")

        resp = api_admin.post(_url("2026-01", "reabrir"), {"motivo": motivo})

        assert resp.status_code == 422, resp.content
        assert _periodo().estado == "CERRADO"

    def test_solo_admin(self, api_operador, api_visor, semillas):
        _cerrar_sin_controles("2026-01")

        for api in (api_operador, api_visor):
            assert api.post(_url("2026-01", "reabrir"), {"motivo": MOTIVO}).status_code == 403
            assert api.get(_url("2026-01", "vista-reapertura")).status_code == 403
        assert _periodo().estado == "CERRADO"

    def test_solo_un_periodo_cerrado(self, api_admin, semillas):
        resp = api_admin.post(_url("2026-01", "reabrir"), {"motivo": MOTIVO})

        assert resp.status_code == 422, resp.content
        assert not BitacoraPeriodo.objects.exists()

    def test_editar_el_estado_no_reabre(self, api_admin, semillas):
        _cerrar_sin_controles("2026-01")

        resp = api_admin.patch(f"{PERIODOS}{_periodo().uuid}/", {"estado": "ABIERTO"})

        assert resp.status_code == 422, resp.content
        assert _periodo().estado == "CERRADO"

    def test_un_periodo_con_historial_se_elimina_con_su_historial(self, api_admin, semillas):
        """Decision del usuario 2026-11-30: se elimina en cualquier estado, con su bitacora de cierres."""
        _cerrar_sin_controles("2026-12")
        api_admin.post(_url("2026-12", "reabrir"), {"motivo": MOTIVO})

        resp = api_admin.delete(f"{PERIODOS}{_periodo('2026-12').uuid}/")

        assert resp.status_code == 200, resp.content
        assert not PeriodoContable.objects.filter(periodo="2026-12").exists()

    def test_la_vista_previa_dice_si_se_contabiliza_solo(self, api_admin, semillas, settings):
        settings.CONTABILIDAD_CONTABILIZACION_AUTOMATICA = True
        _cerrar_sin_controles("2026-01")

        resp = api_admin.get(_url("2026-01", "vista-reapertura"))

        assert resp.status_code == 200, resp.content
        assert resp.data["contabilizacion_automatica"] is True
        assert resp.data["pendientes"] == []

    def test_el_panel_solo_lo_ve_un_admin(self, usuario_admin, usuario_operador, semillas):
        _cerrar_sin_controles("2026-01")
        visto = []
        for usuario in (usuario_admin, usuario_operador):
            cliente = Client()
            cliente.force_login(usuario)
            resp = cliente.get(f"{PERIODOS}{_periodo().uuid}/render-offcanvas/detalle/")
            assert resp.status_code == 200
            visto.append("ctb-reabrir-confirmar" in resp.content.decode())

        assert visto == [True, False]


# ── CTB-10 conciliacion al cierre ────────────────────────────────────────────
@pytest.fixture
def banco(semillas):
    _asiento("LC-B", ENERO, "111005", "413501", 1000)
    return CuentaBancaria.objects.create(
        nombre="Cuenta principal", banco="Banco", tipo="AHORROS", numero="123"
    )


def _extracto(cuenta, saldo, mes=1):
    return ExtractoBancario.objects.create(cuenta=cuenta, anio=2026, mes=mes, saldo_final=D(saldo))


def _cerrar(api, codigo="2026-01", **datos):
    return api.post(_url(codigo, "cerrar"), datos)


@pytest.mark.django_db
class TestConciliacionAlCierre:
    def test_cuadrado_cierra(self, api_admin, banco):
        _extracto(banco, 1000)

        assert _cerrar(api_admin).status_code == 200
        assert BitacoraPeriodo.objects.get().detalle == {"excepciones": []}

    def test_con_diferencia_no_cierra(self, api_admin, banco):
        _extracto(banco, 900)

        resp = _cerrar(api_admin)

        assert resp.status_code == 422, resp.content
        assert [str(b["tipo"]) for b in resp.data["bloqueos"]] == ["conciliacion_bancaria"]
        assert "100.00" in str(resp.data["bloqueos"][0]["detalle"])
        assert _periodo().estado == "ABIERTO"

    def test_sin_el_extracto_del_mes_no_cierra(self, api_admin, banco):
        _extracto(banco, 1000, mes=2)

        resp = _cerrar(api_admin)

        assert resp.status_code == 422, resp.content
        assert "Falta el extracto de 01/2026" in str(resp.data["bloqueos"][0]["detalle"])

    def test_con_excepcion_justificada_cierra_y_queda_registrada(self, api_admin, banco):
        _extracto(banco, 900)

        resp = _cerrar(api_admin, excepcion_conciliacion="El banco abona los intereses despues")

        assert resp.status_code == 200, resp.content
        registro = BitacoraPeriodo.objects.get()
        assert registro.motivo == "El banco abona los intereses despues"
        assert registro.detalle["excepciones"][0]["saldo_extractos"] == "900.00"

    def test_la_excepcion_exige_motivo(self, api_admin, banco):
        resp = _cerrar(api_admin, excepcion_conciliacion="porque si")

        assert resp.status_code == 422, resp.content
        assert _periodo().estado == "ABIERTO"

    def test_la_excepcion_no_salta_los_demas_controles(self, api_admin, banco):
        _asiento("LC-BOR", ENERO, "110505", "413501", 5, estado="BORRADOR")

        resp = _cerrar(api_admin, excepcion_conciliacion="El banco abona los intereses despues")

        assert resp.status_code == 422, resp.content
        assert [str(b["tipo"]) for b in resp.data["bloqueos"]] == ["asientos_en_borrador"]


# ── CTB-10 cierre anual ──────────────────────────────────────────────────────
@pytest.fixture
def anio_terminado(semillas, monkeypatch):
    """2026 completo y cerrado: ingreso 1000, gasto 300 y costo 200."""
    monkeypatch.setattr(timezone, "localdate", lambda *a, **k: dt.date(2027, 1, 15))
    Ejercicio.objects.update_or_create(
        anio=2026,
        defaults={"fecha_inicio": INICIO, "fecha_fin": FIN, "estado": "ABIERTO"},
    )
    gasto = _cuenta_de_clase("51")
    costo = _cuenta_de_clase("61")
    asientos = {
        "ingreso": _asiento("LC-I", ENERO, "110505", "413501", 1000, nit="900111222"),
        "gasto": _asiento("LC-G", FEBRERO, gasto, "110505", 300),
        "costo": _asiento("LC-C", FEBRERO, costo, "110505", 200),
    }
    _cerrar_sin_controles()
    return asientos


def _cuenta_de_clase(prefijo):
    return (
        CuentaContable.objects.filter(codigo__startswith=prefijo, nivel=6)
        .order_by("codigo")
        .values_list("codigo", flat=True)
        .first()
    )


def _cierre(api, **datos):
    return api.post(ANUAL, {"anio": 2026, **datos})


def _reportes():
    siguiente = dt.date(2027, 1, 31)
    reportes = {
        "esf": ef.situacion_financiera(FIN),
        "esf_siguiente_totales": ef._saldos_esf(siguiente)[0],
        "er": ef.estado_resultados(INICIO, FIN),
        "patrimonio": ef.cambios_patrimonio(INICIO, FIN),
        "flujo": ef.flujo_efectivo(INICIO, FIN),
        "pyg": estado_resultados_selector(INICIO, FIN),
        "terceros": auxiliar_terceros_selector(INICIO, FIN),
    }
    # La hora de emision no es un dato del libro: cambia si entre dos consultas cambia el minuto.
    for reporte in reportes.values():
        if isinstance(reporte, dict) and "informe" in reporte:
            reporte["informe"]["rotulos"].pop("fecha_generacion")
    return reportes


def _saldo(codigo):
    return sum(
        (m.debe - m.haber for m in MovimientoContable.objects.filter(cuenta_codigo=codigo)), D(0)
    )


@pytest.mark.django_db
class TestCierreAnual:
    def test_la_vista_previa_no_escribe(self, api_admin, anio_terminado):
        resp = api_admin.get(ANUAL, {"anio": 2026})

        assert resp.status_code == 200, resp.content
        assert resp.data["resultado"] == D(500)
        assert resp.data["bloqueos"] == []
        assert len(resp.data["lineas"]) == 4
        assert AsientoContable.objects.count() == 3

    def test_salda_las_cuentas_de_resultado_contra_la_utilidad(
        self, api_admin, usuario_admin, anio_terminado
    ):
        resp = _cierre(api_admin)

        assert resp.status_code == 201, resp.content
        cierre = AsientoContable.objects.get(uuid=resp.data["uuid"])
        assert (cierre.fecha, cierre.estado) == (FIN, "APROBADO")
        assert cierre.numero_comprobante and cierre.creado_por.user == usuario_admin
        assert cierre.debe_total == cierre.haber_total == D(1000)
        lineas = {m.cuenta_codigo: (m.debe, m.haber) for m in cierre.movimientos.all()}
        assert lineas["413501"] == (D(1000), D(0))
        assert lineas["360505"] == (D(0), D(500))
        assert cierre.movimientos.get(cuenta_codigo="413501").tercero_nit == "900111222"
        assert _saldo("413501") == 0
        assert _periodo("2026-12").estado == "CERRADO"
        assert cierre.numero in _periodo("2026-12").observaciones
        assert Ejercicio.objects.get(anio=2026).estado == "CERRADO"
        assert BitacoraPeriodo.objects.get().accion == "CIERRE_ANUAL"

    def test_los_estados_no_cambian_al_cerrar(self, api_admin, anio_terminado):
        antes = _reportes()

        assert _cierre(api_admin).status_code == 201

        despues = _reportes()
        for nombre, reporte in antes.items():
            assert despues[nombre] == reporte, nombre

    def test_la_utilidad_ya_trasladada_se_presenta_igual(self, api_admin, anio_terminado):
        with periodo_cerrado_autorizado():
            _asiento("LC-AP", INICIO, "110505", "360505", 700)
            _asiento("LC-TR", FEBRERO, "360505", "370505", 700)
        antes = _reportes()

        assert _cierre(api_admin).status_code == 201

        despues = _reportes()
        for nombre, reporte in antes.items():
            assert despues[nombre] == reporte, nombre

    def test_una_perdida_va_a_su_cuenta(self, api_admin, anio_terminado):
        gasto = anio_terminado["gasto"].movimientos.get(debe__gt=0).cuenta_codigo
        with periodo_cerrado_autorizado():
            _asiento("LC-G2", FEBRERO, gasto, "110505", 900)

        assert _cierre(api_admin).status_code == 201

        cierre = CierreAnualService.asiento_de(2026)
        perdida = cierre.movimientos.get(cuenta_codigo="361005")
        assert (perdida.debe, perdida.haber) == (D(400), D(0))

    def test_no_se_cierra_dos_veces(self, api_admin, anio_terminado):
        _cierre(api_admin)

        resp = _cierre(api_admin)

        assert resp.status_code == 422, resp.content
        assert AsientoContable.objects.count() == 4

    def test_solo_admin(self, api_operador, api_visor, anio_terminado):
        assert _cierre(api_operador).status_code == 403
        assert _cierre(api_visor).status_code == 403
        assert AsientoContable.objects.count() == 3

    def test_exige_los_meses_cerrados(self, api_admin, anio_terminado):
        api_admin.post(_url("2026-03", "reabrir"), {"motivo": MOTIVO})

        resp = _cierre(api_admin)

        assert resp.status_code == 422, resp.content
        assert "2026-03" in str(resp.data["detail"])
        assert AsientoContable.objects.count() == 3

    def test_el_anio_debe_haber_terminado(self, api_admin, semillas):
        _asiento("LC-I", ENERO, "110505", "413501", 1000)
        _cerrar_sin_controles()

        resp = _cierre(api_admin)

        assert resp.status_code == 422, resp.content
        assert "termina el 31/12/2026" in str(resp.data["detail"])

    def test_con_cierre_anual_no_se_reabre_un_mes(self, api_admin, anio_terminado):
        _cierre(api_admin)

        resp = api_admin.post(_url("2026-03", "reabrir"), {"motivo": MOTIVO})

        assert resp.status_code == 422, resp.content
        assert "cierre anual" in str(resp.data["periodo"])

    def test_se_elimina_y_se_vuelve_a_generar(self, api_admin, anio_terminado):
        primero = _cierre(api_admin).data["uuid"]

        assert api_admin.delete(f"{ASIENTOS}{primero}/").status_code == 200

        assert Ejercicio.objects.get(anio=2026).estado == "ABIERTO"
        assert BitacoraPeriodo.objects.filter(accion="ANULA_ANUAL").get().usuario is not None
        assert _saldo("413501") == D(-1000)
        assert _cierre(api_admin).status_code == 201

    def test_generarlo_de_nuevo_conserva_el_consecutivo(self, api_admin, anio_terminado):
        primero = AsientoContable.objects.get(uuid=_cierre(api_admin).data["uuid"])

        resp = api_admin.post(f"{ASIENTOS}{primero.uuid}/recrear/")

        assert resp.status_code == 201, resp.content
        nuevo = CierreAnualService.asiento_de(2026)
        assert str(nuevo.uuid) != str(primero.uuid)
        assert nuevo.numero_comprobante == primero.numero_comprobante
        assert Ejercicio.objects.get(anio=2026).estado == "CERRADO"

    def test_borrar_un_asiento_del_anio_actualiza_el_cierre(self, api_admin, anio_terminado):
        primero = AsientoContable.objects.get(uuid=_cierre(api_admin).data["uuid"])

        resp = api_admin.delete(f"{ASIENTOS}{anio_terminado['gasto'].uuid}/")

        assert resp.status_code == 200, resp.content
        nuevo = CierreAnualService.asiento_de(2026)
        assert nuevo.numero_comprobante == primero.numero_comprobante
        assert nuevo.movimientos.get(cuenta_codigo="360505").haber == D(800)
        assert AsientoContable.objects.count() == 3

    def test_sin_resultado_el_cierre_se_va_y_el_ejercicio_vuelve(self, api_admin, anio_terminado):
        _cierre(api_admin)
        servicio = ContabilidadBusinessService()

        for asiento in anio_terminado.values():
            servicio.eliminar_asiento(asiento.id)

        assert not AsientoContable.objects.exists()
        assert Ejercicio.objects.get(anio=2026).estado == "ABIERTO"

    def test_la_pantalla(self, usuario_admin, usuario_visor, anio_terminado):
        visto = []
        for usuario in (usuario_admin, usuario_visor):
            cliente = Client()
            cliente.force_login(usuario)
            resp = cliente.get(f"{PERIODOS}render-offcanvas/cierre-anual/?anio=2026")
            assert resp.status_code == 200, resp.content
            assert "360505" in resp.content.decode()
            visto.append("ctb-anual-confirmar" in resp.content.decode())

        assert visto == [True, False]
