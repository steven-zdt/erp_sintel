"""PLAN_SSOT_PAGOS_FACTURACION.md, Fase 2: registrar_abono()/revertir_abono_desde_conciliacion_
bancaria() de Cartera (ventas) escriben la Factura de verdad (PagoFacturaService) y dejan
Cartera como espejo. Simetrico a test_cuentas_pagar_abono_sincroniza_factura.py (compras)."""

from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.clientes.models import Cartera, Cliente
from apps.clientes.services.business_service import CarteraBusinessService
from apps.facturas.models import Factura

pytestmark = pytest.mark.django_db


def _cliente():
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900777011",
        razon_social="Cliente Fase2",
        regimen_tributario="ORDINARIO",
        activo=True,
    )


def _factura_venta(total="1000.00", numero="FASE2-VENTA-1"):
    return Factura.objects.create(
        numero=numero,
        prefijo="FASE2",
        consecutivo=1,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision=timezone.now(),
        emisor_nit="900777012",
        emisor_razon_social="Empresa Emisora",
        receptor_nit="800777012",
        receptor_razon_social="Cliente Receptor",
        subtotal=Decimal(total),
        impuestos=Decimal("0.00"),
        total=Decimal(total),
    )


def _cartera_vinculada(cliente, factura):
    hoy = timezone.now().date()
    return Cartera.objects.create(
        cliente=cliente,
        numero_factura=factura.numero,
        factura_uuid=factura.uuid,
        valor_total=factura.total,
        fecha_emision=hoy,
        fecha_vencimiento=hoy,
    )


class TestRegistrarAbonoSincronizaFactura:
    def test_abono_parcial_se_refleja_en_la_factura(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)

        cartera_actualizada, monto = CarteraBusinessService.registrar_abono(
            cartera_uuid=cartera.uuid, monto="400.00"
        )
        assert cartera_actualizada.valor_pagado == Decimal("400.00")
        assert monto == Decimal("400.00")

        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("400.00")
        assert factura.saldo == Decimal("600.00")
        assert factura.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_abono_completo_marca_ambas_pagadas(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)

        CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto="1000.00")
        cartera.refresh_from_db()
        factura.refresh_from_db()
        assert cartera.estado_pago == "PAGADA"
        assert factura.estado_pago == Factura.EstadoPago.PAGADA
        assert factura.valor_pagado == Decimal("1000.00")

    def test_el_abono_manual_mayor_al_saldo_abona_el_saldo(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)

        _, monto = CarteraBusinessService.registrar_abono(
            cartera_uuid=cartera.uuid, monto="1000.51"
        )
        factura.refresh_from_db()
        assert monto == factura.valor_pagado == Decimal("1000.00")
        assert cartera.cobros.get().valor_recibido == Decimal("1000.51")

    def test_otro_origen_sigue_rechazando_el_sobrepago(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)

        with pytest.raises(ValidationError):
            CarteraBusinessService.registrar_abono(
                cartera_uuid=cartera.uuid, monto="1000.01", origen="BANCOS"
            )
        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("0.00")

    def test_cartera_sin_factura_uuid_no_toca_ninguna_factura(self):
        cliente = _cliente()
        hoy = timezone.now().date()
        cartera = Cartera.objects.create(
            cliente=cliente,
            numero_factura="MANUAL-VENTA-1",
            valor_total=Decimal("500.00"),
            fecha_emision=hoy,
            fecha_vencimiento=hoy,
        )
        cartera_actualizada, _ = CarteraBusinessService.registrar_abono(
            cartera_uuid=cartera.uuid, monto="200.00"
        )
        assert cartera_actualizada.valor_pagado == Decimal("200.00")


class TestRevertirAbonoDesdeConciliacionSincronizaFactura:
    def test_revertir_resta_de_ambas(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)
        CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto="700.00")

        resultado = CarteraBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="300.00", motivo="desconciliado"
        )
        assert resultado.valor_pagado == Decimal("400.00")

        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("400.00")
        assert factura.estado_pago == Factura.EstadoPago.PAGO_PARCIAL

    def test_revertir_nunca_pasa_de_cero(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        cartera = _cartera_vinculada(cliente, factura)
        CarteraBusinessService.registrar_abono(cartera_uuid=cartera.uuid, monto="200.00")

        CarteraBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="500.00", motivo="reverso grande"
        )
        factura.refresh_from_db()
        cartera.refresh_from_db()
        assert factura.valor_pagado == Decimal("0.00")
        assert factura.estado_pago == Factura.EstadoPago.NO_PAGADA
        assert cartera.valor_pagado == Decimal("0.00")

    def test_sin_abonos_no_hace_nada(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00")
        _cartera_vinculada(cliente, factura)
        resultado = CarteraBusinessService.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura.uuid, monto="100.00"
        )
        assert resultado is None


class TestMaterializarDesdeFactura:
    """PLAN_SSOT_PAGOS_FACTURACION.md, Fase 4: sin `cliente_uuid`, resuelve o crea el Cliente
    desde receptor_nit/receptor_razon_social -- simetrico a CuentasPagarBusinessService.
    _materializar_desde_factura() (compras), que ya resolvia/creaba el Proveedor desde antes de
    esta sesion. Sin esto, un abono sobre una factura de venta sin cliente vinculado no dejaba
    ningun rastro que Contabilidad pudiera leer."""

    def test_sin_cliente_uuid_pero_con_receptor_crea_el_cliente_y_la_cartera(self):
        factura = _factura_venta("1000.00", numero="FASE4-VENTA-1")
        assert not Cliente.objects.filter(numero_documento="800777012").exists()

        cartera = CarteraBusinessService.resolver_cartera(str(factura.uuid))

        assert cartera is not None
        assert cartera.cliente.numero_documento == "800777012"
        assert cartera.cliente.razon_social == "Cliente Receptor"
        assert cartera.factura_uuid == factura.uuid

    def test_sin_cliente_uuid_reutiliza_el_cliente_ya_existente_por_nit(self):
        cliente = _cliente()
        factura = _factura_venta("1000.00", numero="FASE4-VENTA-2")
        factura.receptor_nit = cliente.numero_documento
        factura.receptor_razon_social = cliente.razon_social
        factura.save(update_fields=["receptor_nit", "receptor_razon_social"])

        cartera = CarteraBusinessService.resolver_cartera(str(factura.uuid))

        assert cartera.cliente_id == cliente.id
        assert Cliente.objects.filter(numero_documento=cliente.numero_documento).count() == 1

    def test_sin_ningun_dato_de_receptor_no_materializa_nada(self):
        factura = _factura_venta("1000.00", numero="FASE4-VENTA-3")
        factura.receptor_nit = ""
        factura.receptor_razon_social = ""
        factura.save(update_fields=["receptor_nit", "receptor_razon_social"])

        assert CarteraBusinessService.resolver_cartera(str(factura.uuid)) is None

    def test_abonar_sin_cliente_uuid_delega_en_cartera_materializada(self):
        factura = _factura_venta("1000.00", numero="FASE4-VENTA-4")

        cartera, monto = CarteraBusinessService.registrar_abono(
            cartera_uuid=str(factura.uuid), monto="400.00"
        )

        assert monto == Decimal("400.00")
        assert cartera.valor_pagado == Decimal("400.00")
        assert cartera.cliente.numero_documento == "800777012"
        factura.refresh_from_db()
        assert factura.valor_pagado == Decimal("400.00")
