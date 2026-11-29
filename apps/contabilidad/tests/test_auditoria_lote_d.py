"""
Auditoria contable 2026-11-27, lote D:

- CTB-09: un informe es definitivo solo con el periodo cerrado, sin excepciones criticas y con aprobacion registrada;
  todo informe lleva sus rotulos.
- CTB-01: un saldo de bancos en negativo sin extracto que lo muestre no se llama sobregiro, y los pagos fechados
  distinto del movimiento bancario que los respalda se avisan.
"""

import datetime as dt
import io
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone
from openpyxl import load_workbook

from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria
from apps.contabilidad.guarda import periodo_cerrado_autorizado
from apps.contabilidad.models import (
    AsientoContable,
    BitacoraPeriodo,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)
from apps.contabilidad.services import estados_financieros as ef
from apps.contabilidad.services import informe_service
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor

ASIENTOS = "/api/v1/contabilidad/asientos-contables/"
PERIODOS = "/api/v1/contabilidad/periodos-contables/"
D = Decimal
ENERO = dt.date(2026, 1, 15)
FIN_ENERO = dt.date(2026, 1, 31)
HOY = dt.date(2026, 11, 27)
DATOS = {
    "preparado_por": "Ana Perez",
    "certificado_por": "Carlos Ruiz",
    "tarjeta_profesional": "12345-T",
}


@pytest.fixture
def semillas(empresa, monkeypatch):
    monkeypatch.setattr(timezone, "localdate", lambda *a, **k: HOY)
    for comando in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante"):
        call_command(comando, verbosity=0)
    call_command("seed_periodos_contables", year="2026", verbosity=0)


def _asiento(numero, fecha, debe, haber, valor, estado="APROBADO"):
    asiento = AsientoContable.objects.create(
        numero=numero,
        fecha=fecha,
        descripcion="lote D",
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
            orden=orden,
        )
    return asiento


def _periodo(codigo="2026-01"):
    return PeriodoContable.objects.get(periodo=codigo)


def _cerrar(*codigos):
    PeriodoContable.objects.filter(periodo__in=codigos or ["2026-01"]).update(estado="CERRADO")


def _url(accion, codigo="2026-01"):
    return f"{PERIODOS}{_periodo(codigo).uuid}/{accion}/"


@pytest.fixture
def cuenta(semillas):
    return CuentaBancaria.objects.create(
        nombre="Cuenta principal", banco="Banco", tipo="AHORROS", numero="123"
    )


def _extracto(cuenta, saldo, mes=1):
    return ExtractoBancario.objects.create(cuenta=cuenta, anio=2026, mes=mes, saldo_final=D(saldo))


@pytest.fixture
def conciliado(cuenta):
    """Enero cerrado, con bancos del libro igual al extracto."""
    _asiento("LD-1", ENERO, "111005", "413501", 1000)
    extracto = _extracto(cuenta, 1000)
    _cerrar()
    return extracto


def _tipos(informe, severidad="critica"):
    return [e["tipo"] for e in informe["excepciones"] if e["severidad"] == severidad]


def _aprobar(api, codigo="2026-01", **datos):
    return api.post(_url("aprobar-informe", codigo), {**DATOS, **datos})


