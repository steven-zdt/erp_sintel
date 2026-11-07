"""
Fase 3 (PLAN_ACCION_ERP_SINTEL): corrida integral del Modelo Pull con los
catalogos SEMILLA reales (seed_cuentas_puc_pymes, seed_tipos_comprobante,
seed_reglas_contables, seed_periodos_contables) -- sin ReglaContable creadas a
mano como hacen F22/F24.

Un documento por cada ruta de cada extractor (gastos, facturas VENTA/COMPRA,
nomina, los 6 tipos contabilizables de inventario) -> ejecutar_integracion_completa()
-> sin errores, cada asiento cuadra, el libro cuadra y la segunda corrida no
contabiliza nada.

La corrida sobre la BD dev destapo 3 bugs heredados del CRM que estos tests fijan:
- seed sembraba "CXC" y ExtractorFacturas emite "CXC_CLIENTES": ninguna factura
  de VENTA llegaba al libro.
- ExtractorGastos omitia RETEIVA aunque procesar_gasto la descuenta del total:
  el asiento de un proveedor con ReteIVA no cuadraba.
- KardexService guardaba costo 0 en salidas sin costo: asiento vacio.

Decisiones contables del 2026-10-17 (memoria.md) que tambien fija: una regla por
categoria de gasto, reglas de notas credito con los conceptos que emite el
extractor y toda cuenta de regla presente en el PUC semilla.
"""

import os
from datetime import date
from decimal import Decimal

from django.core.management import call_command
from django.db.models import Sum
from django.utils import timezone

from apps.clientes.models import Cliente
from apps.contabilidad.integracion.dtos import TipoTransaccion
from apps.contabilidad.integracion.extractores import inventario as ext_inventario
from apps.contabilidad.models import (
    AsientoContable,
    ConfiguracionRetenciones,
    CuentaContable,
    MovimientoContable,
    ReglaContable,
)
from apps.contabilidad.services.business_service import ContabilidadBusinessService
from apps.empleados.models import Contrato, Devengo, Empleado
from apps.facturas.models import Factura, NotaCredito
from apps.gastos.choices.categoria_contable import CATEGORIA_CONTABLE_CHOICES
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.gastos.services.business_service import GastoBusinessService
from apps.inventario.models import MovimientoInventario, Producto
from apps.inventario.services.business_service import KardexService
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase

D = Decimal
TM = MovimientoInventario.TipoMovimiento
RETENCIONES = ("RETEFUENTE", "RETEICA", "RETEIVA")

# Pares (tipo_transaccion, concepto) que emiten los extractores; las categorias
# de gasto (concepto = Gasto.categoria_contable) se agregan en el test.
PARES_EXTRACTORES = {
    TipoTransaccion.VENTA_FACTURA: (
        "INGRESO_PRINCIPAL",
        "IVA_GENERADO",
        *RETENCIONES,
        "CXC_CLIENTES",
    ),
    TipoTransaccion.COMPRA_GASTO: (
        "GASTO_GENERAL",
        "IVA_DESCONTABLE",
        *RETENCIONES,
        "PASIVO_COMPRA_GASTO",
    ),
    TipoTransaccion.VENTA_NOTA_CREDITO: (
        "DEVOLUCION_VENTA",
        "IVA_GENERADO",
        *RETENCIONES,
        "CXC_CLIENTES",
    ),
    TipoTransaccion.COMPRA_NOTA_CREDITO: (
        "DEVOLUCION_COMPRA",
        "IVA_DESCONTABLE",
        *RETENCIONES,
        "PASIVO_COMPRA_GASTO",
    ),
    TipoTransaccion.NOMINA_PAGO: (
        "NOMINA_SUELDOS",
        "NOMINA_AUXILIO_TRANSPORTE",
        "NOMINA_OTROS_DEVENGOS",
        "NOMINA_APORTE_SALUD",
        "NOMINA_APORTE_PENSION",
        "NOMINA_PRESTAMOS",
        "NOMINA_DESCUENTOS",
        "PASIVO_NOMINA_POR_PAGAR",
    ),
}


