"""
Fase 12 (autorizada por el usuario 2026-09-25): Service Layer de
RequisicionCompra -- numeracion, maquina de estados, DSV/multitenant, y
crear_orden_desde_requisicion (que delega en OrdenCompraBusinessService sin
duplicar su logica DSV, ver docs/compras/REQUISICIONES_DESIGN.md).
"""

from datetime import date, timedelta
from decimal import Decimal

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.requisiciones.services.business_service import (
    RequisicionCompraBusinessService,
)
from apps.compras.tests.factories import datos_numeracion_requisicion, numero_requisicion
from apps.core.eliminacion import eliminar_en_cascada
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.facturas.models import Factura
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase


class RequisicionCompraServiceTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Req Service")
        self.solicitante = Perfil.objects.get_or_create(
            user=self.user,
            defaults={"cargo": "Analista de Compras"},
        )[0]
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor Req Service",
            tipo_documento="NIT",
            numero_documento="900700200",
            activo=True,
        )
        self.plantilla = PlantillaOrdenCompra.objects.create(
            nombre="Plantilla Req Service",
            prefijo="REQOC",
            rango_desde=1,
            rango_hasta=1000,
            consecutivo_actual=1,
            vigente=True,
        )
        # La Cotizacion de origen es OBLIGATORIA al crear una RequisicionCompra
        # desde 2026-09-26 (decision del usuario) -- ver
        # RequisicionCompraBusinessService.crear_requisicion().
        self.cotizacion = Cotizacion.objects.create(
            numero_cotizacion="COT-REQ-SERVICE-001",
            fecha_vencimiento="2026-12-31",
        )

    def _items_data(self, cantidad="3", valor_unitario="50000"):
        return [
            {
                "tipo_item": "BIEN",
                "descripcion": "Item de prueba servicio",
                "cantidad_solicitada": cantidad,
                "valor_unitario_estimado": valor_unitario,
                "porcentaje_iva": "0",
                "unidad_medida": "UND",
            }
        ]

    def _crear_requisicion(self, **overrides):
        data = {
            "fecha_necesidad": date.today() + timedelta(days=7),
            "tipo": "BIEN",
            "prioridad": "MEDIA",
            "justificacion": "Necesidad real de prueba",
            "observaciones": "",
            "proyecto": None,
            "responsable_aprobacion": None,
            **datos_numeracion_requisicion(),
        }
        data.update(overrides)
        ok, result, code = RequisicionCompraBusinessService.crear_requisicion(
            data,
            self._items_data(),
            self.sede,
            self.solicitante,
        )
        self.assertTrue(ok, result)
        self.assertEqual(code, 201)
        return result

    # ── Numeracion ────────────────────────────────────────────────────

    def test_numeracion_secuencial_por_empresa(self):
        r1 = self._crear_requisicion()
        r2 = self._crear_requisicion()
        self.assertEqual(r1.numero_documento, numero_requisicion(1))
        self.assertEqual(r2.numero_documento, numero_requisicion(2))
        self.assertEqual(r1.consecutivo, 1)
        self.assertEqual(r2.consecutivo, 2)

    # NOTA: no existe un test de "numeracion aislada entre 2 empresas del
    # mismo schema" -- Empresa es SINGLETON por tenant schema a nivel de BD
    # (UniqueConstraint 'unique_singleton_empresa_per_schema',
    # apps/empresa/models.py:168-171, "Solo se permite una empresa
    # por tenant"). El aislamiento real entre tenants es a nivel de SCHEMA
    # de PostgreSQL (django-tenants), no de multiples filas Empresa dentro
    # del mismo schema -- ya cubierto por la infraestructura compartida de
    # tenant, no algo que este submodulo deba re-probar por separado.

    # ── Creacion: validaciones ──────────────────────────────────────────

    def test_crear_sin_items_es_rechazado(self):
        ok, result, code = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today() + timedelta(days=1),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "x",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
                "cotizaciones": [self.cotizacion],
                **datos_numeracion_requisicion(),
            },
            [],
            self.sede,
            self.solicitante,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 400)

    def test_crear_sin_sede_es_rechazado(self):
        ok, result, code = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today() + timedelta(days=1),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "x",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
                "cotizaciones": [self.cotizacion],
                **datos_numeracion_requisicion(),
            },
            self._items_data(),
            None,
            self.solicitante,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 422)

    def test_crear_sin_cotizacion_es_permitido(self):
        """PLAN_NUEVA_REQUISICION_FORMULARIO #1: la cotizacion de origen dejo
        de ser obligatoria (el test heredado del CRM esperaba
        `cotizacion_requerida`, regla ya revertida en el servicio)."""
        req = self._crear_requisicion()
        self.assertFalse(req.cotizaciones_vinculadas.exists())

    def test_crear_sin_plantilla_es_rechazado(self):
        ok, result, code = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today() + timedelta(days=1),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "x",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
            },
            self._items_data(),
            self.sede,
            self.solicitante,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 422)
        self.assertEqual(result.get("error"), "plantilla_requerida")

    def test_crear_con_cotizacion_la_vincula_como_origen(self):
        req = self._crear_requisicion(cotizaciones=[self.cotizacion])
        vinculo = req.cotizaciones_vinculadas.get()
        self.assertEqual(vinculo.cotizacion_id, self.cotizacion.id)
        self.assertEqual(vinculo.tipo_relacion, "ORIGEN")

    def test_crear_con_cotizacion_inexistente_es_rechazado(self):
        ok, result, code = RequisicionCompraBusinessService.crear_requisicion(
            {
                "fecha_necesidad": date.today() + timedelta(days=1),
                "tipo": "BIEN",
                "prioridad": "MEDIA",
                "justificacion": "x",
                "observaciones": "",
                "proyecto": None,
                "responsable_aprobacion": None,
                "cotizaciones": ["00000000-0000-0000-0000-000000000000"],
                **datos_numeracion_requisicion(),
            },
            self._items_data(),
            self.sede,
            self.solicitante,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 400)
        self.assertEqual(result.get("error"), "cotizacion_invalida")

    def test_fecha_necesidad_anterior_a_solicitud_viola_constraint_db(self):
        req = self._crear_requisicion()
        req.fecha_necesidad = req.fecha_solicitud - timedelta(days=1)
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError), transaction.atomic():
            req.save()

    # ── Maquina de estados ──────────────────────────────────────────────

    def test_flujo_feliz_borrador_a_aprobada(self):
        req = self._crear_requisicion()
        self.assertEqual(req.estado, RequisicionCompra.Estado.BORRADOR)

        ok, req, code = RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        self.assertTrue(ok, req)
        self.assertEqual(req.estado, RequisicionCompra.Estado.PENDIENTE_APROBACION)

        ok, req, code = RequisicionCompraBusinessService.aprobar_requisicion(str(req.uuid))
        self.assertTrue(ok, req)
        self.assertEqual(req.estado, RequisicionCompra.Estado.APROBADA)
        item = req.items.first()
        self.assertEqual(item.cantidad_aprobada, item.cantidad_solicitada)

    def test_enviar_a_aprobacion_sin_justificacion_es_rechazado(self):
        req = self._crear_requisicion(justificacion="")
        ok, result, code = RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        self.assertFalse(ok)
        self.assertEqual(code, 422)

    def test_rechazar_sin_motivo_es_rechazado(self):
        req = self._crear_requisicion()
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        ok, result, code = RequisicionCompraBusinessService.rechazar_requisicion(str(req.uuid), "")
        self.assertFalse(ok)
        self.assertEqual(code, 422)

    def test_rechazar_con_motivo_queda_en_historial(self):
        req = self._crear_requisicion()
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        ok, req, code = RequisicionCompraBusinessService.rechazar_requisicion(
            str(req.uuid),
            "No se aprueba por presupuesto insuficiente.",
        )
        self.assertTrue(ok, req)
        self.assertEqual(req.estado, RequisicionCompra.Estado.RECHAZADA)
        historial = req.historial_estados.order_by("-created_at").first()
        self.assertEqual(historial.estado_nuevo, "RECHAZADA")
        self.assertIn("presupuesto", historial.comentario)

    def test_transicion_invalida_es_rechazada(self):
        req = self._crear_requisicion()
        # BORRADOR -> APROBADA directo no esta permitido (debe pasar por PENDIENTE_APROBACION)
        ok, result, code = RequisicionCompraBusinessService._transicionar(
            str(req.uuid),
            RequisicionCompra.Estado.APROBADA,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 400)

    def test_transicion_idempotente_no_escribe_historial_duplicado(self):
        req = self._crear_requisicion()
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        historial_antes = req.historial_estados.count()

        ok, req2, code = RequisicionCompraBusinessService._transicionar(
            str(req.uuid),
            RequisicionCompra.Estado.PENDIENTE_APROBACION,
        )
        self.assertTrue(ok)
        req.refresh_from_db()
        self.assertEqual(req.historial_estados.count(), historial_antes)

    def test_cancelar_desde_borrador(self):
        req = self._crear_requisicion()
        ok, req, code = RequisicionCompraBusinessService.cancelar_requisicion(
            str(req.uuid), "Ya no se necesita"
        )
        self.assertTrue(ok, req)
        self.assertEqual(req.estado, RequisicionCompra.Estado.CANCELADA)

    def test_cancelar_estado_terminal_no_permite_mas_transiciones(self):
        req = self._crear_requisicion()
        RequisicionCompraBusinessService.cancelar_requisicion(str(req.uuid))
        ok, result, code = RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        self.assertFalse(ok)

    # ── Multitenant / DSV ────────────────────────────────────────────────

    # ── Actualizar / Eliminar (§45 del plan: casos de rechazo obligatorios) ──

    def test_actualizar_requisicion_aprobada_es_rechazada(self):
        req = self._crear_requisicion()
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        RequisicionCompraBusinessService.aprobar_requisicion(str(req.uuid))

        ok, result, code = RequisicionCompraBusinessService.actualizar_requisicion(
            str(req.uuid),
            {"observaciones": "Intento de edicion post-aprobacion"},
            None,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 400)
        req.refresh_from_db()
        self.assertEqual(req.observaciones, "")

    def test_eliminar_requisicion_conserva_sus_ordenes(self):
        req = self._requisicion_aprobada()
        item = req.items.first()
        oc_data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today().isoformat(),
        }
        ok, orden, _ = RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req.uuid),
            oc_data,
            [{"requisicion_item_uuid": str(item.uuid), "cantidad": "1"}],
            self.sede,
        )
        self.assertTrue(ok, orden)

        resumen = eliminar_en_cascada(req)

        self.assertFalse(RequisicionCompra.objects.filter(uuid=req.uuid).exists())
        self.assertTrue(orden.__class__.objects.filter(pk=orden.pk).exists())
        self.assertFalse(orden.items.exclude(requisicion_item_uuid=None).exists())
        self.assertTrue(any("se conserva" in a for a in resumen["avisos"]), resumen["avisos"])

    def test_eliminar_requisicion_la_borra(self):
        req = self._crear_requisicion()
        eliminar_en_cascada(req)
        self.assertFalse(RequisicionCompra.objects.filter(uuid=req.uuid).exists())

    def test_rechazar_o_cancelar_quita_el_vinculo_y_la_cotizacion_admite_otras(self):
        """Decision del usuario 2026-11-30."""
        cotizacion = Cotizacion.objects.create(
            numero_cotizacion="COT-REQ-VARIAS",
            fecha_vencimiento=date.today() + timedelta(days=30),
        )
        primera, segunda = self._crear_requisicion(), self._crear_requisicion()
        for req in (primera, segunda):
            ok, result, _ = RequisicionCompraBusinessService.vincular_cotizacion(
                str(req.uuid), str(cotizacion.uuid)
            )
            self.assertTrue(ok, result)
        self.assertEqual(cotizacion.requisiciones_vinculadas.count(), 2)

        RequisicionCompraBusinessService.enviar_a_aprobacion(str(primera.uuid))
        ok, result, _ = RequisicionCompraBusinessService.rechazar_requisicion(
            str(primera.uuid), "No aplica"
        )
        self.assertTrue(ok, result)
        self.assertFalse(primera.cotizaciones_vinculadas.exists())
        ok, result, code = RequisicionCompraBusinessService.vincular_cotizacion(
            str(primera.uuid), str(cotizacion.uuid)
        )
        self.assertEqual((ok, code, result["error"]), (False, 422, "requisicion_cerrada"))

        ok, result, _ = RequisicionCompraBusinessService.cancelar_requisicion(str(segunda.uuid))
        self.assertTrue(ok, result)
        self.assertFalse(cotizacion.requisiciones_vinculadas.exists())

    def test_eliminar_requisicion_con_factura_vinculada_conserva_la_factura(self):
        req = self._crear_requisicion()
        factura = Factura.objects.create(
            numero="FAC-REQ-DEL-1",
            prefijo="FAC",
            consecutivo=1,
            tipo="FE",
            estado="BORRADOR",
            fecha_emision=date.today(),
            emisor_nit="900111222",
            emisor_razon_social="Emisor Test",
            receptor_nit="800222333",
            receptor_razon_social="Receptor Test",
            subtotal=Decimal("100000.00"),
            impuestos=Decimal("19000.00"),
            total=Decimal("119000.00"),
        )
        RequisicionCompraBusinessService.vincular_factura(str(req.uuid), str(factura.uuid))
        eliminar_en_cascada(req)
        self.assertFalse(RequisicionCompra.objects.filter(uuid=req.uuid).exists())
        self.assertTrue(Factura.objects.filter(pk=factura.pk).exists())

    # ── crear_orden_desde_requisicion ────────────────────────────────────

    def _requisicion_aprobada(self, cantidad="3"):
        # La orden hereda de aqui su origen obligatorio.
        req = self._crear_requisicion(cotizaciones=[self.cotizacion])
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        ok, req, code = RequisicionCompraBusinessService.aprobar_requisicion(str(req.uuid))
        self.assertTrue(ok, req)
        return req

    def test_crear_orden_desde_requisicion_marca_atendida_si_se_ordena_todo(self):
        req = self._requisicion_aprobada()
        item = req.items.first()
        oc_data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today().isoformat(),
        }
        items_ordenados = [{"requisicion_item_uuid": str(item.uuid), "cantidad": "3"}]

        ok, orden, code = RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req.uuid),
            oc_data,
            items_ordenados,
            self.sede,
        )
        self.assertTrue(ok, orden)
        self.assertEqual(code, 201)
        self.assertIsInstance(orden, OrdenCompra)
        self.assertEqual(
            list(orden.requisiciones_vinculadas.values_list("requisicion_id", flat=True)),
            [req.id],
        )

        req.refresh_from_db()
        self.assertEqual(req.estado, RequisicionCompra.Estado.ATENDIDA)
        item.refresh_from_db()
        self.assertEqual(item.cantidad_ordenada, Decimal("3.00"))
        self.assertEqual(item.cantidad_pendiente, Decimal("0.00"))

    def test_crear_orden_desde_requisicion_parcial_queda_parcialmente_atendida(self):
        req = self._requisicion_aprobada()
        item = req.items.first()
        oc_data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today().isoformat(),
        }
        items_ordenados = [{"requisicion_item_uuid": str(item.uuid), "cantidad": "1"}]

        ok, orden, code = RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req.uuid),
            oc_data,
            items_ordenados,
            self.sede,
        )
        self.assertTrue(ok, orden)

        req.refresh_from_db()
        self.assertEqual(req.estado, RequisicionCompra.Estado.PARCIALMENTE_ATENDIDA)
        item.refresh_from_db()
        self.assertEqual(item.cantidad_ordenada, Decimal("1.00"))
        self.assertEqual(item.cantidad_pendiente, Decimal("2.00"))

    def test_crear_orden_desde_requisicion_dos_ordenes_completa_atendida(self):
        req = self._requisicion_aprobada()
        item = req.items.first()
        oc_data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today().isoformat(),
        }

        RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req.uuid),
            oc_data,
            [{"requisicion_item_uuid": str(item.uuid), "cantidad": "1"}],
            self.sede,
        )
        req.refresh_from_db()
        self.assertEqual(req.estado, RequisicionCompra.Estado.PARCIALMENTE_ATENDIDA)

        RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req.uuid),
            oc_data,
            [{"requisicion_item_uuid": str(item.uuid), "cantidad": "2"}],
            self.sede,
        )
        req.refresh_from_db()
        self.assertEqual(req.estado, RequisicionCompra.Estado.ATENDIDA)
        self.assertEqual(
            OrdenCompra.objects.filter(requisiciones_vinculadas__requisicion=req)
            .distinct()
            .count(),
            2,
        )

    def test_crear_orden_no_permite_ordenar_mas_de_lo_pendiente(self):
        req = self._requisicion_aprobada()
        item = req.items.first()
        oc_data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today().isoformat(),
        }

        ok, result, code = RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req.uuid),
            oc_data,
            [{"requisicion_item_uuid": str(item.uuid), "cantidad": "999"}],
            self.sede,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 422)
        self.assertFalse(
            OrdenCompra.objects.filter(requisiciones_vinculadas__requisicion=req).exists()
        )

    def test_crear_orden_desde_requisicion_no_aprobada_es_rechazado(self):
        req = self._crear_requisicion()  # BORRADOR
        item = req.items.first()
        oc_data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today().isoformat(),
        }

        ok, result, code = RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req.uuid),
            oc_data,
            [{"requisicion_item_uuid": str(item.uuid), "cantidad": "1"}],
            self.sede,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 422)

    def test_crear_orden_item_de_otra_requisicion_es_rechazado(self):
        req1 = self._requisicion_aprobada()
        req2 = self._requisicion_aprobada()
        item_de_req2 = req2.items.first()
        oc_data = {
            "plantilla": str(self.plantilla.uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today().isoformat(),
        }

        ok, result, code = RequisicionCompraBusinessService.crear_orden_desde_requisicion(
            str(req1.uuid),
            oc_data,
            [{"requisicion_item_uuid": str(item_de_req2.uuid), "cantidad": "1"}],
            self.sede,
        )
        self.assertFalse(ok)
        self.assertEqual(code, 400)