@pytest.mark.django_db
class TestAprobacion:
    def test_cerrado_sin_aprobar_es_preliminar(self, conciliado):
        informe = informe_service.naturaleza(FIN_ENERO)

        assert informe["definitivo"] is False
        assert informe["etiqueta"].endswith("PENDIENTE DE APROBACIÓN")
        assert _tipos(informe) == []
        assert informe["rotulos"]["estado_aprobacion"] == "Sin aprobacion"
        assert informe["rotulos"]["preparado_por"] == "No registrado"

    def test_aprobado_es_definitivo_y_lleva_los_rotulos(self, api_admin, conciliado):
        resp = _aprobar(api_admin)

        assert resp.status_code == 200, resp.content
        informe = informe_service.naturaleza(FIN_ENERO)
        assert informe["definitivo"] is True
        assert informe["etiqueta"] == "ESTADOS FINANCIEROS AL 31/01/2026"
        rotulos = informe["rotulos"]
        assert rotulos["preparado_por"] == "Ana Perez"
        assert rotulos["responsable_certificacion"] == "Carlos Ruiz (T.P. 12345-T)"
        assert rotulos["naturaleza_cifras"] == "Reales"
        assert "COP" in rotulos["moneda"]
        assert rotulos["estado_periodo"] == "2026-01 CERRADO"
        assert "Aprobado el" in rotulos["estado_aprobacion"]
        registro = BitacoraPeriodo.objects.get(accion="APRUEBA_INFORME")
        assert registro.usuario is not None and registro.detalle["huella"]

    def test_con_diferencia_de_bancos_no_se_aprueba(self, api_admin, conciliado):
        conciliado.saldo_final = D(900)
        conciliado.save()

        resp = _aprobar(api_admin)

        assert resp.status_code == 422, resp.content
        assert "100.00" in str(resp.data)
        informe = informe_service.naturaleza(FIN_ENERO)
        assert _tipos(informe) == ["conciliacion_bancaria"]
        assert informe["etiqueta"].endswith("CON EXCEPCIONES SIN RESOLVER")
        assert not BitacoraPeriodo.objects.exists()

    def test_una_excepcion_posterior_quita_lo_definitivo(self, api_admin, conciliado):
        _aprobar(api_admin)
        conciliado.saldo_final = D(900)
        conciliado.save()

        assert informe_service.naturaleza(FIN_ENERO)["definitivo"] is False

    def test_un_periodo_abierto_no_se_aprueba(self, api_admin, cuenta):
        resp = _aprobar(api_admin)

        assert resp.status_code == 422, resp.content
        assert informe_service.naturaleza(FIN_ENERO)["etiqueta"].endswith("PERIODO ABIERTO")

    def test_el_mes_anterior_abierto_impide_aprobar(self, api_admin, cuenta):
        _extracto(cuenta, 0, mes=2)
        _cerrar("2026-02")

        resp = _aprobar(api_admin, "2026-02")

        assert resp.status_code == 422, resp.content
        informe = informe_service.naturaleza(dt.date(2026, 2, 28))
        assert _tipos(informe) == ["periodos_anteriores_abiertos"]

    def test_un_borrador_impide_aprobar(self, api_admin, cuenta):
        _asiento("LD-B", ENERO, "110505", "413501", 5, estado="BORRADOR")
        _cerrar()

        assert _aprobar(api_admin).status_code == 422
        assert _tipos(informe_service.naturaleza(FIN_ENERO)) == ["asientos_borrador"]

    def test_un_corte_a_mitad_de_mes_es_parcial(self, api_admin, conciliado):
        _aprobar(api_admin)

        informe = informe_service.naturaleza(ENERO)

        assert informe["definitivo"] is False
        assert informe["etiqueta"].endswith("CORTE PARCIAL")

    def test_un_corte_futuro_es_proyectado(self, semillas):
        informe = informe_service.naturaleza(dt.date(2026, 12, 31))

        assert informe["etiqueta"].endswith("CORTE PROYECTADO")
        assert informe["rotulos"]["naturaleza_cifras"] == "Proyectadas"

    def test_exige_quien_lo_preparo(self, api_admin, conciliado):
        resp = _aprobar(api_admin, preparado_por="  ")

        assert resp.status_code == 422, resp.content
        assert not BitacoraPeriodo.objects.exists()

    def test_un_nombre_no_viaja_como_formula(self, api_admin, conciliado):
        _aprobar(api_admin, preparado_por="=HYPERLINK(1)")

        assert BitacoraPeriodo.objects.get().detalle["preparado_por"] == "HYPERLINK(1)"

    def test_no_se_aprueba_dos_veces(self, api_admin, conciliado):
        _aprobar(api_admin)

        assert _aprobar(api_admin).status_code == 422
        assert BitacoraPeriodo.objects.count() == 1

    def test_solo_admin(self, api_operador, api_visor, conciliado):
        for api in (api_operador, api_visor):
            assert _aprobar(api).status_code == 403
            assert api.post(_url("anular-informe"), {"motivo": "x" * 20}).status_code == 403
            assert api.get(_url("informe")).status_code == 200
        assert not BitacoraPeriodo.objects.exists()

    def test_anular_exige_motivo(self, api_admin, conciliado):
        _aprobar(api_admin)

        assert api_admin.post(_url("anular-informe"), {"motivo": "mal"}).status_code == 422
        resp = api_admin.post(_url("anular-informe"), {"motivo": "Falta la firma del contador"})

        assert resp.status_code == 200, resp.content
        assert informe_service.naturaleza(FIN_ENERO)["aprobacion"] == "SIN_APROBACION"
        assert BitacoraPeriodo.objects.count() == 2

    def test_no_se_anula_lo_que_no_esta_aprobado(self, api_admin, conciliado):
        resp = api_admin.post(_url("anular-informe"), {"motivo": "Falta la firma del contador"})

        assert resp.status_code == 422, resp.content

    def test_reabrir_deja_sin_aprobacion(self, api_admin, conciliado):
        _aprobar(api_admin)
        api_admin.post(_url("reabrir"), {"motivo": "Falta registrar un soporte"})
        assert api_admin.post(_url("cerrar"), {}).status_code == 200

        informe = informe_service.naturaleza(FIN_ENERO)

        assert informe["aprobacion"] == "SIN_APROBACION"
        assert informe["definitivo"] is False

    def test_si_cambia_el_libro_la_aprobacion_queda_desactualizada(self, api_admin, conciliado):
        _aprobar(api_admin)
        with periodo_cerrado_autorizado():
            _asiento("LD-2", ENERO, "110505", "413501", 10)

        informe = informe_service.naturaleza(FIN_ENERO)

        assert informe["aprobacion"] == "DESACTUALIZADA"
        assert informe["definitivo"] is False
        assert informe["rotulos"]["preparado_por"] == "No registrado"
        assert _aprobar(api_admin).status_code == 200
        assert informe_service.naturaleza(FIN_ENERO)["definitivo"] is True

    def test_generar_de_nuevo_lo_mismo_conserva_la_aprobacion(self, api_admin, conciliado):
        with periodo_cerrado_autorizado():
            original = _asiento("LD-2", ENERO, "110505", "413501", 10)
        _aprobar(api_admin)
        with periodo_cerrado_autorizado():
            original.delete()
            _asiento("LD-3", ENERO, "110505", "413501", 10)

        assert informe_service.naturaleza(FIN_ENERO)["definitivo"] is True


