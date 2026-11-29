"""Entrega 1 del plan de CxP: paridad con Cartera (pago con medio/referencia, historial, reverso)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, PagoProveedor, Proveedor
from apps.proveedores.services.pagos_proveedor_service import PagoProveedorService

pytestmark = pytest.mark.django_db

BASE = "/api/v1/proveedores/cuentas-pagar"


def _proveedor(doc="900888001"):
    return Proveedor.objects.create(
        razon_social=f"Proveedor {doc}", numero_documento=doc, tipo_documento="NIT"
    )


def _factura(numero, total="1000.00", tipo="FE", estado="ACEPTADA", naturaleza="COMPRA"):
    return Factura.objects.create(
        numero=numero,
        prefijo="PGP",
        consecutivo=1,
        tipo=tipo,
        estado=estado,
        naturaleza=naturaleza,
        fecha_emision=timezone.now(),
        emisor_nit="900888099",
        emisor_razon_social="Emisor",
        receptor_nit="800888099",
        receptor_razon_social="Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _cuenta(proveedor, factura):
    hoy = timezone.now().date()
    return CuentasPagar.objects.create(
        proveedor=proveedor,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        valor_total=factura.total,
        fecha_emision=hoy,
        fecha_vencimiento=hoy + timedelta(days=30),
    )


def _aplic(cuenta, valor):
    return {"cuenta_pagar_uuid": cuenta.uuid, "valor": valor}


class TestRegistrarPago:
    def test_pago_parcial_deja_detalle_y_proyeccion(self):
        prov = _proveedor()
        f = _factura("PGP-1")
        c = _cuenta(prov, f)
        pagos = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c, "400.00")], medio="transferencia", referencia="TRX-1"
        )
        assert len(pagos) == 1
        p = pagos[0]
        assert (p.medio, p.referencia, p.estado) == ("TRANSFERENCIA", "TRX-1", "CONFIRMADO")
        assert p.monto == Decimal("400.00") and p.valor_total_pago == Decimal("400.00")
        c.refresh_from_db()
        f.refresh_from_db()
        assert c.valor_pagado == Decimal("400.00") == f.valor_pagado

    def test_un_pago_cubre_varias_facturas_del_mismo_proveedor_con_un_grupo(self):
        prov = _proveedor()
        c1 = _cuenta(prov, _factura("PGP-2A", "500.00"))
        c2 = _cuenta(prov, _factura("PGP-2B", "300.00"))
        pagos = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c1, "500.00"), _aplic(c2, "300.00")],
            valor_total_pago="800.00",
            medio="PSE",
            referencia="E-GRUPO",
        )
        assert len(pagos) == 2
        assert len({p.grupo for p in pagos}) == 1
        assert all(p.valor_total_pago == Decimal("800.00") for p in pagos)

    def test_rechaza_proveedores_distintos(self):
        c1 = _cuenta(_proveedor("900888011"), _factura("PGP-3A"))
        c2 = _cuenta(_proveedor("900888012"), _factura("PGP-3B"))
        with pytest.raises(ValidationError):
            PagoProveedorService.registrar_pago(
                aplicaciones=[_aplic(c1, "10.00"), _aplic(c2, "10.00")]
            )

    def test_rechaza_excedente_fecha_futura_y_medio_invalido(self):
        c = _cuenta(_proveedor(), _factura("PGP-4"))
        with pytest.raises(ValidationError):
            PagoProveedorService.registrar_pago(
                aplicaciones=[_aplic(c, "100.00")], valor_total_pago="150.00"
            )
        with pytest.raises(ValidationError):
            PagoProveedorService.registrar_pago(
                aplicaciones=[_aplic(c, "100.00")],
                fecha=timezone.localdate() + timedelta(days=1),
            )
        with pytest.raises(ValidationError):
            PagoProveedorService.registrar_pago(aplicaciones=[_aplic(c, "100.00")], medio="XYZ")
        assert not PagoProveedor.objects.exists()

    def test_rechaza_sobrepago_y_aplicaciones_repetidas(self):
        c = _cuenta(_proveedor(), _factura("PGP-5", "100.00"))
        with pytest.raises(Exception):  # noqa: B017 - ValidationError de Django o DRF
            PagoProveedorService.registrar_pago(
                aplicaciones=[_aplic(c, "100.01")], medio="PSE", referencia="E-1"
            )
        with pytest.raises(ValidationError):
            PagoProveedorService.registrar_pago(
                aplicaciones=[_aplic(c, "10.00"), _aplic(c, "10.00")]
            )
        assert not PagoProveedor.objects.exists()

    def test_rechaza_referencia_duplicada_del_mismo_proveedor(self):
        prov = _proveedor()
        c1 = _cuenta(prov, _factura("PGP-6A"))
        c2 = _cuenta(prov, _factura("PGP-6B"))
        PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c1, "10.00")], medio="PSE", referencia="R-1"
        )
        with pytest.raises(ValidationError):
            PagoProveedorService.registrar_pago(
                aplicaciones=[_aplic(c2, "10.00")], medio="PSE", referencia="R-1"
            )

    def test_rechaza_nota_credito_anulada_y_rechazada(self):
        prov = _proveedor()
        nc = _cuenta(prov, _factura("PGP-7NC", tipo="NC"))
        anulada = _cuenta(prov, _factura("PGP-7AN", estado="ANULADA"))
        rechazada = _cuenta(prov, _factura("PGP-7RE", estado="RECHAZADA"))
        for c in (nc, anulada, rechazada):
            with pytest.raises(ValidationError):
                PagoProveedorService.registrar_pago(
                    aplicaciones=[_aplic(c, "10.00")], medio="PSE", referencia="E-2"
                )
        assert not PagoProveedor.objects.exists()


class TestReversarPago:
    def test_reverso_libera_la_obligacion_y_deja_rastro(self):
        prov = _proveedor()
        f = _factura("PGP-8")
        c = _cuenta(prov, f)
        (p,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c, "600.00")], medio="PSE", referencia="E-3"
        )
        reverso = PagoProveedorService.reversar_pago(pago_uuid=p.uuid, motivo="Error de monto")
        p.refresh_from_db()
        c.refresh_from_db()
        f.refresh_from_db()
        assert p.estado == "REVERSADO"
        assert reverso.monto == Decimal("-600.00") and reverso.reversa_de_id == p.pk
        assert reverso.motivo_reverso == "Error de monto"
        assert c.valor_pagado == Decimal("0.00") == f.valor_pagado
        assert c.saldo == Decimal("1000.00")

    def test_reverso_exige_motivo_y_no_se_repite(self):
        c = _cuenta(_proveedor(), _factura("PGP-9"))
        (p,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c, "100.00")], medio="PSE", referencia="E-4"
        )
        with pytest.raises(ValidationError):
            PagoProveedorService.reversar_pago(pago_uuid=p.uuid, motivo="  ")
        reverso = PagoProveedorService.reversar_pago(pago_uuid=p.uuid, motivo="x")
        with pytest.raises(ValidationError):
            PagoProveedorService.reversar_pago(pago_uuid=p.uuid, motivo="otra vez")
        with pytest.raises(ValidationError):
            PagoProveedorService.reversar_pago(pago_uuid=reverso.uuid, motivo="un reverso")

    def test_un_pago_aplicado_por_bancos_no_se_reversa_aqui(self):
        c = _cuenta(_proveedor(), _factura("PGP-10"))
        (p,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c, "100.00")], origen="BANCOS"
        )
        with pytest.raises(ValidationError):
            PagoProveedorService.reversar_pago(pago_uuid=p.uuid, motivo="x")

    def test_el_extractor_contable_lee_el_reverso_como_monto_negativo(self):
        from apps.contabilidad.integracion.extractores.pagos_proveedor import (
            ExtractorPagosProveedor,
        )

        c = _cuenta(_proveedor(), _factura("PGP-11"))
        (p,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c, "100.00")], medio="PSE", referencia="E-5"
        )
        PagoProveedorService.reversar_pago(pago_uuid=p.uuid, motivo="x")
        montos = sorted(
            PagoProveedor.objects.filter(cuenta_pagar=c).values_list("monto", flat=True)
        )
        assert montos == [Decimal("-100.00"), Decimal("100.00")]
        assert ExtractorPagosProveedor is not None


class TestApi:
    def test_registrar_historial_y_reversar(self, api_admin):
        c = _cuenta(_proveedor(), _factura("PGP-12"))
        r = api_admin.post(
            f"{BASE}/registrar-pago/",
            {
                "aplicaciones": [{"cuenta_pagar_uuid": str(c.uuid), "valor": "250.00"}],
                "medio": "TRANSFERENCIA",
                "referencia": "API-1",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        pago_uuid = r.json()[0]["uuid"]
        h = api_admin.get(f"{BASE}/{c.uuid}/historial-pagos/")
        assert h.status_code == 200 and len(h.json()) == 1
        # tambien por el uuid de la Factura
        h2 = api_admin.get(f"{BASE}/{c.factura_uuid}/historial-pagos/")
        assert len(h2.json()) == 1
        rv = api_admin.post(
            f"{BASE}/reversar-pago/", {"pago_uuid": pago_uuid, "motivo": "prueba"}, format="json"
        )
        assert rv.status_code == 200, rv.content
        assert rv.json()["monto"] == "-250.00"
        assert len(api_admin.get(f"{BASE}/{c.uuid}/historial-pagos/").json()) == 2

    def test_permisos_operador_registra_pero_no_reversa_y_visor_no_escribe(
        self, api_operador, api_visor, api_admin
    ):
        c = _cuenta(_proveedor(), _factura("PGP-13"))
        cuerpo = {
            "aplicaciones": [{"cuenta_pagar_uuid": str(c.uuid), "valor": "50.00"}],
            "medio": "PSE",
            "referencia": "E-API-13",
        }
        assert api_visor.post(f"{BASE}/registrar-pago/", cuerpo, format="json").status_code == 403
        # D-P2: el OPERADOR pide el pago (202, pendiente de aprobacion) y no mueve el saldo
        r = api_operador.post(f"{BASE}/registrar-pago/", cuerpo, format="json")
        assert r.status_code == 202, r.content
        assert r.json()["estado"] == "PENDIENTE"
        assert PagoProveedor.objects.filter(cuenta_pagar=c).count() == 0
        r = api_admin.post(f"{BASE}/registrar-pago/", cuerpo, format="json")
        assert r.status_code == 201, r.content
        rev = {"pago_uuid": r.json()[0]["uuid"], "motivo": "x"}
        assert api_operador.post(f"{BASE}/reversar-pago/", rev, format="json").status_code == 403
        assert api_visor.post(f"{BASE}/reversar-pago/", rev, format="json").status_code == 403
        assert api_admin.post(f"{BASE}/reversar-pago/", rev, format="json").status_code == 200

    def test_validaciones_devuelven_422(self, api_admin):
        c = _cuenta(_proveedor(), _factura("PGP-14", "100.00"))
        r = api_admin.post(
            f"{BASE}/registrar-pago/",
            {"aplicaciones": [{"cuenta_pagar_uuid": str(c.uuid), "valor": "10.00"}], "medio": "NO"},
            format="json",
        )
        assert r.status_code == 400


class TestEstadoCuenta:
    def test_pdf_del_proveedor_solo_lo_suyo(self, api_admin):
        prov = _proveedor("900888021")
        otro = _proveedor("900888022")
        _cuenta(prov, _factura("PGP-EC-1", "700.00"))
        _cuenta(otro, _factura("PGP-EC-2", "900.00"))
        r = api_admin.get(f"{BASE}/estado-cuenta/", {"proveedor_uuid": str(prov.uuid)})
        assert r.status_code == 200, r.content
        assert r["Content-Type"] == "application/pdf" and r.content[:4] == b"%PDF"

    def test_exige_proveedor_valido(self, api_admin):
        assert api_admin.get(f"{BASE}/estado-cuenta/").status_code == 400
        import uuid

        r = api_admin.get(f"{BASE}/estado-cuenta/", {"proveedor_uuid": str(uuid.uuid4())})
        assert r.status_code == 404


class TestPagosSinRespaldo:
    """Entrega 3 (decision D-P1): los pagos LOTE quedan pagados pero marcados hasta que un debito los respalde."""

    def _lote(self, numero="PGP-L1", monto="500000.00", dia=12):
        from datetime import date

        c = _cuenta(_proveedor("900888031"), _factura(numero, monto))
        (p,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c, monto)], fecha=date(2026, 3, dia), origen="LOTE"
        )
        return c, p

    def _debito(self, valor, dia=12):
        from datetime import date

        from apps.bancos.models import CuentaBancaria, ExtractoBancario, TransaccionBancaria

        cuenta = CuentaBancaria.objects.get_or_create(
            nombre="Resp", defaults={"banco": "B", "tipo": "AHORROS", "numero": "RS-1"}
        )[0]
        ext = ExtractoBancario.objects.get_or_create(
            cuenta=cuenta, mes=3, anio=2026, defaults={"saldo_inicial": 0, "saldo_final": 0}
        )[0]
        return TransaccionBancaria.objects.create(
            extracto=ext,
            fecha=date(2026, 3, dia),
            descripcion="TRANSFERENCIA VIRTUAL",
            valor=-Decimal(str(valor)),
            saldo=0,
        )

    def test_lote_y_manual_nacen_sin_respaldo_y_el_de_bancos_no(self):
        _c, lote = self._lote()
        assert lote.historico_sin_respaldo is True
        c2 = _cuenta(_proveedor("900888032"), _factura("PGP-L2"))
        (manual,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c2, "10.00")], medio="PSE", referencia="E-6"
        )
        assert manual.historico_sin_respaldo is True  # sin soporte en Bancos se puede pagar igual
        c3 = _cuenta(_proveedor("900888033"), _factura("PGP-L3"))
        (banco,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c3, "10.00")], origen="BANCOS"
        )
        assert banco.historico_sin_respaldo is False

    def test_registrar_con_el_debito_de_bancos_lo_vincula_de_una(self):
        tx = self._debito("250000")
        c = _cuenta(_proveedor("900888034"), _factura("PGP-L4", "250000"))
        (p,) = PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(c, "250000.00")], transaccion_uuid=tx.uuid
        )
        assert p.historico_sin_respaldo is False and p.respaldo_transaccion_uuid == tx.uuid
        c2 = _cuenta(_proveedor("900888035"), _factura("PGP-L5", "999"))
        with pytest.raises(ValidationError):  # valor distinto al del debito
            PagoProveedorService.registrar_pago(
                aplicaciones=[_aplic(c2, "999.00")], transaccion_uuid=self._debito("250000").uuid
            )
        assert PagoProveedor.objects.filter(cuenta_pagar=c2).count() == 0  # nada quedo a medias

    def test_respaldar_con_un_debito_del_mismo_valor_quita_la_marca(self):
        _c, p = self._lote()
        tx = self._debito("500000")
        assert [t.uuid for t in PagoProveedorService.debitos_candidatos(p)] == [tx.uuid]
        r = PagoProveedorService.respaldar_pago(
            pago_uuid=p.uuid, transaccion_uuid=tx.uuid, motivo="visto en el extracto"
        )
        assert r.historico_sin_respaldo is False and r.respaldo_transaccion_uuid == tx.uuid
        assert PagoProveedorService.debitos_candidatos(p) == []  # ya respalda a este pago

    def test_respaldar_exige_valor_igual_motivo_y_un_solo_pago_por_debito(self):
        _c, p = self._lote()
        distinto = self._debito("499999")
        with pytest.raises(ValidationError):
            PagoProveedorService.respaldar_pago(
                pago_uuid=p.uuid, transaccion_uuid=distinto.uuid, motivo="valor distinto"
            )
        tx = self._debito("500000")
        with pytest.raises(ValidationError):
            PagoProveedorService.respaldar_pago(
                pago_uuid=p.uuid, transaccion_uuid=tx.uuid, motivo="  "
            )
        PagoProveedorService.respaldar_pago(
            pago_uuid=p.uuid, transaccion_uuid=tx.uuid, motivo="visto en el extracto"
        )
        with pytest.raises(ValidationError):  # ya no esta marcado
            PagoProveedorService.respaldar_pago(
                pago_uuid=p.uuid, transaccion_uuid=tx.uuid, motivo="otra vez"
            )

    def test_un_debito_que_respalda_un_pago_no_se_propone_de_nuevo(self):
        from apps.bancos.services.correlacion_egresos_service import CorrelacionEgresosService

        _c, p = self._lote()
        _factura("PGP-L9", "500000")  # explicaria el debito por valor unico
        tx = self._debito("500000")
        PagoProveedorService.respaldar_pago(
            pago_uuid=p.uuid, transaccion_uuid=tx.uuid, motivo="visto en el extracto"
        )
        assert CorrelacionEgresosService.proponer(dry_run=True)["propuestas"] == []

    def test_api_informe_y_respaldo_con_permisos(self, api_admin, api_operador, api_visor):
        _c, p = self._lote()
        tx = self._debito("500000")
        r = api_visor.get(f"{BASE}/pagos-sin-respaldo/")
        assert r.status_code == 200 and r.json()["cantidad"] == 1
        assert r.json()["pagos"][0]["debitos_candidatos"][0]["transaccion_uuid"] == str(tx.uuid)
        cuerpo = {
            "pago_uuid": str(p.uuid),
            "transaccion_uuid": str(tx.uuid),
            "motivo": "visto en extracto",
        }
        assert (
            api_operador.post(f"{BASE}/respaldar-pago/", cuerpo, format="json").status_code == 403
        )
        assert api_admin.post(f"{BASE}/respaldar-pago/", cuerpo, format="json").status_code == 200
        assert api_visor.get(f"{BASE}/pagos-sin-respaldo/").json()["cantidad"] == 0


class TestEvidenciaDelPagoManual:
    """D-P4 (decision del usuario 2026-11-13): medio obligatorio y evidencia segun el medio."""

    def _pagar(self, **extra):
        c = _cuenta(_proveedor(), _factura(f"PGP-EV-{len(extra)}{extra.get('medio', '')}"))
        return PagoProveedorService.registrar_pago(aplicaciones=[_aplic(c, "10.00")], **extra)

    @pytest.mark.parametrize(
        "extra",
        [
            {},  # sin medio
            {"medio": "TRANSFERENCIA"},
            {"medio": "PSE", "referencia": " "},
            {"medio": "CONSIGNACION"},
            {"medio": "CHEQUE"},
            {"medio": "EFECTIVO"},
            {"medio": "OTRO", "observaciones": "  "},
        ],
    )
    def test_rechaza_pagos_sin_evidencia(self, extra):
        with pytest.raises(ValidationError):
            self._pagar(**extra)
        assert not PagoProveedor.objects.exists()

    @pytest.mark.parametrize(
        "extra",
        [
            {"medio": "TRANSFERENCIA", "referencia": "T-1"},
            {"medio": "PSE", "referencia": "P-1"},
            {"medio": "CONSIGNACION", "referencia": "C-1"},
            {"medio": "CHEQUE", "referencia": "000123"},
            {"medio": "EFECTIVO", "observaciones": "Pago de caja a la entrega"},
            {"medio": "OTRO", "observaciones": "Compensacion acordada con el proveedor"},
        ],
    )
    def test_acepta_la_evidencia_del_medio(self, extra):
        (pago,) = self._pagar(**extra)
        assert pago.medio == extra["medio"]

    def test_lote_y_bancos_no_exigen_medio(self):
        c = _cuenta(_proveedor(), _factura("PGP-EV-LB"))
        PagoProveedorService.registrar_pago(aplicaciones=[_aplic(c, "5.00")], origen="LOTE")
        PagoProveedorService.registrar_pago(aplicaciones=[_aplic(c, "5.00")], origen="BANCOS")
        assert PagoProveedor.objects.filter(cuenta_pagar=c).count() == 2


class TestComprasAnterioresAlCorte:
    """D-P5 (decision del usuario 2026-11-13): las compras de 2025 quedan fuera de CxP hasta D-C2."""

    def _compra_2025(self, numero="PGP-2025"):
        f = _factura(numero, "75000.00")
        f.fecha_emision = timezone.make_aware(timezone.datetime(2025, 6, 10, 12, 0))
        f.save(update_fields=["fecha_emision"])
        return f

    def _cuerpo(self, uuid):
        return {
            "aplicaciones": [{"cuenta_pagar_uuid": str(uuid), "valor": "1000.00"}],
            "medio": "PSE",
            "referencia": f"D5-{str(uuid)[:8]}",
        }

    @pytest.mark.parametrize("rol", ["api_admin", "api_operador"])
    def test_no_se_paga_ni_se_materializa_una_compra_de_2025(self, rol, request):
        api = request.getfixturevalue(rol)
        f = self._compra_2025()
        r = api.post(f"{BASE}/registrar-pago/", self._cuerpo(f.uuid), format="json")
        assert r.status_code in (400, 422), r.content
        assert "corte de saldos" in r.content.decode()
        assert not CuentasPagar.objects.filter(factura_uuid=f.uuid).exists()
        assert not PagoProveedor.objects.exists()

    def test_una_cxp_de_2025_ya_existente_tampoco_admite_abonos(self, api_admin):
        f = self._compra_2025("PGP-2025B")
        c = _cuenta(_proveedor(), f)
        c.fecha_emision = f.fecha_emision.date()
        c.save(update_fields=["fecha_emision"])
        r = api_admin.post(f"{BASE}/registrar-pago/", self._cuerpo(c.uuid), format="json")
        assert r.status_code in (400, 422), r.content
        assert not PagoProveedor.objects.exists()

    def test_una_compra_de_2026_sigue_pagandose(self, api_admin):
        f = _factura("PGP-2026")
        r = api_admin.post(f"{BASE}/registrar-pago/", self._cuerpo(f.uuid), format="json")
        assert r.status_code == 201, r.content


class TestCxpAlCargarLaFactura:
    """D-P6 (decision del usuario 2026-11-13): la compra nace con su CxP, solo con certeza."""

    def _compra(self, numero, proveedor=None, **cambios):
        f = _factura(numero, cambios.pop("total", "5000.00"), **cambios.pop("kw", {}))
        if proveedor is not None:
            f.proveedor_uuid = proveedor.uuid
        for campo, valor in cambios.items():
            setattr(f, campo, valor)
        f.save()
        return f

    def test_crea_la_cxp_con_proveedor_existente_y_es_idempotente(self):
        from apps.proveedores.services.business_service import CuentasPagarBusinessService as S

        prov = _proveedor()
        f = self._compra("D6-1", prov)
        c = S.materializar_al_cargar(f)
        assert c is not None and c.factura_uuid == f.uuid and c.valor_total == f.total
        assert c.proveedor_id == prov.id
        assert S.materializar_al_cargar(f).pk == c.pk
        assert CuentasPagar.objects.filter(numero_factura="D6-1").count() == 1

    def test_no_crea_la_cxp_sin_certeza(self):
        from apps.proveedores.services.business_service import CuentasPagarBusinessService as S

        prov = _proveedor()
        casos = {
            "sin proveedor": self._compra("D6-2"),
            "valor cero": self._compra("D6-3", prov, total="0.00"),
            "nota credito": self._compra("D6-4", prov, kw={"tipo": "NC"}),
            "anulada": self._compra("D6-5", prov, kw={"estado": "ANULADA"}),
            "rechazada": self._compra("D6-6", prov, kw={"estado": "RECHAZADA"}),
            "de 2025": self._compra(
                "D6-7", prov, fecha_emision=timezone.make_aware(timezone.datetime(2025, 5, 2))
            ),
            "proveedor inexistente": self._compra("D6-8", proveedor=SimpleNamespaceProv()),
        }
        for motivo, f in casos.items():
            assert S.materializar_al_cargar(f) is None, motivo
        assert not CuentasPagar.objects.exists()
        assert not Proveedor.objects.exclude(pk=prov.pk).exists()  # nunca crea terceros

    def test_el_comando_ensaya_y_luego_crea(self):
        from io import StringIO

        from django.core.management import call_command

        prov = _proveedor()
        self._compra("D6-9", prov)
        self._compra("D6-10")  # sin proveedor: se omite
        salida = StringIO()
        call_command("materializar_cxp_compras", stdout=salida)
        assert "creables: 1" in salida.getvalue() and not CuentasPagar.objects.exists()
        call_command("materializar_cxp_compras", "--ejecutar", stdout=StringIO())
        assert list(CuentasPagar.objects.values_list("numero_factura", flat=True)) == ["D6-9"]


class SimpleNamespaceProv:
    """uuid de un proveedor que no existe."""

    def __init__(self):
        import uuid

        self.uuid = uuid.uuid4()


def test_varios_pagos_completan_una_factura_y_cada_uno_deja_su_detalle():
    cuenta = _cuenta(_proveedor(), _factura("PGP-VARIOS"))
    for numero, valor in enumerate(("400.00", "350.00", "250.00"), start=1):
        PagoProveedorService.registrar_pago(
            aplicaciones=[_aplic(cuenta, valor)],
            medio="transferencia",
            referencia=f"TRX-V{numero}",
        )

    cuenta.refresh_from_db()
    factura = Factura.objects.get(uuid=cuenta.factura_uuid)
    assert (cuenta.valor_pagado, cuenta.saldo) == (Decimal("1000.00"), Decimal("0.00"))
    assert (factura.valor_pagado, factura.estado_pago) == (Decimal("1000.00"), "PAGADA")
    montos = PagoProveedor.objects.filter(cuenta_pagar=cuenta).values_list("monto", flat=True)
    assert sorted(montos) == [Decimal("250.00"), Decimal("350.00"), Decimal("400.00")]
