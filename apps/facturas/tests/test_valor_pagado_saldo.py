"""PLAN_SSOT_PAGOS_FACTURACION.md, Fase 1: Factura.valor_pagado/saldo, el comando de
verificacion del backfill y la correccion real (migracion 0016) contra CuentasPagar/Cartera --
la 0015 confiaba en Factura.estado_pago como filtro, pero ese campo nunca se sincronizaba (no
hay ningun escritor real) y en el Docker dejaba 205/222 facturas con el estado equivocado."""

from decimal import Decimal
from importlib import import_module
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.clientes.models import Cartera, Cliente
from apps.facturas.models import Factura
from apps.proveedores.models import CuentasPagar, Proveedor

_migracion_0016 = import_module("apps.facturas.migrations.0016_corregir_backfill_valor_pagado")

pytestmark = pytest.mark.django_db


def _factura(naturaleza, estado_pago, total, valor_pagado="0.00", numero="SEP-VP"):
    return Factura.objects.create(
        numero=numero,
        prefijo="SEP",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        estado_pago=estado_pago,
        naturaleza=naturaleza,
        fecha_emision=timezone.now(),
        emisor_nit="900777003",
        emisor_razon_social="Emisor",
        receptor_nit="800777003",
        receptor_razon_social="Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
        valor_pagado=Decimal(valor_pagado),
    )


class TestSaldo:
    def test_saldo_es_total_menos_valor_pagado(self):
        f = _factura("VENTA", "PAGO_PARCIAL", "1000.00", "400.00")
        assert f.saldo == Decimal("600.00")

    def test_saldo_nunca_negativo(self):
        f = _factura("VENTA", "PAGADA", "1000.00", "1000.00")
        f.valor_pagado = Decimal("1200.00")  # no deberia pasar, pero saldo no debe quedar negativo
        assert f.saldo == Decimal("0.00")

    def test_saldo_sin_pago_es_el_total(self):
        f = _factura("COMPRA", "NO_PAGADA", "500.00")
        assert f.saldo == Decimal("500.00")


class TestComandoVerificacion:
    """Mismo matching que la migracion 0015 (factura_uuid -> valor_pagado de CxP/Cartera),
    ejecutado despues de crear los datos (no via el framework de pruebas de migraciones) --
    prueba la misma logica de emparejamiento sin acoplarse al mecanismo de `migrate`."""

    def _correr(self):
        salida = StringIO()
        call_command("verificar_backfill_valor_pagado", stdout=salida)
        return salida.getvalue()

    def test_sin_facturas_pagadas_no_reporta_nada(self):
        salida = self._correr()
        assert "Sin facturas PAGO_PARCIAL huerfanas." in salida
        assert "Sin desincronizaciones" in salida

    def test_detecta_huerfana_sin_cxp_ni_cartera(self):
        f = _factura("COMPRA", "PAGO_PARCIAL", "1000.00", "0.00", numero="HUERF-1")
        salida = self._correr()
        assert "1 factura(s) PAGO_PARCIAL sin fuente" in salida
        assert str(f.uuid) in salida

    def test_detecta_desincronizacion_contra_cuentas_pagar(self):
        proveedor = Proveedor.objects.create(
            razon_social="Proveedor Backfill", numero_documento="900777004", tipo_documento="NIT"
        )
        f = _factura("COMPRA", "PAGO_PARCIAL", "1000.00", "300.00", numero="DESYNC-1")
        hoy = timezone.now().date()
        CuentasPagar.objects.create(
            proveedor=proveedor,
            numero_factura=f.numero,
            factura_uuid=f.uuid,
            valor_total=f.total,
            valor_pagado=Decimal("700.00"),  # distinto del 300.00 que quedo en la Factura
            fecha_emision=hoy,
            fecha_vencimiento=hoy,
        )
        salida = self._correr()
        assert "1 factura(s) con valor_pagado desincronizado" in salida
        assert str(f.uuid) in salida

    def test_sin_desincronizacion_cuando_cartera_coincide(self):
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900777005",
            razon_social="Cliente Backfill",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        f = _factura("VENTA", "PAGO_PARCIAL", "1000.00", "400.00", numero="SYNC-1")
        hoy = timezone.now().date()
        Cartera.objects.create(
            cliente=cliente,
            numero_factura=f.numero,
            factura_uuid=f.uuid,
            valor_total=f.total,
            valor_pagado=Decimal("400.00"),
            fecha_emision=hoy,
            fecha_vencimiento=hoy,
        )
        salida = self._correr()
        assert "Sin desincronizaciones" in salida
        assert "Sin facturas PAGO_PARCIAL huerfanas." in salida


class TestBackfillDesdeFuenteReal:
    """Migracion 0016: ignora Factura.estado_pago (no es confiable, ver docstring del
    modulo) y corrige valor_pagado + estado_pago desde CuentasPagar/Cartera directo."""

    @staticmethod
    def _correr():
        from django.apps import apps as django_apps

        _migracion_0016.backfill_desde_fuente_real(django_apps, None)

    def test_corrige_una_compra_pagada_que_quedo_no_pagada(self):
        proveedor = Proveedor.objects.create(
            razon_social="Proveedor 0016", numero_documento="900777006", tipo_documento="NIT"
        )
        f = _factura("COMPRA", "NO_PAGADA", "1000.00", numero="CORR-COMPRA-1")
        hoy = timezone.now().date()
        CuentasPagar.objects.create(
            proveedor=proveedor,
            numero_factura=f.numero,
            factura_uuid=f.uuid,
            valor_total=f.total,
            valor_pagado=Decimal("1000.00"),
            fecha_emision=hoy,
            fecha_vencimiento=hoy,
        )
        self._correr()
        f.refresh_from_db()
        assert f.valor_pagado == Decimal("1000.00")
        assert f.estado_pago == "PAGADA"
        assert f.saldo == Decimal("0.00")

    def test_corrige_una_venta_con_pago_parcial_que_quedo_no_pagada(self):
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="900777007",
            razon_social="Cliente 0016",
            regimen_tributario="ORDINARIO",
            activo=True,
        )
        f = _factura("VENTA", "NO_PAGADA", "1000.00", numero="CORR-VENTA-1")
        hoy = timezone.now().date()
        Cartera.objects.create(
            cliente=cliente,
            numero_factura=f.numero,
            factura_uuid=f.uuid,
            valor_total=f.total,
            valor_pagado=Decimal("400.00"),
            fecha_emision=hoy,
            fecha_vencimiento=hoy,
        )
        self._correr()
        f.refresh_from_db()
        assert f.valor_pagado == Decimal("400.00")
        assert f.estado_pago == "PAGO_PARCIAL"
        assert f.saldo == Decimal("600.00")

    def test_no_toca_facturas_sin_cxp_ni_cartera(self):
        f = _factura("COMPRA", "NO_PAGADA", "1000.00", numero="CORR-SINFUENTE")
        self._correr()
        f.refresh_from_db()
        assert f.valor_pagado == Decimal("0.00")
        assert f.estado_pago == "NO_PAGADA"