@pytest.mark.django_db
class TestPaquete:
    URL = ASIENTOS + "reporte-estados-financieros/?corte=2026-01-31"

    def test_el_paquete_abre_con_los_rotulos(self, api_admin, conciliado):
        antes = api_admin.get(self.URL).json()
        _aprobar(api_admin)
        despues = api_admin.get(self.URL).json()

        for paquete in (antes, despues):
            rotulo = paquete["tablas"][0]
            assert rotulo["rotulo"] is True
            assert rotulo["titulo"] == paquete["informe"]["etiqueta"]
            assert paquete["tablas"][1]["titulo"] == "Estado de Situación Financiera"
        assert antes["tablas"][0]["pie"] and despues["tablas"][0]["pie"] == []
        datos = dict(fila[1] for fila in despues["tablas"][0]["filas"])
        assert datos["Estado del informe"] == "Definitivo"
        assert datos["Responsable de preparación"] == "Ana Perez"

    def test_las_excepciones_viajan_en_el_excel(self, api_admin, conciliado):
        conciliado.saldo_final = D(900)
        conciliado.save()

        resp = api_admin.get(
            ASIENTOS + "reporte-estados-financieros-export/?corte=2026-01-31&formato=xlsx"
        )

        hoja = load_workbook(io.BytesIO(resp.content)).worksheets[0]
        textos = [str(c.value) for fila in hoja.iter_rows() for c in fila if c.value]
        assert "Excepción sin resolver" in textos
        assert any("100.00" in t for t in textos)
        pdf = api_admin.get(
            ASIENTOS + "reporte-estados-financieros-export/?corte=2026-01-31&formato=pdf"
        )
        assert pdf.content[:4] == b"%PDF"


def _lineas_pasivo(corte):
    reporte = ef.situacion_financiera(corte)
    lineas = {f["clave"]: f for s in reporte["secciones"] for f in s["lineas"]}
    return lineas["sobregiro_bancario"], reporte


