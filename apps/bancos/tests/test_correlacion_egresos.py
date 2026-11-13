"""Entrega 2 del plan de CxP: correlacion de egresos del extracto con facturas de compra."""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    PropuestaPagoProveedor,
    TransaccionBancaria,
)
from apps.bancos.services.correlacion_egresos_service import (
    CorrelacionEgresosService as S,
)
from apps.bancos.services.correlacion_egresos_service import EstadoNoPermitido
from apps.facturas.models import Factura
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import CuentasPagar, PagoProveedor
from apps.proveedores.services.pagos_proveedor_service import PagoProveedorService

pytestmark = pytest.mark.django_db
BASE = "/api/v1/bancos/correlacion-egresos"


@pytest.fixture
def extracto():
    cuenta = CuentaBancaria.objects.create(
        nombre="Egresos", banco="DAVIVIENDA", tipo="AHORROS", numero="EG-0001"
    )
    return ExtractoBancario.objects.create(
        cuenta=cuenta, mes=3, anio=2026, saldo_inicial=0, saldo_final=0
    )


@pytest.fixture
def perfil(usuario_admin):
    return PerfilCRUDService.perfil_de(usuario_admin)


def _tx(extracto, valor, dia=20, desc="TRANSFERENCIA VIRTUAL"):
    return TransaccionBancaria.objects.create(
        extracto=extracto,
        fecha=date(2026, 3, dia),
        descripcion=desc,
        valor=-Decimal(str(valor)),
        saldo=Decimal("0"),
    )


def _factura(numero, total, nit="900111222", emision="2026-03-01T00:00:00Z", **kw):
    datos = {
        "numero": numero,
        "consecutivo": 1,
        "naturaleza": "COMPRA",
        "estado": "ACEPTADA",
        "fecha_emision": emision,
        "emisor_nit": nit,
        "emisor_razon_social": f"Proveedor {nit}",
        "receptor_nit": "800000001",
        "receptor_razon_social": "Receptor",
        "subtotal": Decimal(str(total)),
        "total": Decimal(str(total)),
    }
    datos.update(kw)
    return Factura.objects.create(**datos)


def _propuestas():
    return PropuestaPagoProveedor.objects.all()


class TestMotor:
    def test_valor_unico_con_una_factura_se_propone(self, extracto):
        f = _factura("EG-1", "250000")
        tx = _tx(extracto, "250000")
        r = S.proponer()
        assert r["creadas"] == 1
        p = _propuestas().get()
        assert p.transaccion_id == tx.id and p.resultado == "VALOR_UNICO"
        assert p.asignaciones == [
            {"factura_uuid": str(f.uuid), "numero": "EG-1", "monto": "250000.00"}
        ]
        assert p.estado == "PROPUESTA" and p.estado_aplicacion == "SIN_APLICAR"

    def test_combinacion_exacta_de_facturas_del_mismo_proveedor(self, extracto):
        _factura("EG-2A", "100000")
        _factura("EG-2B", "150000")
        _factura("EG-2X", "999999", nit="900333444")  # otro proveedor: no entra al reparto
        _tx(extracto, "250000")
        S.proponer()
        p = _propuestas().get()
        assert p.resultado == "COMBINACION_UNICA"
        assert sorted(a["numero"] for a in p.asignaciones) == ["EG-2A", "EG-2B"]

    def test_ambiguo_no_se_propone(self, extracto):
        _factura("EG-3A", "80000", nit="900111222")
        _factura("EG-3B", "80000", nit="900333444")  # dos proveedores, mismo saldo
        _tx(extracto, "80000")
        r = S.proponer()
        assert r["creadas"] == 0 and r["resumen"]["ambiguas"] == 1
        assert not _propuestas().exists()

    def test_dos_debitos_iguales_compiten_por_una_factura_y_no_se_proponen(self, extracto):
        _factura("EG-4", "60000")
        _tx(extracto, "60000", dia=10)
        _tx(extracto, "60000", dia=11)
        r = S.proponer()
        assert r["creadas"] == 0 and r["resumen"]["compiten_varios_debitos"] == 2

    def test_no_propone_pago_anterior_a_la_emision_ni_anterior_al_corte(self, extracto):
        _factura("EG-5", "70000", emision="2026-03-25T00:00:00Z")
        _tx(extracto, "70000", dia=20)  # antes de emitirse la factura
        TransaccionBancaria.objects.create(
            extracto=extracto,
            fecha=date(2025, 12, 31),  # el dia del corte: ya esta en la apertura
            descripcion="X",
            valor=Decimal("-70000"),
            saldo=0,
        )
        assert S.proponer()["creadas"] == 0

    def test_no_propone_facturas_anuladas_notas_credito_ni_pagadas(self, extracto):
        _factura("EG-6A", "30000", estado="ANULADA")
        _factura("EG-6B", "30000", tipo="NC")
        pagada = _factura("EG-6C", "30000", valor_pagado=Decimal("30000.00"))
        assert pagada.saldo == 0
        _tx(extracto, "30000")
        assert S.proponer()["creadas"] == 0

    def test_idempotente_y_dry_run_no_escribe(self, extracto):
        _factura("EG-7", "40000")
        _tx(extracto, "40000")
        assert S.proponer(dry_run=True)["propuestas"] and not _propuestas().exists()
        S.proponer()
        r2 = S.proponer()
        assert r2["creadas"] == 0 and r2["actualizadas"] == 1
        assert _propuestas().count() == 1

    def test_cambia_la_evidencia_la_abierta_queda_obsoleta(self, extracto):
        f = _factura("EG-8", "55000")
        _tx(extracto, "55000")
        S.proponer()
        _factura("EG-8B", "55000", nit="900555666")  # ahora hay dos explicaciones
        r = S.proponer()
        assert r["creadas"] == 0 and r["obsoletas"] == 1
        assert _propuestas().get().estado == "OBSOLETA"
        assert f.uuid

    def test_informa_sin_proponer_el_pago_previo_de_lote_o_manual(self, extracto):
        # La factura ya esta pagada por un pago LOTE del mismo monto y fecha que un debito: sin candidata
        # abierta, el debito NO se propone; se informa (insumo de la decision D-P1).
        otra = _factura("EG-9B", "100000", nit="900777888")
        c = CuentasPagar.objects.create(
            proveedor=_prov("900777888"),
            numero_factura="EG-9B",
            factura_uuid=otra.uuid,
            valor_total=Decimal("100000"),
            fecha_emision=date(2026, 3, 1),
            fecha_vencimiento=date(2026, 4, 1),
        )
        PagoProveedorService.registrar_pago(
            aplicaciones=[{"cuenta_pagar_uuid": c.uuid, "valor": "100000.00"}],
            fecha=date(2026, 3, 12),
            origen="LOTE",
        )
        _tx(extracto, "100000", dia=12)
        r = S.proponer()
        assert r["creadas"] == 0
        assert r["coinciden_con_pago_previo"][0]["pagos_previos"] == [
            {"factura": "EG-9B", "origen": "LOTE"}
        ]

    def test_informa_sin_proponer_el_neto_de_retenciones(self, extracto, monkeypatch):
        f = _factura("EG-9C", "100000")
        _tx(extracto, "96000", dia=12)
        monkeypatch.setattr(
            Factura, "total_retencion_fuente", property(lambda self: Decimal("4000.00"))
        )
        r = S.proponer()
        assert f.uuid and r["creadas"] == 0
        assert r["coinciden_con_neto_de_retenciones"][0]["facturas"] == ["EG-9C"]