def _sembrar_catalogos():
    hoy = timezone.localdate()
    with open(os.devnull, "w") as nulo:
        for comando, kwargs in (
            ("seed_cuentas_puc_pymes", {}),
            ("seed_tipos_comprobante", {}),
            ("seed_reglas_contables", {}),
            ("seed_periodos_contables", {"year": str(hoy.year)}),
        ):
            call_command(comando, stdout=nulo, stderr=nulo, **kwargs)


class IntegracionCompletaConSemillaTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        _sembrar_catalogos()
        self.hoy = timezone.localdate()
        self._sembrar_documentos()

    # ---- datos origen ----

    def _sembrar_documentos(self):
        prov = Proveedor.objects.create(
            razon_social="F3 Proveedor SAS", numero_documento="900333001", tipo_documento="NIT"
        )
        prov_reteiva = Proveedor.objects.create(
            razon_social="F3 Proveedor ReteIVA SAS",
            numero_documento="900333002",
            tipo_documento="NIT",
        )
        Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="800333001",
            razon_social="F3 Cliente SAS",
            regimen_tributario="ORDINARIO",
        )
        for nit, tipo, pct in (
            (prov.numero_documento, "RETEFUENTE", "4.00"),
            (prov.numero_documento, "RETEICA", "0.97"),
            (prov_reteiva.numero_documento, "RETEIVA", "15.00"),
        ):
            ConfiguracionRetenciones.objects.create(
                tipo_tercero="PROVEEDOR",
                nit_tercero=nit,
                naturaleza="COMPRA",
                tipo_retencion=tipo,
                porcentaje_por_defecto=D(pct),
            )
        resolucion = ResolucionDIAN.objects.create(
            numero_resolucion="RES-F3",
            prefijo="F3DS",
            rango_desde=1,
            rango_hasta=1000,
            fecha_resolucion=date(self.hoy.year, 1, 1),
            fecha_inicio=date(self.hoy.year, 1, 1),
            fecha_fin=date(self.hoy.year + 1, 1, 1),
            vigente=True,
        )
        for proveedor, ref, categoria in (
            (prov, "F3-G1", "ARRENDAMIENTOS"),
            (prov_reteiva, "F3-G2", None),
        ):
            ok, out, _code = GastoBusinessService.procesar_gasto(
                {
                    "resolucion_dian": resolucion.id,
                    "proveedor": proveedor.id,
                    "fecha": self.hoy,
                    "subtotal": "1000000.00",
                    # el proveedor con ReteIVA trae IVA (la ReteIVA se calcula sobre el IVA)
                    "iva": "190000.00" if proveedor is prov_reteiva else "0",
                    "numero_documento_proveedor": ref,
                    "descripcion": f"Gasto {ref}",
                    "categoria_contable": categoria,
                }
            )
            self.assertTrue(ok, out)

        ahora = timezone.now()
        for numero, naturaleza, emisor, receptor in (
            ("F3V-1", "VENTA", "900123456", "800333001"),
            ("F3C-1", "COMPRA", "900333001", "900123456"),
        ):
            factura = Factura.objects.create(
                numero=numero,
                prefijo=numero[:3],
                consecutivo=1,
                tipo="FE",
                estado="ACEPTADA",
                naturaleza=naturaleza,
                fecha_emision=ahora,
                emisor_nit=emisor,
                emisor_razon_social=f"Emisor {emisor}",
                receptor_nit=receptor,
                receptor_razon_social=f"Receptor {receptor}",
                subtotal=D("1000000.00"),
                impuestos=D("190000.00"),
                total=D("1190000.00"),
            )
            # NC parcial: 100.000 + IVA 19.000, con ReteFuente 2.500.
            NotaCredito.objects.create(
                factura=factura,
                numero=f"NC-{numero}",
                fecha_emision=ahora,
                subtotal=D("100000.00"),
                impuestos=D("19000.00"),
                total=D("119000.00"),
                retefuente=D("2500.00"),
            )

        empleado = Empleado.objects.create(
            tipo_documento="CC",
            numero_documento="1033300001",
            primer_nombre="Ana",
            primer_apellido="Fase3",
            email="ana.f3@example.com",
            estado="ACTIVO",
            fecha_ingreso="2024-01-01",
            eps="EPS004",
            afp="AFP001",
            arl="ARL002",
        )
        contrato = Contrato.objects.create(
            empleado=empleado,
            tipo="INDEF",
            fecha_inicio="2024-01-01",
            salario_mensual=D("2000000.00"),
            cargo="Analista",
        )
        # 2.000.000 + 200.000 + 100.000 - 80.000 - 80.000 - 50.000 - 30.000
        Devengo.objects.create(
            empleado=empleado,
            contrato=contrato,
            periodo_mes=self.hoy.strftime("%Y-%m"),
            fecha_pago=self.hoy,
            salario_base=D("2000000.00"),
            auxilio_transporte=D("200000.00"),
            otros_devengos=D("100000.00"),
            salud_empleado=D("80000.00"),
            pension_empleado=D("80000.00"),
            prestamos=D("50000.00"),
            descuentos_operativos=D("30000.00"),
            neto_pagar=D("2060000.00"),
            # La nomina se contabiliza solo aprobada (rediseño de Empleados, Fase D).
            estado_pago="APROBADO",
        )

        # Salidas sin costo: KardexService las valora al costo promedio.
        producto = Producto.objects.create(
            codigo="F3-PROD-1", nombre="Producto F3", costo_promedio=D("50000")
        )
        for tipo, cantidad, costo in (
            (TM.ENTRADA_COMPRA, "10", "50000"),
            (TM.SALIDA_VENTA, "3", "0"),
            (TM.ENTRADA_AJUSTE, "2", "50000"),
            (TM.SALIDA_BAJA, "1", "0"),
            (TM.SALIDA_CONSUMO, "1", "0"),
            (TM.ENTRADA_DEVOLUCION, "1", "50000"),
        ):
            KardexService.registrar_movimiento(
                producto_id=producto.id, tipo=tipo, cantidad=D(cantidad), costo_unitario=D(costo)
            )

    # ---- tests ----

    def test_reglas_semilla_cubren_los_conceptos_de_los_extractores(self):
        sembradas = set(
            ReglaContable.objects.filter(activo=True).values_list("tipo_transaccion", "concepto")
        )
        pares = {
            (tipo.value, c) for tipo, conceptos in PARES_EXTRACTORES.items() for c in conceptos
        }
        pares |= {
            (TipoTransaccion.COMPRA_GASTO.value, categoria)
            for categoria, _nombre in CATEGORIA_CONTABLE_CHOICES
        }
        for tipo_mov, tipo_tx in ext_inventario._TIPOS_CONTABILIZABLES.items():
            pares |= {(tipo_tx.value, c) for c, _lado in ext_inventario._LINEAS_POR_TIPO[tipo_mov]}

        self.assertEqual(sorted(pares - sembradas), [])

    def test_cuentas_de_las_reglas_existen_en_el_puc_semilla(self):
        cuentas = set(CuentaContable.objects.values_list("codigo", flat=True))
        usadas = set(ReglaContable.objects.values_list("cuenta_codigo", flat=True))

        self.assertEqual(sorted(usadas - cuentas), [])

    def test_corrida_integral_contabiliza_todas_las_apps_y_cuadra(self):
        resumen = ContabilidadBusinessService().ejecutar_integracion_completa()

        esperados = {
            "ExtractorGastos": 2,
            "ExtractorFacturas": 4,
            "ExtractorNomina": 1,
            "ExtractorInventario": 6,
        }
        for nombre, contabilizados in esperados.items():
            stats = resumen["extractores"][nombre]
            self.assertNotIn("error", stats, nombre)
            self.assertEqual(stats["errores"], [], nombre)
            self.assertEqual(stats["contabilizados"], contabilizados, nombre)

        for asiento in AsientoContable.objects.all():
            totales = asiento.movimientos.aggregate(d=Sum("debe"), h=Sum("haber"))
            self.assertEqual(totales["d"], totales["h"], asiento.descripcion)
        libro = MovimientoContable.objects.aggregate(d=Sum("debe"), h=Sum("haber"))
        self.assertEqual(libro["d"], libro["h"])
        self.assertGreater(libro["d"], 0)

    def test_gasto_con_reteiva_registra_la_retencion_y_cuadra(self):
        ContabilidadBusinessService().ejecutar_integracion_completa()

        asiento = AsientoContable.objects.get(
            documento_origen_app="gastos", descripcion__contains="ReteIVA"
        )
        haber = dict(asiento.movimientos.filter(haber__gt=0).values_list("descripcion", "haber"))
        # Subtotal 1.000.000 + IVA 190.000; ReteIVA 15 % sobre el IVA = 28.500;
        # total neto 1.161.500 (= 1.190.000 - 28.500).
        self.assertEqual(haber["RETEIVA"], D("28500.00"))
        self.assertEqual(haber["PASIVO_COMPRA_GASTO"], D("1161500.00"))
        debe = dict(asiento.movimientos.filter(debe__gt=0).values_list("descripcion", "debe"))
        self.assertEqual(debe["IVA_DESCONTABLE"], D("190000.00"))

    def test_gasto_con_categoria_usa_la_cuenta_de_la_categoria(self):
        ContabilidadBusinessService().ejecutar_integracion_completa()

        doc = DocumentoSoporte.objects.get(categoria_contable="ARRENDAMIENTOS")
        asiento = AsientoContable.objects.get(
            documento_origen_app="gastos", documento_origen_id=doc.id
        )
        debe = dict(
            asiento.movimientos.filter(debe__gt=0).values_list("descripcion", "cuenta_codigo")
        )
        self.assertEqual(debe["ARRENDAMIENTOS"], "541005")

    def test_notas_credito_contabilizan_con_las_reglas_semilla(self):
        ContabilidadBusinessService().ejecutar_integracion_completa()

        def lineas(numero_nota):
            asiento = AsientoContable.objects.get(
                documento_origen_modelo="NotaCredito", descripcion__contains=numero_nota
            )
            return {
                m.descripcion: (m.cuenta_codigo, m.debe, m.haber) for m in asiento.movimientos.all()
            }

        # Venta: DB devolucion + IVA; CR ReteFuente reversada + CxC neta.
        self.assertEqual(
            lineas("NC-F3V-1"),
            {
                "DEVOLUCION_VENTA": ("417505", D("100000.00"), D("0")),
                "IVA_GENERADO": ("240801", D("19000.00"), D("0")),
                "RETEFUENTE": ("135515", D("0"), D("2500.00")),
                "CXC_CLIENTES": ("130505", D("0"), D("116500.00")),
            },
        )
        # Compra, espejo: DB CxP neta + ReteFuente; CR devolucion + IVA descontable.
        self.assertEqual(
            lineas("NC-F3C-1"),
            {
                "DEVOLUCION_COMPRA": ("519595", D("0"), D("100000.00")),
                "IVA_DESCONTABLE": ("240802", D("0"), D("19000.00")),
                "RETEFUENTE": ("236540", D("2500.00"), D("0")),
                "PASIVO_COMPRA_GASTO": ("233595", D("116500.00"), D("0")),
            },
        )

    def test_segunda_corrida_es_idempotente(self):
        servicio = ContabilidadBusinessService()
        servicio.ejecutar_integracion_completa()
        asientos = AsientoContable.objects.count()

        resumen = servicio.ejecutar_integracion_completa()

        self.assertEqual(AsientoContable.objects.count(), asientos)
        for nombre, stats in resumen["extractores"].items():
            self.assertEqual(stats["total"], 0, nombre)
            self.assertEqual(stats["errores"], [], nombre)
