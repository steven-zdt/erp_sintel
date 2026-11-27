"""
Auditoria contable 2026-11-27, lote B:

- CTB-05: sin reversos (decision del usuario 2026-11-27): un asiento se borra y se genera de nuevo desde su
  documento, arrastrando lo que depende de el.
- CTB-06: al aprobar se asigna un consecutivo de comprobante y queda registrado quien creo el asiento.
- CTB-07: una cuenta puede exigir tercero; el pago de nomina queda a nombre de cada empleado.
"""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.clientes.models import Cartera, Cliente
from apps.clientes.services.retenciones_practicadas_service import (
    RetencionesPracticadasService,
)
from apps.contabilidad.integracion.extractores import extractores_disponibles
from apps.contabilidad.integracion.extractores.pagos_nomina import _pasivo_por_empleado
from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
    Retencion,
    TipoComprobante,
)
from apps.empleados.models import Empleado, PeriodoNomina
from apps.empleados.tests.test_lote5_anular_pagada import _devengo
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService

ASIENTOS = "/api/v1/contabilidad/asientos-contables/"
CUENTAS = "/api/v1/contabilidad/cuentas-contables/"
D = Decimal
DOCUMENTO = {
    "documento_origen_app": "facturas",
    "documento_origen_modelo": "Factura",
    "documento_origen_id": 999999,
}


def _mes(fecha, estado="ABIERTO"):
    inicio = fecha.replace(day=1)
    fin = (inicio + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    periodo, _ = PeriodoContable.objects.get_or_create(
        periodo=f"{inicio:%Y-%m}",
        defaults={"fecha_inicio": inicio, "fecha_fin": fin, "estado": estado},
    )
    return periodo


@pytest.fixture
def hoy(db):
    fecha = timezone.localdate()
    _mes(fecha)
    return fecha


@pytest.fixture
def cuentas(db):
    return (
        CuentaContable.objects.create(codigo="110505", nombre="Caja", tipo="ACTIVO", nivel=6),
        CuentaContable.objects.create(
            codigo="220505", nombre="Proveedores", tipo="PASIVO", nivel=6
        ),
    )


def _payload(cuentas, fecha, nit="", **extra):
    return {
        "fecha": str(fecha),
        "descripcion": "lote B",
        "movimientos": [
            {"cuenta_id": cuentas[0].id, "debe": "100", "haber": "0"},
            {"cuenta_id": cuentas[1].id, "debe": "0", "haber": "100", "tercero_nit": nit},
        ],
        **extra,
    }


def _crear(api, cuentas, fecha, **extra):
    resp = api.post(ASIENTOS, _payload(cuentas, fecha, **extra), format="json")
    assert resp.status_code == 201, resp.content
    return AsientoContable.objects.get(uuid=resp.data["uuid"])


def _aprobar(api, asiento):
    return api.post(f"{ASIENTOS}{asiento.uuid}/aprobar/")


def _asiento_orm(cuentas, fecha, numero="LB-1", estado="APROBADO", **extra):
    asiento = AsientoContable.objects.create(
        numero=numero,
        fecha=fecha,
        descripcion="lote B",
        estado=estado,
        debe_total=D(100),
        haber_total=D(100),
        **extra,
    )
    for orden, (cuenta, debe, haber) in enumerate(
        ((cuentas[0], 100, 0), (cuentas[1], 0, 100)), start=1
    ):
        MovimientoContable.objects.create(
            asiento=asiento,
            cuenta=cuenta,
            cuenta_codigo=cuenta.codigo,
            debe=D(debe),
            haber=D(haber),
            orden=orden,
        )
    return asiento


# ── CTB-06 consecutivo y autoria ─────────────────────────────────────────────
@pytest.mark.django_db
class TestConsecutivoYAutoria:
    def test_el_borrador_no_consume_numero_y_aprobar_lo_asigna_una_vez(
        self, api_admin, cuentas, hoy
    ):
        primero = _crear(api_admin, cuentas, hoy)
        segundo = _crear(api_admin, cuentas, hoy)
        assert not primero.numero_comprobante

        assert _aprobar(api_admin, primero).status_code == 200
        assert _aprobar(api_admin, primero).status_code == 200  # doble clic
        assert _aprobar(api_admin, segundo).status_code == 200

        primero.refresh_from_db()
        segundo.refresh_from_db()
        diario = TipoComprobante.objects.get(codigo="CD")
        assert primero.tipo_comprobante_ref == diario
        assert primero.numero_comprobante != segundo.numero_comprobante
        assert int(segundo.numero_comprobante[-5:]) == int(primero.numero_comprobante[-5:]) + 1
        assert diario.consecutivo_actual == int(segundo.numero_comprobante[-5:]) + 1

    def test_usa_el_consecutivo_del_tipo_declarado(self, api_admin, cuentas, hoy):
        tipo, _ = TipoComprobante.objects.update_or_create(
            codigo="ZZ", defaults={"nombre": "Prueba", "prefijo": "ZZ-", "consecutivo_actual": 7}
        )
        asiento = _crear(api_admin, cuentas, hoy, tipo_comprobante_id=tipo.id)

        _aprobar(api_admin, asiento)

        asiento.refresh_from_db()
        assert asiento.numero_comprobante == "ZZ-00007"

    def test_crear_ya_aprobado_tambien_numera(self, api_admin, cuentas, hoy):
        asiento = _crear(api_admin, cuentas, hoy, estado="APROBADO")

        assert asiento.numero_comprobante

    def test_aprobar_por_patch_tambien_numera(self, api_admin, cuentas, hoy):
        asiento = _crear(api_admin, cuentas, hoy)

        resp = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"estado": "APROBADO"}, format="json")

        assert resp.status_code == 200, resp.content
        asiento.refresh_from_db()
        assert asiento.numero_comprobante

    def test_el_cliente_no_fija_el_consecutivo(self, api_admin, cuentas, hoy):
        resp = api_admin.post(
            ASIENTOS, _payload(cuentas, hoy, numero_comprobante="CD-99999"), format="json"
        )
        assert resp.status_code == 422, resp.content

        asiento = _crear(api_admin, cuentas, hoy)
        resp = api_admin.patch(
            f"{ASIENTOS}{asiento.uuid}/", {"numero_comprobante": "CD-99999"}, format="json"
        )
        assert resp.status_code == 422, resp.content

    def test_guarda_quien_lo_creo_y_el_cliente_no_lo_elige(
        self, api_admin, usuario_admin, usuario_operador, cuentas, hoy
    ):
        otro = PerfilCRUDService.perfil_de(usuario_operador)

        asiento = _crear(api_admin, cuentas, hoy, creado_por_id=otro.id, creado_por=otro.id)

        assert asiento.creado_por == PerfilCRUDService.perfil_de(usuario_admin)
        detalle = api_admin.get(f"{ASIENTOS}{asiento.uuid}/").data
        assert detalle["creado_por_nombre"] == "Ana"


