"""Control de costos de la orden e indicadores de la requisicion (2026-12-08)."""

from decimal import Decimal

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services.trace_service import ApprovalTraceService
from apps.compras.requisiciones.services.business_service import RequisicionCompraBusinessService
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.compras.services.control_costos_service import ControlCostosService
from apps.compras.tests import test_origen_y_soporte_proveedor as base


class ControlCostosTests(base.OrigenYSoporteProveedorTests):
    # No repetir las pruebas heredadas.
    test_sin_origen_no_se_crea_y_con_cotizacion_si = None
    test_pdf_y_costo_real_no_cambian_el_total = None
    test_costo_real_por_linea = None
    test_la_plantilla_puede_exigir_cotizacion_salvo_al_admin = None

    def test_sobrecosto_exige_nota_y_queda_registrado(self):
        # La orden de prueba cuesta 2.000.
        self.cotizacion.total_con_impuestos = Decimal("1500")
        self.cotizacion.save(update_fields=["total_con_impuestos"])
        req = self._aprobada()
        ok, error, codigo = self._orden(req, cotizacion=self.cotizacion)
        self.assertEqual((ok, codigo, error["error"]), (False, 422, "costo_excede_centro"))
        ok, orden, _ = self._orden(
            req, cotizacion=self.cotizacion, nota_sobrecosto="Subio el cobre"
        )
        self.assertTrue(ok, orden)
        control = ControlCostosService.evaluar(orden)
        self.assertEqual(control["controles"][0]["exceso"], Decimal("500.00"))
        ok, orden, _ = OrdenCompraBusinessService.cambiar_estado_orden_compra(
            str(orden.uuid), "PENDIENTE", usuario=self.perfil
        )
        self.assertTrue(ok, orden)

        # El administrador ve el exceso y el motivo al revisar en el Centro de Aprobaciones.
        solicitud = SolicitudAprobacion.objects.get(objeto_uuid=orden.uuid, estado="PENDIENTE")
        alertas = ApprovalTraceService.construir_trazabilidad(solicitud)["alerts"]
        texto = " ".join(a["mensaje"] for a in alertas)
        self.assertIn("exceso", texto)
        self.assertIn("Subio el cobre", texto)

    def test_las_ordenes_del_mismo_centro_se_suman(self):
        self.cotizacion.total_con_impuestos = Decimal("3000")
        self.cotizacion.save(update_fields=["total_con_impuestos"])
        ok, primera, _ = self._orden(self._aprobada(), cotizacion=self.cotizacion)
        self.assertTrue(ok, primera)
        ok, error, _ = self._orden(self._aprobada(), cotizacion=self.cotizacion)
        self.assertEqual((ok, error["error"]), (False, "costo_excede_centro"))
        OrdenCompraBusinessService.cambiar_estado_orden_compra(str(primera.uuid), "ANULADA")
        ok, segunda, _ = self._orden(self._aprobada(), cotizacion=self.cotizacion)
        self.assertTrue(ok, segunda)

    def test_indicadores_antes_de_enviar(self):
        req = self._requisicion()
        datos = RequisicionCompraBusinessService.indicadores_aprobacion(req, "OPERADOR")
        self.assertEqual((datos["tiene_cotizacion"], datos["dentro_del_tope"]), (False, False))
        self.assertEqual(datos["boton"], "Enviar a Aprobación")
        r = self.client.get(
            f"/api/v1/compras/requisiciones/render-offcanvas/detalle/?uuid={req.uuid}"
        )
        self.assertContains(r, "no tiene tope de aprobación automática")