def _prov(nit):
    from apps.proveedores.models import Proveedor

    return Proveedor.objects.get_or_create(
        numero_documento=nit,
        defaults={"razon_social": f"Prov {nit}", "tipo_documento": "NIT"},
    )[0]


class TestRevisionYAplicacion:
    def _lista(self, extracto, perfil, total="200000"):
        f = _factura("EG-R1", total)
        tx = _tx(extracto, total, dia=15)
        S.proponer()
        return f, tx, _propuestas().get()

    def test_confirmar_y_aplicar_abona_la_cxp_con_la_fecha_del_movimiento(self, extracto, perfil):
        f, tx, p = self._lista(extracto, perfil)
        S.confirmar(p, perfil)
        p.refresh_from_db()
        assert p.estado == "CONFIRMADA" and p.estado_aplicacion == "SIN_APLICAR"
        S.aplicar(p, perfil)
        p.refresh_from_db()
        assert p.estado_aplicacion == "APLICADA"
        f.refresh_from_db()
        assert f.saldo == 0 and f.estado_pago == "PAGADA"
        pago = PagoProveedor.objects.get(cuenta_pagar__factura_uuid=f.uuid)
        assert (pago.origen, pago.fecha, pago.monto) == ("BANCOS", tx.fecha, Decimal("200000.00"))
        ap = MovimientoBancarioAplicacion.objects.get(transaccion=tx)
        assert ap.propuesta_pago_id == p.pk and ap.origen_matching == "CORRELACION"
        assert [h["accion"] for h in p.historial] == ["PROPONER", "CONFIRMAR", "APLICAR"]

    def test_no_se_aplica_dos_veces_ni_sin_confirmar(self, extracto, perfil):
        _f, _tx, p = self._lista(extracto, perfil)
        with pytest.raises(EstadoNoPermitido):
            S.aplicar(p, perfil)
        S.confirmar(p, perfil)
        S.aplicar(p, perfil)
        with pytest.raises(EstadoNoPermitido):
            S.aplicar(p, perfil)
        assert PagoProveedor.objects.filter(origen="BANCOS", monto__gt=0).count() == 1

    def test_rechazar_exige_motivo_y_no_reaparece(self, extracto, perfil):
        _f, _tx, p = self._lista(extracto, perfil)
        with pytest.raises(ValidationError):
            S.rechazar(p, perfil, "  ")
        S.rechazar(p, perfil, "no es de esa factura")
        r = S.proponer()
        assert r["creadas"] == 0 and _propuestas().get().estado == "RECHAZADA"

    def test_confirmar_revalida_contra_el_saldo_de_hoy(self, extracto, perfil):
        f, _tx, p = self._lista(extracto, perfil)
        c = CuentasPagar.objects.create(
            proveedor=_prov("900111222"),
            numero_factura=f.numero,
            factura_uuid=f.uuid,
            valor_total=f.total,
            fecha_emision=date(2026, 3, 1),
            fecha_vencimiento=date(2026, 4, 1),
        )
        PagoProveedorService.registrar_pago(
            aplicaciones=[{"cuenta_pagar_uuid": c.uuid, "valor": "150000.00"}],
            medio="PSE",
            referencia="E-REV",
        )
        with pytest.raises(ValidationError):
            S.confirmar(p, perfil)

    def test_revertir_confirmacion_solo_sin_aplicaciones(self, extracto, perfil):
        _f, _tx, p = self._lista(extracto, perfil)
        S.confirmar(p, perfil)
        S.revertir(p, perfil, "me equivoque")
        p.refresh_from_db()
        assert p.estado == "PROPUESTA"
        S.confirmar(p, perfil)
        S.aplicar(p, perfil)
        with pytest.raises(ValidationError):
            S.revertir(p, perfil, "ya aplicada")

    def test_reversar_la_aplicacion_deja_reverso_enlazado_y_libera_la_factura(
        self, extracto, perfil
    ):
        from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService

        f, tx, p = self._lista(extracto, perfil)
        S.confirmar(p, perfil)
        S.aplicar(p, perfil)
        ap = MovimientoBancarioAplicacion.objects.get(transaccion=tx)
        MovimientoBancarioAplicacionCRUDService.eliminar_aplicacion(ap)
        f.refresh_from_db()
        assert f.saldo == Decimal("200000.00")
        original = PagoProveedor.objects.get(monto__gt=0, origen="BANCOS")
        reverso = PagoProveedor.objects.get(monto__lt=0)
        assert original.estado == "REVERSADO" and reverso.reversa_de_id == original.pk