# ── CTB-07 tercero obligatorio ───────────────────────────────────────────────
@pytest.mark.django_db
class TestTerceroObligatorio:
    @pytest.fixture
    def exigente(self, cuentas):
        cuentas[1].exige_tercero = True
        cuentas[1].save(update_fields=["exige_tercero"])
        return cuentas

    def test_sin_nit_no_se_aprueba_ni_gasta_numero(self, api_admin, exigente, hoy):
        asiento = _crear(api_admin, exigente, hoy)

        resp = _aprobar(api_admin, asiento)

        assert resp.status_code == 422, resp.content
        assert "220505" in str(resp.content, "utf-8")
        asiento.refresh_from_db()
        assert asiento.estado == "BORRADOR"
        assert asiento.fecha_aprobacion is None
        assert not asiento.numero_comprobante
        assert not TipoComprobante.objects.filter(codigo="CD", consecutivo_actual__gt=1).exists()

    def test_con_nit_se_aprueba(self, api_admin, exigente, hoy):
        asiento = _crear(api_admin, exigente, hoy, nit="900123456")

        assert _aprobar(api_admin, asiento).status_code == 200

    def test_crear_ya_aprobado_sin_nit_no_deja_nada(self, api_admin, exigente, hoy):
        resp = api_admin.post(ASIENTOS, _payload(exigente, hoy, estado="APROBADO"), format="json")

        assert resp.status_code == 422, resp.content
        assert not AsientoContable.objects.exists()

    def test_aprobar_por_patch_sin_nit_se_rechaza(self, api_admin, exigente, hoy):
        asiento = _crear(api_admin, exigente, hoy)

        resp = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"estado": "APROBADO"}, format="json")

        assert resp.status_code == 422, resp.content
        asiento.refresh_from_db()
        assert asiento.estado == "BORRADOR"

    def test_la_marca_se_guarda_por_api_y_otro_patch_no_la_borra(self, api_admin, cuentas):
        url = f"{CUENTAS}{cuentas[1].uuid}/"

        assert api_admin.patch(url, {"exige_tercero": True}, format="json").status_code == 200
        assert api_admin.patch(url, {"nombre": "Nacionales"}, format="json").status_code == 200

        assert api_admin.get(url).data["exige_tercero"] is True