@pytest.mark.django_db
class TestEfectivoNegativo:
    def test_sin_extracto_que_lo_muestre_es_un_saldo_sin_conciliar(self, cuenta):
        _asiento("LD-N", ENERO, "510506", "111005", 500)

        linea, reporte = _lineas_pasivo(FIN_ENERO)

        assert linea["etiqueta"] == "Saldo de bancos en negativo sin conciliar"
        assert linea["valor"] == D("500.00")
        assert reporte["verificacion"]["cuadra"]
        assert any("sin conciliar" in a for a in reporte["advertencias"])
        assert "efectivo_negativo_sin_extracto" in _tipos(reporte["informe"])

    def test_con_el_extracto_en_negativo_es_sobregiro(self, cuenta):
        _asiento("LD-N", ENERO, "510506", "111005", 500)
        _extracto(cuenta, -500)

        linea, reporte = _lineas_pasivo(FIN_ENERO)

        assert linea["etiqueta"] == "Sobregiro Bancario"
        assert _tipos(reporte["informe"]) == []

    def test_en_positivo_no_hay_excepcion(self, conciliado):
        linea, reporte = _lineas_pasivo(FIN_ENERO)

        assert linea["valor"] == 0
        assert linea["etiqueta"] == "Sobregiro Bancario"
        assert _tipos(reporte["informe"]) == []


def _pago(fecha_pago, fecha_banco, extracto, factura="FC-1", **campos):
    proveedor, _ = Proveedor.objects.get_or_create(
        numero_documento="900111222",
        defaults={"razon_social": "Proveedor Uno", "tipo_documento": "NIT"},
    )
    obligacion = CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=factura,
        fecha_emision=ENERO,
        fecha_vencimiento=FIN_ENERO,
        valor_total=D(100),
    )
    movimiento = TransaccionBancaria.objects.create(
        extracto=extracto, fecha=fecha_banco, descripcion="TRANSFERENCIA", valor=D(-300), saldo=D(0)
    )
    return PagoProveedor.objects.create(
        cuenta_pagar=obligacion,
        fecha=fecha_pago,
        monto=D(100),
        respaldo_transaccion_uuid=movimiento.uuid,
        contabilizar=False,
        **campos,
    )


@pytest.mark.django_db
class TestPagosConFechaDistinta:
    def test_se_avisa_sin_impedir_la_aprobacion(self, api_admin, conciliado):
        _pago(dt.date(2026, 11, 6), ENERO, conciliado)

        pagos = informe_service.pagos_con_fecha_distinta(FIN_ENERO)

        assert [(p["factura"], p["fecha_pago"], p["cruza_mes"]) for p in pagos] == [
            ("FC-1", "2026-11-06", True)
        ]
        assert pagos[0]["valor_movimiento"] == "300.00"
        assert _aprobar(api_admin).status_code == 200
        informe = informe_service.naturaleza(FIN_ENERO)
        assert informe["definitivo"] is True
        # La deuda de este pago no tiene asiento: tambien avisa la conciliacion contra Cuentas por pagar.
        assert _tipos(informe, "aviso") == ["diferencia_conciliacion", "pago_fecha_distinta"]
        assert api_admin.get(_url("informe")).data["pagos_fecha_distinta"] == pagos

    def test_la_misma_fecha_no_se_avisa(self, conciliado):
        _pago(ENERO, ENERO, conciliado)

        assert informe_service.pagos_con_fecha_distinta(FIN_ENERO) == []

    def test_solo_lo_que_toca_el_corte(self, conciliado):
        _pago(dt.date(2026, 11, 6), dt.date(2026, 10, 2), conciliado)

        assert informe_service.pagos_con_fecha_distinta(FIN_ENERO) == []
        assert len(informe_service.pagos_con_fecha_distinta(dt.date(2026, 10, 31))) == 1

    def test_un_pago_reversado_no_se_avisa(self, conciliado):
        _pago(dt.date(2026, 11, 6), ENERO, conciliado, estado="REVERSADO")

        assert informe_service.pagos_con_fecha_distinta(FIN_ENERO) == []


def _del_movimiento(asiento, extracto, modelo="TransaccionBancaria"):
    """Enlaza el asiento con un movimiento del extracto y devuelve el movimiento."""
    movimiento = TransaccionBancaria.objects.create(
        extracto=extracto, fecha=asiento.fecha, descripcion="TRASLADO", valor=D(-50), saldo=D(0)
    )
    with periodo_cerrado_autorizado():
        AsientoContable.objects.filter(pk=asiento.pk).update(
            documento_origen_app="bancos",
            documento_origen_modelo=modelo,
            documento_origen_id=movimiento.pk,
        )
    return movimiento