class TestGuardEgreso:
    def test_no_aplica_un_debito_cuyo_pago_ya_se_registro_a_mano(self, extracto):
        from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService

        f = _factura("EG-G1", "90000")
        tx = _tx(extracto, "90000", dia=14)
        c = CuentasPagar.objects.create(
            proveedor=_prov("900111222"),
            numero_factura=f.numero,
            factura_uuid=f.uuid,
            valor_total=f.total,
            fecha_emision=date(2026, 3, 1),
            fecha_vencimiento=date(2026, 4, 1),
        )
        PagoProveedor.objects.create(
            cuenta_pagar=c, fecha=tx.fecha, monto=Decimal("90000"), origen="MANUAL"
        )
        with pytest.raises(ValidationError) as exc:
            MovimientoBancarioAplicacionCRUDService.crear_aplicacion(
                tx,
                {
                    "tipo_referencia": "FACTURA_COMPRA",
                    "referencia_uuid": f.uuid,
                    "monto_aplicado": Decimal("90000"),
                },
            )
        assert "doble_pago" in str(exc.value.detail)


class TestApi:
    def test_flujo_y_permisos(self, extracto, api_admin, api_operador, api_visor):
        f = _factura("EG-A1", "120000")
        _tx(extracto, "120000")
        assert (
            api_visor.post(f"{BASE}/ejecutar/", {"modo": "proponer"}, format="json").status_code
            == 403
        )
        dry = api_operador.post(f"{BASE}/ejecutar/", {"modo": "dry_run"}, format="json")
        assert dry.status_code == 200 and not _propuestas().exists()
        r = api_operador.post(f"{BASE}/ejecutar/", {"modo": "proponer"}, format="json")
        assert r.status_code == 200 and r.json()["creadas"] == 1
        lista = api_visor.get(f"{BASE}/propuestas/")
        assert lista.status_code == 200 and lista.json()["count"] == 1
        uuid = lista.json()["results"][0]["uuid"]
        assert (
            api_visor.post(f"{BASE}/propuestas/{uuid}/confirmar/", {}, format="json").status_code
            == 403
        )
        assert (
            api_operador.post(f"{BASE}/propuestas/{uuid}/confirmar/", {}, format="json").status_code
            == 200
        )
        # D-P2: aplicar la propuesta paga al proveedor -> solo un ADMIN (el OPERADOR confirma, no aplica)
        assert (
            api_operador.post(f"{BASE}/propuestas/{uuid}/aplicar/", {}, format="json").status_code
            == 403
        )
        ap = api_admin.post(f"{BASE}/propuestas/{uuid}/aplicar/", {}, format="json")
        assert ap.status_code == 200 and ap.json()["estado_aplicacion"] == "APLICADA"
        again = api_admin.post(f"{BASE}/propuestas/{uuid}/aplicar/", {}, format="json")
        assert again.status_code == 409
        detalle = api_visor.get(f"{BASE}/propuestas/{uuid}/")
        assert detalle.status_code == 200 and len(detalle.json()["historial"]) == 3
        f.refresh_from_db()
        assert f.saldo == 0
        assert api_admin.post(f"{BASE}/ejecutar/", {"modo": "x"}, format="json").status_code == 422
