"""Corte de saldos iniciales: el Pull no contabiliza (ni lista) lo emitido hasta el corte."""

from datetime import UTC, datetime
from decimal import Decimal

from django.test import override_settings

from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.services.selectors import qs_facturas_pendientes
from apps.facturas.models import Factura
from tests.base import SintelTestCase

D = Decimal


@override_settings(CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES="2025-12-31")
class CorteSaldosInicialesTests(SintelTestCase):
    def _factura(self, n, fecha, **extra):
        datos = dict(
            numero=f"CRT{n}", prefijo="CRT", consecutivo=n, tipo="FE", estado="ACEPTADA",
            naturaleza="VENTA", fecha_emision=fecha, emisor_nit="900555001",
            emisor_razon_social="Emisor", receptor_nit="800555001", receptor_razon_social="Receptor",
            subtotal=D("100000"), impuestos=D("19000"), total=D("119000"),
        )  # fmt: skip
        datos.update(extra)
        return Factura.objects.create(**datos)

    def test_extractor_y_lista_excluyen_lo_anterior_al_corte(self):
        antes = self._factura(1, datetime(2025, 12, 31, 20, 0, tzinfo=UTC))
        despues = self._factura(2, datetime(2026, 1, 2, 15, 0, tzinfo=UTC))
        ids_extractor = {d.documento_origen.id for d in ExtractorFacturas().extraer_pendientes()}
        ids_lista = {f.id for f in qs_facturas_pendientes()}
        assert despues.id in ids_extractor
        assert antes.id not in ids_extractor
        assert ids_lista == {despues.id}

    def test_la_lista_no_muestra_borradores_ni_anuladas_ni_ceros(self):
        fecha = datetime(2026, 3, 1, 15, 0, tzinfo=UTC)
        ok = self._factura(3, fecha)
        self._factura(4, fecha, estado="BORRADOR")
        self._factura(5, fecha, estado="ANULADA")
        self._factura(6, fecha, subtotal=D("0"), impuestos=D("0"), total=D("0"))
        self._factura(7, fecha, tipo="NC")
        assert {f.id for f in qs_facturas_pendientes()} == {ok.id}


@override_settings(CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES="2025-12-31")
class CorteFase0Tests(SintelTestCase):
    """Fase 0 de ejercicios anuales: el corte se aplica en todas las vias."""

    def _venta(self, n, fecha):
        return Factura.objects.create(
            numero=f"F0{n}", prefijo="F0", consecutivo=n, tipo="FE", estado="ACEPTADA",
            naturaleza="VENTA", fecha_emision=fecha, emisor_nit="900555001",
            emisor_razon_social="Emisor", receptor_nit="800555001", receptor_razon_social="Receptor",
            subtotal=D("100000"), impuestos=D("19000"), total=D("119000"),
        )  # fmt: skip

    def test_fecha_del_asiento_es_la_local_no_la_utc(self):
        # 2026-01-01 02:00 UTC = 2025-12-31 21:00 en Bogota: pertenece a 2025 (antes del corte).
        from apps.contabilidad.integracion.extractores.facturas import fecha_local

        assert fecha_local(datetime(2026, 1, 1, 2, 0, tzinfo=UTC)).isoformat() == "2025-12-31"

    def test_contabilizar_pendientes_omite_dtos_anteriores_al_corte(self):
        from datetime import date
        from unittest import mock

        from apps.contabilidad.integracion.extractores.gastos import ExtractorGastos

        class _Dto:
            def __init__(self, fecha):
                self.fecha = fecha

        ext = ExtractorGastos()
        with mock.patch.object(
            ExtractorGastos,
            "extraer_pendientes",
            return_value=[_Dto(date(2025, 12, 31)), _Dto(date(2026, 1, 1))],
        ):
            fechas = [d.fecha for d in ext.extraer_pendientes_contabilizables()]
        assert fechas == [date(2026, 1, 1)]

    def test_es_anterior_o_igual_al_corte(self):
        from datetime import date

        from apps.core.corte_saldos import es_anterior_o_igual_al_corte

        assert es_anterior_o_igual_al_corte(date(2025, 12, 31))
        assert not es_anterior_o_igual_al_corte(date(2026, 1, 1))

    def test_cartera_automatica_ignora_ventas_del_ejercicio_anterior(self):
        from apps.clientes.services.business_service import CarteraBusinessService

        vieja = self._venta(1, datetime(2025, 3, 1, 15, 0, tzinfo=UTC))
        assert CarteraBusinessService.registrar_factura_vencida(vieja) is None
        res = CarteraBusinessService.sincronizar_facturas_vencidas()
        assert res["registradas"] == 0