# ── CTB-05 eliminar y generar de nuevo ───────────────────────────────────────
def _contabilizar(nombre):
    resultado = extractores_disponibles()[nombre]().contabilizar_pendientes()
    assert resultado["contabilizados"] and not resultado["errores"], resultado
    return AsientoContable.objects.latest("id")


def _recrear(api, asiento):
    return api.post(f"{ASIENTOS}{asiento.uuid}/recrear/")


def _por_cuenta(asiento):
    return {m.cuenta_codigo: (m.debe, m.haber) for m in asiento.movimientos.all()}


@pytest.fixture
def semillas(empresa):
    for comando in ("seed_cuentas_puc_pymes", "seed_tipos_comprobante", "seed_reglas_contables"):
        call_command(comando, verbosity=0)
    for anio in {2026, timezone.localdate().year}:
        call_command("seed_periodos_contables", year=str(anio), verbosity=0)


@pytest.fixture
def pago_nomina(semillas, api_admin):
    """Pago de un periodo de nomina contabilizado desde su documento y aprobado."""
    devengo = _devengo("PAGADO")
    devengo.periodo = PeriodoNomina.objects.create(
        periodo_mes="2026-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2026-01-31",
        fecha_pago="2026-01-31",
        estado="PAGADO",
    )
    devengo.save()
    asiento = _contabilizar("pagos_nomina")
    assert _aprobar(api_admin, asiento).status_code == 200
    asiento.refresh_from_db()
    return asiento, devengo