@pytest.mark.django_db
class TestAsientoDeMovimientoBancario:
    """Decision del usuario 2026-11-28 (CTB-08, opcion A): ningun extractor genera de nuevo estos asientos."""

    def test_no_se_depura_aunque_desaparezca_el_movimiento(self, conciliado):
        asiento = AsientoContable.objects.get(numero="LD-1")
        _del_movimiento(asiento, conciliado).delete()

        assert ContabilidadBusinessService.depurar_asientos_sin_documento() == 0
        assert AsientoContable.objects.filter(pk=asiento.pk).exists()

    def test_el_de_una_aplicacion_que_se_quito_si_se_depura(self, conciliado):
        asiento = AsientoContable.objects.get(numero="LD-1")
        _del_movimiento(asiento, conciliado, modelo="MovimientoBancarioAplicacion")

        assert ContabilidadBusinessService.depurar_asientos_sin_documento() == 1
        assert not AsientoContable.objects.filter(pk=asiento.pk).exists()

    def test_el_informe_avisa_el_que_quedo_sin_movimiento(self, api_admin, conciliado):
        movimiento = _del_movimiento(AsientoContable.objects.get(numero="LD-1"), conciliado)
        assert _tipos(informe_service.naturaleza(FIN_ENERO), "aviso") == []

        movimiento.delete()

        informe = informe_service.naturaleza(FIN_ENERO)
        assert _tipos(informe, "aviso") == ["asiento_sin_movimiento_bancario"]
        assert "LD-1" in informe["excepciones"][0]["detalle"]
        assert _aprobar(api_admin).status_code == 200  # avisa, no impide
        assert _tipos(informe_service.naturaleza(dt.date(2025, 12, 31)), "aviso") == []

    def test_no_se_genera_de_nuevo_y_no_se_borra(self, api_admin, conciliado):
        asiento = AsientoContable.objects.get(numero="LD-1")
        _del_movimiento(asiento, conciliado)

        resp = api_admin.post(f"{ASIENTOS}{asiento.uuid}/recrear/")

        assert resp.status_code == 422, resp.content
        assert "movimiento bancario" in str(resp.data)
        assert AsientoContable.objects.filter(pk=asiento.pk).exists()


@pytest.mark.django_db
class TestPantalla:
    def _html(self, usuario):
        cliente = Client()
        cliente.force_login(usuario)
        resp = cliente.get(f"{PERIODOS}{_periodo().uuid}/render-offcanvas/detalle/")
        assert resp.status_code == 200, resp.content
        return resp.content.decode()

    def test_aprobar_solo_lo_ve_un_admin(self, usuario_admin, usuario_operador, conciliado):
        assert "ctb-aprobar-confirmar" in self._html(usuario_admin)
        assert "ctb-aprobar-confirmar" not in self._html(usuario_operador)

    def test_con_excepciones_no_se_ofrece_aprobar(self, usuario_admin, conciliado):
        conciliado.saldo_final = D(900)
        conciliado.save()
        _pago(dt.date(2026, 11, 6), ENERO, conciliado)

        html = self._html(usuario_admin)

        assert "ctb-aprobar-confirmar" not in html
        assert "Sin resolver" in html and "FC-1" in html

    def test_los_pagos_de_otro_mes_se_pueden_ver_solos(self, usuario_admin, conciliado):
        _pago(dt.date(2026, 11, 6), ENERO, conciliado)
        _pago(dt.date(2026, 1, 20), ENERO, conciliado, factura="FC-2")

        html = self._html(usuario_admin)

        assert "Ver solo los de otro mes (1)" in html
        assert "#ctb-solo-otro-mes:checked) tbody tr:not(.table-warning)" in html

    def test_sin_pagos_de_otro_mes_no_hay_filtro(self, usuario_admin, conciliado):
        _pago(dt.date(2026, 1, 20), ENERO, conciliado)

        html = self._html(usuario_admin)

        assert "Pagos con fecha distinta" in html
        assert "ctb-solo-otro-mes" not in html

    def test_aprobado_ofrece_anular(self, api_admin, usuario_admin, conciliado):
        _aprobar(api_admin)

        html = self._html(usuario_admin)

        assert "ctb-anular-confirmar" in html and "ctb-aprobar-confirmar" not in html
        assert "Preparado por Ana Perez" in html
