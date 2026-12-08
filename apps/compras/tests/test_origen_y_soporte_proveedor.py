"""Reglas del 2026-12-08: origen obligatorio de la orden, PDF/costo real del proveedor y cotizacion por plantilla."""

from datetime import date, timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.requisiciones.services.business_service import RequisicionCompraBusinessService
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.compras.services.plantilla_parametros import validar_parametros
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.core.eliminacion import eliminar_en_cascada
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor
from tests.base import SintelTestCase

ORDENES = "/api/v1/compras/"


class OrigenYSoporteProveedorTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Origen")
        self.perfil = Perfil.objects.get_or_create(user=self.user)[0]
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor Origen", tipo_documento="NIT", numero_documento="900700999"
        )
        self.plantilla = PlantillaOrdenCompra.objects.create(
            nombre="OC Origen", prefijo="OCOR", rango_desde=1, rango_hasta=100, vigente=True
        )
        self.cotizacion = Cotizacion.objects.create(
            numero_cotizacion="COT-ORIGEN-1", fecha_vencimiento=date.today()
        )

    def _requisicion(self, **extra):
        data = {
            "fecha_necesidad": date.today() + timedelta(days=5),
            "tipo": "BIEN",
            "prioridad": "MEDIA",
            "justificacion": "Origen",
            "observaciones": "",
            "proyecto": None,
            "responsable_aprobacion": None,
            **datos_numeracion_requisicion(),
            **extra,
        }
        items = [
            {
                "tipo_item": "BIEN",
                "descripcion": "Item",
                "cantidad_solicitada": "2",
                "valor_unitario_estimado": "1000",
                "porcentaje_iva": "0",
                "unidad_medida": "UND",
            }
        ]
        ok, req, _ = RequisicionCompraBusinessService.crear_requisicion(
            data, items, self.sede, self.perfil
        )
        self.assertTrue(ok, req)
        return req

    def _aprobada(self):
        req = self._requisicion()
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        ok, req, _ = RequisicionCompraBusinessService.aprobar_requisicion(str(req.uuid))
        self.assertTrue(ok, req)
        return req

    def _orden(self, req, **extra):
        data = {
            "plantilla": self.plantilla,
            "proveedor": self.proveedor,
            "fecha": date.today(),
            "requisiciones": [req],
            **extra,
        }
        items = [{"descripcion": "Item", "cantidad": "2", "valor_unitario": "1000"}]
        return OrdenCompraBusinessService.crear_orden_compra(data, items, self.sede)

    def test_sin_origen_no_se_crea_y_con_cotizacion_si(self):
        req = self._aprobada()
        ok, error, codigo = self._orden(req)
        self.assertEqual((ok, codigo, error["error"]), (False, 422, "origen_requerido"))
        self.assertFalse(OrdenCompra.objects.exists())
        ok, orden, _ = self._orden(req, cotizacion=self.cotizacion)
        self.assertTrue(ok, orden)
        self.assertEqual(orden.cotizacion, self.cotizacion)

    def test_pdf_y_costo_real_no_cambian_el_total(self):
        ok, orden, _ = self._orden(self._aprobada(), cotizacion=self.cotizacion)
        self.assertTrue(ok, orden)
        url = f"{ORDENES}{orden.uuid}/cotizacion-proveedor/"

        falso = SimpleUploadedFile("x.pdf", b"no soy un pdf")
        r = self.api_client.post(url, {"archivo": falso}, format="multipart")
        self.assertEqual(r.status_code, 422, r.content)

        pdf = SimpleUploadedFile("c.pdf", b"%PDF-1.4 prueba")
        r = self.api_client.post(
            url, {"archivo": pdf, "costo_real": "2500", "observacion": "flete"}, format="multipart"
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.data["tiene_cotizacion_proveedor"])
        self.assertEqual(Decimal(r.data["diferencia_costo_proveedor"]), Decimal("500"))
        orden.refresh_from_db()
        self.assertEqual(orden.total, Decimal("2000.00"))
        self.assertEqual(b"".join(self.api_client.get(url).streaming_content), b"%PDF-1.4 prueba")

        orden.refresh_from_db()
        almacen, nombre = (
            orden.cotizacion_proveedor_pdf.storage,
            orden.cotizacion_proveedor_pdf.name,
        )
        with self.captureOnCommitCallbacks(execute=True):
            eliminar_en_cascada(orden)
        self.assertFalse(almacen.exists(nombre))

    def test_la_plantilla_puede_exigir_cotizacion_salvo_al_admin(self):
        plantilla = PlantillaOrdenCompra.objects.create(
            tipo_documento="REQUISICION",
            nombre="Exige cotizacion",
            prefijo="EXC",
            rango_desde=1,
            rango_hasta=100,
            vigente=True,
            parametros=validar_parametros({"reglas": {"cotizacion_obligatoria": True}}),
        )
        req = self._requisicion(plantilla=plantilla)
        ok, error, _ = RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        self.assertEqual((ok, error["error"]), (False, "cotizacion_requerida"))
        self.user.rol = "ADMIN"
        self.user.save()
        req = RequisicionCompraBusinessService.aplicar_politica_de_aprobacion(req, self.perfil)
        self.assertEqual(req.estado, "APROBADA")

    def test_costo_real_por_linea(self):
        ok, orden, _ = self._orden(self._aprobada(), cotizacion=self.cotizacion)
        self.assertTrue(ok, orden)
        linea = orden.items.get()
        url = f"{ORDENES}{orden.uuid}/cotizacion-proveedor/"
        datos = {"costos[0]item_uuid": str(linea.uuid), "costos[0]costo_unitario": "1200"}
        r = self.api_client.post(url, datos, format="multipart")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["items"][0]["costo_real_unitario"], "1200.00")
        orden.refresh_from_db()
        self.assertEqual(orden.total, Decimal("2000.00"))
        r = self.client.get(f"{ORDENES}render-offcanvas/detalle/?uuid={orden.uuid}")
        self.assertContains(r, "1 de 1 líneas con costo")

        ajena = {**datos, "costos[0]item_uuid": "00000000-0000-0000-0000-000000000000"}
        r = self.api_client.post(url, ajena, format="multipart")
        self.assertEqual(r.status_code, 422, r.content)
        datos["costos[0]costo_unitario"] = ""
        r = self.api_client.post(url, datos, format="multipart")
        self.assertIsNone(r.data["items"][0]["costo_real_unitario"], r.content)