@pytest.mark.django_db
class TestGenerarDeNuevo:
    def test_borra_y_crea_con_los_datos_de_hoy(self, api_admin, usuario_admin, pago_nomina):
        anterior, devengo = pago_nomina
        devengo.neto_pagar = D("1500000.00")
        devengo.save()

        resp = _recrear(api_admin, anterior)

        assert resp.status_code == 201, resp.content
        nuevo = AsientoContable.objects.get()  # uno solo: sin reverso ni copia
        assert str(nuevo.uuid) == resp.data["uuid"] != str(anterior.uuid)
        assert nuevo.estado == "APROBADO"
        assert nuevo.numero_comprobante == anterior.numero_comprobante
        assert nuevo.creado_por == PerfilCRUDService.perfil_de(usuario_admin)
        assert _por_cuenta(nuevo) == {
            "250505": (D("1500000.00"), D("0")),
            "111005": (D("0"), D("1500000.00")),
        }
        assert nuevo.movimientos.get(cuenta_codigo="250505").tercero_nit == "1010101010"
        assert not MovimientoContable.objects.exclude(asiento=nuevo).exists()

    def test_un_cerrado_sigue_cerrado(self, api_admin, pago_nomina):
        asiento, _devengo_ = pago_nomina
        AsientoContable.objects.filter(pk=asiento.pk).update(estado="CERRADO")

        resp = _recrear(api_admin, asiento)

        assert resp.status_code == 201, resp.content
        assert resp.data["estado"] == AsientoContable.objects.get().estado == "CERRADO"

    def test_un_borrador_sigue_en_borrador(self, api_admin, pago_nomina):
        asiento, _devengo_ = pago_nomina
        AsientoContable.objects.filter(pk=asiento.pk).update(
            estado="BORRADOR", numero_comprobante=None
        )

        resp = _recrear(api_admin, asiento)

        assert resp.status_code == 201, resp.content
        nuevo = AsientoContable.objects.get()
        assert (nuevo.estado, nuevo.numero_comprobante) == ("BORRADOR", None)

    def test_tambien_en_un_periodo_cerrado_y_queda_anotado(self, api_admin, pago_nomina):
        anterior, _devengo_ = pago_nomina
        PeriodoContable.objects.filter(periodo="2026-01").update(estado="CERRADO")

        resp = _recrear(api_admin, anterior)

        assert resp.status_code == 201, resp.content
        assert AsientoContable.objects.get().estado == "APROBADO"
        periodo = PeriodoContable.objects.get(periodo="2026-01")
        assert periodo.estado == "CERRADO"
        assert anterior.numero in periodo.observaciones

    def test_si_el_documento_ya_no_genera_asiento_no_se_borra_nada(self, api_admin, pago_nomina):
        anterior, devengo = pago_nomina
        PeriodoNomina.objects.filter(pk=devengo.periodo_id).update(estado="APROBADO")

        resp = _recrear(api_admin, anterior)

        assert resp.status_code == 422, resp.content
        assert "No se elimin" in str(resp.content, "utf-8")
        assert list(AsientoContable.objects.values_list("uuid", flat=True)) == [anterior.uuid]
        assert anterior.movimientos.count() == 2

    def test_si_falla_al_generar_no_se_borra_nada(self, api_admin, pago_nomina):
        anterior, _devengo_ = pago_nomina
        CuentaContable.objects.filter(codigo="250505").update(exige_tercero=True)
        Empleado.objects.update(numero_documento="")  # el asiento nuevo saldria sin tercero

        resp = _recrear(api_admin, anterior)

        assert resp.status_code == 422, resp.content
        assert list(AsientoContable.objects.values_list("uuid", flat=True)) == [anterior.uuid]
        assert anterior.movimientos.count() == 2

    def test_un_asiento_manual_no_se_genera(self, api_admin, cuentas, hoy):
        asiento = _asiento_orm(cuentas, hoy)

        resp = _recrear(api_admin, asiento)

        assert resp.status_code == 422, resp.content
        assert AsientoContable.objects.count() == 1

    def test_solo_admin(self, api_operador, api_visor, pago_nomina):
        asiento, _devengo_ = pago_nomina

        assert _recrear(api_operador, asiento).status_code == 403
        assert _recrear(api_visor, asiento).status_code == 403
        assert AsientoContable.objects.get().uuid == asiento.uuid

    def test_el_boton_solo_lo_ve_un_admin_y_solo_con_documento(
        self, usuario_admin, usuario_operador, cuentas, hoy
    ):
        from django.test import Client

        con = _asiento_orm(cuentas, hoy, **DOCUMENTO)
        sin = _asiento_orm(cuentas, hoy, numero="LB-2")
        visto = []
        for usuario, asiento in (
            (usuario_admin, con),
            (usuario_operador, con),
            (usuario_admin, sin),
        ):
            cliente = Client()
            cliente.force_login(usuario)
            resp = cliente.get(f"{ASIENTOS}{asiento.uuid}/render-offcanvas/detalle/")
            assert resp.status_code == 200
            visto.append("ctb-rec-confirmar" in resp.content.decode())

        assert visto == [True, False, False]


@pytest.fixture
def venta_con_ajuste(semillas, empresa):
    """Factura de venta causada y, despues, la retencion que practico el cliente (dos asientos)."""
    cliente = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900860947",
        razon_social="Focus Pruebas SAS",
        regimen_tributario="ORDINARIO",
    )
    factura = Factura.objects.create(
        numero="FST901",
        consecutivo=901,
        naturaleza="VENTA",
        tipo="FE",
        estado="ACEPTADA",
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision=timezone.now(),
        subtotal=D("1000000.00"),
        impuestos=D("190000.00"),
        total=D("1190000.00"),
    )
    Cartera.objects.create(
        cliente=cliente,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        fecha_emision=timezone.localdate(),
        fecha_vencimiento=timezone.localdate() + dt.timedelta(days=30),
        valor_total=factura.total,
    )
    venta = _contabilizar("facturas")
    RetencionesPracticadasService.registrar(
        factura.uuid,
        [{"tipo": "RETEIVA", "monto": "28500", "base": "190000", "porcentaje": "15"}],
    )
    _contabilizar("retenciones_cliente")
    assert AsientoContable.objects.count() == 2
    return venta


