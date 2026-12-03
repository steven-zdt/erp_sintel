"""Ciclo comercial: una factura de venta se asocia por valor a su cotizacion y esta pasa a APROBADA."""

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from apps.clientes.models import Cliente
from apps.cotizaciones.models import Cotizacion
from apps.facturas.models import Factura
from tests.base import APITestCase

D = Decimal
URL = "/api/v1/cotizaciones/"


class VincularFacturasTests(APITestCase):
    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="890312749",
            razon_social="SEGURIDAD ATLAS LTDA",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        self.n = 0

    def _cot(self, total, cliente="x", estado="BORRADOR", dias_antes=10):
        self.n += 1
        return Cotizacion.objects.create(
            numero_cotizacion=f"COT-V{self.n}",
            cliente=self.cliente if cliente == "x" else cliente,
            fecha_emision=date.today() - timedelta(days=dias_antes),
            fecha_vencimiento=date.today() + timedelta(days=20),
            estado=estado,
            total_con_impuestos=D(total),
        )

    def _fac(self, total, nit="890312749-1", numero=None):
        self.n += 1
        return Factura.objects.create(
            numero=numero or f"FV{self.n}",
            consecutivo=self.n,
            fecha_emision=timezone.now(),
            emisor_nit="900000000",
            emisor_razon_social="SINTEL",
            receptor_nit=nit,
            receptor_razon_social="SEGURIDAD ATLAS LTDA",
            naturaleza="VENTA",
            total=D(total),
        )

    def test_simular_no_escribe_y_aplicar_vincula_y_aprueba(self):
        cot = self._cot("1500000.00")
        fac = self._fac("1500000.00")
        r = self.tpost(URL + "vincular-facturas/", {"modo": "simular"})
        assert r.status_code == 200, r.content
        assert r.json()["por_nivel"] == {"EXACTA": 1} and r.json()["vinculadas"] == 0
        fac.refresh_from_db()
        assert fac.cotizacion_uuid is None
        r = self.tpost(URL + "vincular-facturas/", {"modo": "aplicar"})
        assert r.json()["vinculadas"] == 1, r.content
        fac.refresh_from_db()
        cot.refresh_from_db()
        assert fac.cotizacion_uuid == cot.uuid and fac.cotizacion_numero == cot.numero_cotizacion
        assert cot.estado == "APROBADA"
        assert [h.estado_nuevo for h in cot.historial_estados.order_by("id")] == [
            "ENVIADA",
            "APROBADA",
        ]
        # se borra aunque este facturada: la factura se conserva sin el vinculo
        assert self.client.delete(f"{URL}{cot.uuid}/").status_code == 200
        fac.refresh_from_db()
        assert fac.cotizacion_uuid is None

    def test_otro_cliente_no_se_asocia_aunque_el_valor_coincida(self):
        self._cot("800000.00")
        self._fac("800000.00", nit="123456789")
        r = self.tpost(URL + "vincular-facturas/", {"modo": "aplicar"})
        assert r.json()["vinculadas"] == 0 and r.json()["por_nivel"] == {"SIN_COTIZACION": 1}

    def test_cada_cotizacion_se_usa_una_sola_vez(self):
        self._cot("500000.00")
        f1 = self._fac("500000.00")
        f2 = self._fac("500000.00")
        r = self.tpost(URL + "vincular-facturas/", {"modo": "aplicar"})
        assert r.json()["vinculadas"] == 1
        assert Factura.objects.exclude(cotizacion_uuid=None).count() == 1
        assert {f1.pk, f2.pk} >= set(
            Factura.objects.exclude(cotizacion_uuid=None).values_list("pk", flat=True)
        )

    def test_rechazada_o_diferencia_grande_no_se_asocia(self):
        self._cot("900000.00", estado="RECHAZADA")
        self._cot("100000.00")
        self._fac("900000.00")
        r = self.tpost(
            URL + "vincular-facturas/", {"modo": "aplicar", "confianza_minima": "PROBABLE"}
        )
        assert r.json()["vinculadas"] == 0

    def test_manual_exige_cotizacion_aprobada_y_desvincular(self):
        cot = self._cot("700000.00")
        fac = self._fac("700000.00")
        r = self.tpost(f"{URL}{cot.uuid}/vincular-factura/", {"factura_uuid": str(fac.uuid)})
        assert r.status_code in (400, 422) and "aprobada" in str(r.json()).lower()
        cot.estado = "APROBADA"
        cot.save(update_fields=["estado"])
        r = self.tpost(f"{URL}{cot.uuid}/vincular-factura/", {"factura_uuid": str(fac.uuid)})
        assert r.status_code == 200, r.content
        fac.refresh_from_db()
        assert fac.cotizacion_numero == cot.numero_cotizacion
        assert self.tpost(f"{URL}{cot.uuid}/desvincular-factura/", {}).status_code == 200
        fac.refresh_from_db()
        assert fac.cotizacion_uuid is None

    def test_facturas_candidatas_de_una_cotizacion(self):
        cot = self._cot("650000.00")
        self._fac("650000.00", numero="FCAND")
        self._fac("111.00")
        r = self.client.get(f"{URL}{cot.uuid}/facturas-candidatas/")
        assert [c["numero"] for c in r.json()["candidatas"]] == ["FCAND"]

    def test_la_factura_vinculada_a_una_venta_hereda_la_cotizacion(self):
        from apps.ventas.models import Venta
        from apps.ventas.services.crud_service import VentaCRUDService

        cot = self._cot("300000.00", estado="APROBADA")
        fac = self._fac("300000.00")
        venta = Venta.objects.create(
            cliente=self.cliente, cotizacion_uuid=cot.uuid, fecha_emision=date.today()
        )
        VentaCRUDService.vincular_factura(venta, fac)
        fac.refresh_from_db()
        assert fac.cotizacion_uuid == cot.uuid

    def test_precio_primero_corrige_el_cliente_y_ignora_la_fecha(self):
        otro = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="111222333",
            razon_social="OTRO CLIENTE SAS",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        cot_otro = self._cot("2000000.00", cliente=otro)  # mismo valor pero cliente distinto
        cot_sin = self._cot(
            "1000000.00", cliente=None, dias_antes=-30
        )  # fecha posterior, 1 % menos
        f1 = self._fac("2000000.00")
        f2 = self._fac("1010000.00")
        r = self.tpost(
            URL + "vincular-facturas/", {"modo": "aplicar", "confianza_minima": "PROBABLE"}
        )
        assert r.json()["vinculadas"] == 0  # modo normal: no se asocia
        r = self.tpost(
            URL + "vincular-facturas/",
            {"modo": "aplicar", "confianza_minima": "PROBABLE", "precio_primero": True},
        )
        assert r.json()["vinculadas"] == 2, r.content
        assert len(r.json()["clientes_completados"]) == 2
        cot_otro.refresh_from_db()
        cot_sin.refresh_from_db()
        f1.refresh_from_db()
        assert f1.cotizacion_uuid == cot_otro.uuid and cot_otro.cliente == self.cliente
        assert cot_sin.cliente == self.cliente and cot_sin.estado == "APROBADA"
        assert Factura.objects.get(pk=f2.pk).cotizacion_uuid == cot_sin.uuid

    def test_una_nota_credito_cargada_como_factura_no_se_asocia(self):
        from apps.facturas.models import NotaCredito

        self._cot("400000.00")
        fac = self._fac("400000.00", numero="NC900")
        base = self._fac("999.00", numero="FBASE")
        NotaCredito.objects.create(
            factura=base,
            numero="NC900",
            fecha_emision=timezone.now(),
            subtotal=D("400000.00"),
            impuestos=D("0"),
            total=D("400000.00"),
        )
        r = self.tpost(URL + "vincular-facturas/", {"modo": "simular"})
        numeros = [p["factura"]["numero"] for p in r.json()["propuestas"]]
        assert fac.numero not in numeros

    def test_crear_cotizacion_desde_una_factura_sin_ninguna(self):
        from apps.facturas.models import ItemFactura

        fac = self._fac("1190000.00", numero="FSIN1")
        fac.subtotal = D("1000000.00")
        fac.impuestos = D("190000.00")
        fac.save(update_fields=["subtotal", "impuestos"])
        ItemFactura.objects.create(
            factura=fac,
            descripcion="Instalacion de camaras",
            cantidad=D("2"),
            valor_unitario=D("500000.00"),
        )
        r = self.tpost(URL + "crear-desde-facturas/", {"modo": "simular"})
        assert [f["numero"] for f in r.json()["facturas"]] == ["FSIN1"]
        assert Cotizacion.objects.count() == 0
        r = self.tpost(URL + "crear-desde-facturas/", {"modo": "aplicar"})
        assert r.status_code == 200 and not r.json()["errores"], r.content
        cot = Cotizacion.objects.get()
        fac.refresh_from_db()
        assert cot.estado == "APROBADA" and cot.cliente == self.cliente
        assert cot.total_con_impuestos == D("1190000.00")
        assert fac.cotizacion_uuid == cot.uuid
        assert cot.items.get().descripcion == "Instalacion de camaras"
        # idempotente: ya no hay facturas sin cotizacion
        assert (
            self.tpost(URL + "crear-desde-facturas/", {"modo": "aplicar"}).json()["creadas"] == []
        )
