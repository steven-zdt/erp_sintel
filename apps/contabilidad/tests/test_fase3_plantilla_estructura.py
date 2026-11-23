"""Fase 3 (acotada): estructura del asiento por PlantillaContable para facturas VENTA/COMPRA.

Cubre el gate (plantilla_motor_para_factura: solo facturas de venta/compra) y el builder
(construir_movimientos_desde_plantilla: cuentas/naturaleza de la plantilla, montos de las lineas,
columnas estructuradas, omision de lineas en 0 y passthrough del ajuste al peso).
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from apps.contabilidad.integracion.dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from apps.contabilidad.integracion.plantilla_builder import (
    construir_movimientos_desde_plantilla,
    plantilla_motor_para_factura,
)
from apps.contabilidad.integracion.resolver import ResolverCuentas
from apps.contabilidad.models import (
    CuentaContable,
    LineaPlantilla,
    PlantillaContable,
    ReglaContable,
)


def _dto(tipo, lineas, app="facturas", modelo="Factura"):
    return TransaccionEconomica(
        tipo=tipo,
        fecha=date(2026, 11, 1),
        descripcion="doc test",
        tercero=TerceroSnapshot(
            tipo=TipoTercero.CLIENTE, id_origen=0, nit="900123", razon_social="Tercero SA"
        ),
        lineas=lineas,
        documento_origen=DocumentoOrigen(app_label=app, modelo=modelo, id=1, numero="DOC-1"),
    )


class TestGatePlantillaMotorParaFactura(TestCase):
    """El gate solo aplica a FACTURAS de venta/compra; no a gastos, notas, pagos ni cobros."""

    def test_venta_factura(self):
        dto = _dto(TipoTransaccion.VENTA_FACTURA, [])
        self.assertEqual(plantilla_motor_para_factura(dto), "VENTA")

    def test_compra_factura(self):
        dto = _dto(TipoTransaccion.COMPRA_GASTO, [])
        self.assertEqual(plantilla_motor_para_factura(dto), "COMPRA")

    def test_gasto_no_entra(self):
        # Gastos tambien usan COMPRA_GASTO pero app=gastos/modelo=DocumentoSoporte -> None.
        dto = _dto(TipoTransaccion.COMPRA_GASTO, [], app="gastos", modelo="DocumentoSoporte")
        self.assertIsNone(plantilla_motor_para_factura(dto))

    def test_nota_credito_no_entra(self):
        dto = _dto(TipoTransaccion.VENTA_NOTA_CREDITO, [], modelo="Factura")
        self.assertIsNone(plantilla_motor_para_factura(dto))

    def test_pago_proveedor_no_entra(self):
        dto = _dto(TipoTransaccion.PAGO_PROVEEDOR, [], app="proveedores", modelo="PagoProveedor")
        self.assertIsNone(plantilla_motor_para_factura(dto))


class TestBuilderPlantilla(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.resolver = ResolverCuentas()
        # Cuentas de la plantilla VENTA
        for codigo, nombre, tipo in [
            ("413501", "Ingresos", "INGRESO"),
            ("240801", "IVA generado", "PASIVO"),
            ("135517", "ReteIVA", "ACTIVO"),
            ("135515", "ReteFuente", "ACTIVO"),
            ("135518", "ReteICA", "ACTIVO"),
            ("130505", "CxC", "ACTIVO"),
            ("519595", "Gasto", "GASTO"),
            ("240802", "IVA descontable", "ACTIVO"),
            ("233595", "Pasivo compra", "PASIVO"),
            ("429505", "Ajuste redondeo", "INGRESO"),
        ]:
            CuentaContable.objects.get_or_create(
                codigo=codigo, defaults={"nombre": nombre, "tipo": tipo, "nivel": 6}
            )

        cls.venta = PlantillaContable.objects.create(
            nombre="VENTA test", tipo_transaccion="VENTA", activo=True
        )
        for orden, (origen, nat, codigo) in enumerate(
            [
                ("SALDO_BASE", "HABER", "413501"),
                ("IVA_GENERADO", "HABER", "240801"),
                ("RETEIVA", "DEBE", "135517"),
                ("RETEFUENTE", "DEBE", "135515"),
                ("RETEICA", "DEBE", "135518"),
                ("TOTAL_DOCUMENTO", "DEBE", "130505"),
            ],
            start=1,
        ):
            LineaPlantilla.objects.create(
                plantilla=cls.venta,
                cuenta_contable=CuentaContable.objects.get(codigo=codigo),
                naturaleza=nat,
                origen_valor=origen,
                porcentaje_aplicar=Decimal("100.00"),
                orden=orden,
            )

        cls.compra = PlantillaContable.objects.create(
            nombre="COMPRA test", tipo_transaccion="COMPRA", activo=True
        )
        for orden, (origen, nat, codigo) in enumerate(
            [
                ("SALDO_BASE", "DEBE", "519595"),
                ("IVA_DESCONTABLE", "DEBE", "240802"),
                ("TOTAL_DOCUMENTO", "HABER", "233595"),
            ],
            start=1,
        ):
            LineaPlantilla.objects.create(
                plantilla=cls.compra,
                cuenta_contable=CuentaContable.objects.get(codigo=codigo),
                naturaleza=nat,
                origen_valor=origen,
                porcentaje_aplicar=Decimal("100.00"),
                orden=orden,
            )

    def _firma(self, movs):
        return {(m.cuenta_codigo, m.debe, m.haber) for m in movs}

    def test_venta_estructura_y_columnas(self):
        dto = _dto(
            TipoTransaccion.VENTA_FACTURA,
            [
                LineaTransaccion(concepto="INGRESO_PRINCIPAL", monto=Decimal("1000"), lado="HABER"),
                LineaTransaccion(concepto="IVA_GENERADO", monto=Decimal("190"), lado="HABER"),
                LineaTransaccion(concepto="CXC_CLIENTES", monto=Decimal("1190"), lado="DEBE"),
            ],
        )
        movs, debe, haber = construir_movimientos_desde_plantilla(dto, self.venta, self.resolver)
        self.assertEqual(debe, haber)  # cuadra
        self.assertEqual(
            self._firma(movs),
            {
                ("413501", Decimal("0"), Decimal("1000")),
                ("240801", Decimal("0"), Decimal("190")),
                ("130505", Decimal("1190"), Decimal("0")),
            },
        )
        # Las lineas de retencion en 0 se omiten (no hay 135517/135515/135518).
        self.assertNotIn("135517", {m.cuenta_codigo for m in movs})
        # Columna estructurada del IVA generado poblada.
        iva_mov = next(m for m in movs if m.cuenta_codigo == "240801")
        self.assertEqual(iva_mov.iva_generado, Decimal("190"))

    def test_venta_con_retenciones(self):
        dto = _dto(
            TipoTransaccion.VENTA_FACTURA,
            [
                LineaTransaccion(concepto="INGRESO_PRINCIPAL", monto=Decimal("1000"), lado="HABER"),
                LineaTransaccion(concepto="IVA_GENERADO", monto=Decimal("190"), lado="HABER"),
                LineaTransaccion(concepto="RETEFUENTE", monto=Decimal("25"), lado="DEBE"),
                LineaTransaccion(concepto="CXC_CLIENTES", monto=Decimal("1165"), lado="DEBE"),
            ],
        )
        movs, debe, haber = construir_movimientos_desde_plantilla(dto, self.venta, self.resolver)
        self.assertEqual(debe, haber)
        rete = next(m for m in movs if m.cuenta_codigo == "135515")
        self.assertEqual((rete.debe, rete.retefuente), (Decimal("25"), Decimal("25")))

    def test_compra_iva_descontable(self):
        dto = _dto(
            TipoTransaccion.COMPRA_GASTO,
            [
                LineaTransaccion(concepto="GASTO_GENERAL", monto=Decimal("1000"), lado="DEBE"),
                LineaTransaccion(concepto="IVA_DESCONTABLE", monto=Decimal("190"), lado="DEBE"),
                LineaTransaccion(
                    concepto="PASIVO_COMPRA_GASTO", monto=Decimal("1190"), lado="HABER"
                ),
            ],
        )
        movs, debe, haber = construir_movimientos_desde_plantilla(dto, self.compra, self.resolver)
        self.assertEqual(debe, haber)
        iva = next(m for m in movs if m.cuenta_codigo == "240802")
        self.assertEqual((iva.debe, iva.iva_descontable), (Decimal("190"), Decimal("190")))

    def test_plantilla_incompleta_rechaza_con_mensaje_claro(self):
        """La plantilla COMPRA de prueba no tiene RETEFUENTE: un documento con retencion no se
        contabiliza por plantilla (no se pierde el importe en silencio)."""
        from apps.contabilidad.integracion.excepciones import ConfiguracionContableIncompleteError

        dto = _dto(
            TipoTransaccion.COMPRA_GASTO,
            [
                LineaTransaccion(concepto="GASTO_GENERAL", monto=Decimal("1000"), lado="DEBE"),
                LineaTransaccion(concepto="RETEFUENTE", monto=Decimal("25"), lado="HABER"),
                LineaTransaccion(
                    concepto="PASIVO_COMPRA_GASTO", monto=Decimal("975"), lado="HABER"
                ),
            ],
        )
        with self.assertRaisesMessage(ConfiguracionContableIncompleteError, "RETEFUENTE"):
            construir_movimientos_desde_plantilla(dto, self.compra, self.resolver)

    def test_concepto_desconocido_rechaza(self):
        from apps.contabilidad.integracion.excepciones import ConfiguracionContableIncompleteError

        dto = _dto(
            TipoTransaccion.VENTA_FACTURA,
            [
                LineaTransaccion(concepto="INGRESO_PRINCIPAL", monto=Decimal("1000"), lado="HABER"),
                LineaTransaccion(concepto="CONCEPTO_RARO", monto=Decimal("5"), lado="DEBE"),
                LineaTransaccion(concepto="CXC_CLIENTES", monto=Decimal("995"), lado="DEBE"),
            ],
        )
        with self.assertRaisesMessage(ConfiguracionContableIncompleteError, "CONCEPTO_RARO"):
            construir_movimientos_desde_plantilla(dto, self.venta, self.resolver)

    def _firma_agregada(self, movs):
        agg = {}
        for m in movs:
            d, h = agg.get(m.cuenta_codigo, (Decimal("0"), Decimal("0")))
            agg[m.cuenta_codigo] = (d + m.debe, h + m.haber)
        return agg

    def test_passthrough_ajuste_redondeo_equivale_al_extractor(self):
        """La linea de ajuste al peso se pasa tal cual (misma cuenta que el resolver), de modo que
        el builder de plantilla produce el MISMO asiento (agregado por cuenta) que el camino-extractor."""
        from apps.contabilidad.integracion.contabilizador import Contabilizador

        ReglaContable.objects.create(
            tipo_transaccion="COMPRA_GASTO",
            concepto="AJUSTE_REDONDEO_INGRESO",
            cuenta_codigo="429505",
            activo=True,
        )
        dto = _dto(
            TipoTransaccion.COMPRA_GASTO,
            [
                LineaTransaccion(concepto="GASTO_GENERAL", monto=Decimal("1000"), lado="DEBE"),
                LineaTransaccion(
                    concepto="PASIVO_COMPRA_GASTO", monto=Decimal("1001"), lado="HABER"
                ),
                LineaTransaccion(
                    concepto="AJUSTE_REDONDEO_INGRESO", monto=Decimal("1"), lado="DEBE"
                ),
            ],
        )
        movs_pl, debe, haber = construir_movimientos_desde_plantilla(
            dto, self.compra, self.resolver
        )
        self.assertEqual(debe, haber)  # el ajuste cuadra el asiento

        movs_ext, _, _ = Contabilizador()._movimientos_desde_lineas(dto)
        self.assertEqual(self._firma_agregada(movs_pl), self._firma_agregada(movs_ext))


class TestNotaCreditoNoUsaPlantilla(TestCase):
    """La nota credito resuelve por ReglaContable aunque haya plantilla activa (NC138, 2026-11-23)."""

    @classmethod
    def setUpTestData(cls):
        for codigo, tipo in [
            ("413501", "INGRESO"),
            ("130505", "ACTIVO"),
            ("417505", "INGRESO"),
            ("519595", "GASTO"),
            ("233595", "PASIVO"),
        ]:
            CuentaContable.objects.get_or_create(
                codigo=codigo, defaults={"nombre": codigo, "tipo": tipo, "nivel": 6}
            )
        for motor, base, lado_base, total, lado_total in [
            ("VENTA", "413501", "HABER", "130505", "DEBE"),
            ("COMPRA", "519595", "DEBE", "233595", "HABER"),
        ]:
            plantilla = PlantillaContable.objects.create(
                nombre=f"{motor} nc", tipo_transaccion=motor, activo=True
            )
            for orden, (origen, lado, codigo) in enumerate(
                [("SALDO_BASE", lado_base, base), ("TOTAL_DOCUMENTO", lado_total, total)], start=1
            ):
                LineaPlantilla.objects.create(
                    plantilla=plantilla,
                    cuenta_contable=CuentaContable.objects.get(codigo=codigo),
                    naturaleza=lado,
                    origen_valor=origen,
                    orden=orden,
                )
        for tipo, concepto, codigo in [
            ("VENTA_NOTA_CREDITO", "DEVOLUCION_VENTA", "417505"),
            ("VENTA_NOTA_CREDITO", "CXC_CLIENTES", "130505"),
            ("COMPRA_NOTA_CREDITO", "DEVOLUCION_COMPRA", "519595"),
            ("COMPRA_NOTA_CREDITO", "PASIVO_COMPRA_GASTO", "233595"),
        ]:
            ReglaContable.objects.update_or_create(
                tipo_transaccion=tipo,
                concepto=concepto,
                defaults={"cuenta_codigo": codigo, "activo": True},
            )

    def test_nota_credito_venta(self):
        r = ResolverCuentas()
        tipo = "VENTA_NOTA_CREDITO"
        self.assertEqual(r.resolver_cuenta("DEVOLUCION_VENTA", tipo, lado="DEBE"), "417505")
        self.assertEqual(r.resolver_cuenta("CXC_CLIENTES", tipo, lado="HABER"), "130505")

    def test_nota_credito_compra(self):
        r = ResolverCuentas()
        tipo = "COMPRA_NOTA_CREDITO"
        self.assertEqual(r.resolver_cuenta("DEVOLUCION_COMPRA", tipo, lado="HABER"), "519595")
        self.assertEqual(r.resolver_cuenta("PASIVO_COMPRA_GASTO", tipo, lado="DEBE"), "233595")

    def test_la_plantilla_no_pisa_la_categoria_ni_el_banco(self):
        for concepto, codigo in [("PARAFISCALES", "510570"), ("BANCOS_PAGO_GASTO", "111005")]:
            CuentaContable.objects.get_or_create(
                codigo=codigo, defaults={"nombre": codigo, "tipo": "GASTO", "nivel": 6}
            )
            ReglaContable.objects.update_or_create(
                tipo_transaccion="COMPRA_GASTO",
                concepto=concepto,
                defaults={"cuenta_codigo": codigo, "activo": True},
            )
        r = ResolverCuentas()
        self.assertEqual(r.resolver_cuenta("PARAFISCALES", "COMPRA_GASTO", lado="DEBE"), "510570")
        self.assertEqual(
            r.resolver_cuenta("BANCOS_PAGO_GASTO", "COMPRA_GASTO", lado="HABER"), "111005"
        )

    def test_factura_sigue_usando_la_plantilla(self):
        r = ResolverCuentas()
        self.assertEqual(r.resolver_cuenta("CXC_CLIENTES", "VENTA_FACTURA", lado="DEBE"), "130505")
        self.assertEqual(
            r.resolver_cuenta("INGRESO_PRINCIPAL", "VENTA_FACTURA", lado="HABER"), "413501"
        )