@pytest.mark.django_db
class TestCascada:
    def test_generar_la_venta_de_nuevo_absorbe_el_ajuste(self, api_admin, venta_con_ajuste):
        resp = _recrear(api_admin, venta_con_ajuste)

        assert resp.status_code == 201, resp.content
        venta = AsientoContable.objects.get()
        cuentas_venta = _por_cuenta(venta)
        assert cuentas_venta["130505"] == (D("1161500.00"), D("0"))
        assert cuentas_venta["135517"] == (D("28500.00"), D("0"))
        assert Retencion.objects.get().asiento_contable == venta
        pendientes = extractores_disponibles()["retenciones_cliente"]().extraer_pendientes()
        assert pendientes == []

    def test_generar_el_ajuste_de_nuevo_lo_deja_enlazado(self, api_admin, venta_con_ajuste):
        ajuste = AsientoContable.objects.get(documento_origen_modelo="Retencion")

        resp = _recrear(api_admin, ajuste)

        assert resp.status_code == 201, resp.content
        nuevo = AsientoContable.objects.get(documento_origen_modelo="Retencion")
        assert nuevo.pk != ajuste.pk
        assert Retencion.objects.get().asiento_contable == nuevo
        assert AsientoContable.objects.filter(pk=venta_con_ajuste.pk).exists()

    def test_en_periodo_cerrado_el_ajuste_conserva_su_fecha(self, api_admin, venta_con_ajuste):
        ajuste = AsientoContable.objects.get(documento_origen_modelo="Retencion")
        antes = timezone.localdate() - dt.timedelta(days=62)
        AsientoContable.objects.filter(pk=ajuste.pk).update(fecha=antes)
        Factura.objects.update(fecha_emision=timezone.now() - dt.timedelta(days=62))
        PeriodoContable.objects.get_or_create(
            periodo=f"{antes:%Y-%m}",
            defaults={
                "fecha_inicio": antes.replace(day=1),
                "fecha_fin": antes,
                "estado": "ABIERTO",
            },
        )
        PeriodoContable.objects.filter(periodo=f"{antes:%Y-%m}").update(estado="CERRADO")

        resp = _recrear(api_admin, ajuste)

        assert resp.status_code == 201, resp.content
        assert AsientoContable.objects.get(documento_origen_modelo="Retencion").fecha == antes

    def test_eliminar_la_venta_se_lleva_el_ajuste(self, api_admin, venta_con_ajuste):
        AsientoContable.objects.filter(pk=venta_con_ajuste.pk).update(estado="APROBADO")

        resp = api_admin.delete(f"{ASIENTOS}{venta_con_ajuste.uuid}/")

        assert resp.status_code == 204, resp.content
        assert not AsientoContable.objects.exists()
        assert not MovimientoContable.objects.exists()
        assert Retencion.objects.get().asiento_contable is None


@pytest.mark.django_db
class TestEliminarAprobado:
    def test_un_admin_elimina_un_asiento_manual_aprobado(self, api_admin, cuentas, hoy):
        asiento = _asiento_orm(cuentas, hoy)

        assert api_admin.delete(f"{ASIENTOS}{asiento.uuid}/").status_code == 204
        assert not AsientoContable.objects.exists()
        assert not MovimientoContable.objects.exists()

    def test_los_demas_roles_no(self, api_operador, api_visor, cuentas, hoy):
        asiento = _asiento_orm(cuentas, hoy)

        for api in (api_operador, api_visor):
            assert api.delete(f"{ASIENTOS}{asiento.uuid}/").status_code == 403
        assert AsientoContable.objects.count() == 1


# ── CTB-07 pago de nomina por empleado ───────────────────────────────────────
def test_el_pago_de_nomina_separa_el_pasivo_por_empleado():
    class Empleado:
        def __init__(self, pk):
            self.id, self.numero_documento, self.nombre_completo = pk, f"10{pk}", f"Persona {pk}"

    class Devengo:
        def __init__(self, empleado, neto):
            self.empleado, self.empleado_id, self.neto_pagar = empleado, empleado.id, D(neto)

    uno, dos = Empleado(1), Empleado(2)

    lineas = _pasivo_por_empleado([Devengo(dos, 300), Devengo(uno, 100), Devengo(uno, 50)])

    assert [(li.tercero.nit, li.monto, li.lado) for li in lineas] == [
        ("101", D(150), "DEBE"),
        ("102", D(300), "DEBE"),
    ]
