"""Categorias permitidas y tolerancia frente a la cotizacion en la aprobacion automatica (2026-12-08)."""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from apps.compras.models import PlantillaOrdenCompra
from apps.compras.requisiciones.models import RequisicionCotizacion
from apps.compras.requisiciones.services.business_service import RequisicionCompraBusinessService
from apps.compras.services.plantilla_parametros import validar_parametros
from apps.compras.tests import test_origen_y_soporte_proveedor as base


class ReglasAprobacionRequisicionTests(base.OrigenYSoporteProveedorTests):
    # No repetir las pruebas heredadas.
    test_sin_origen_no_se_crea_y_con_cotizacion_si = None
    test_pdf_y_costo_real_no_cambian_el_total = None
    test_costo_real_por_linea = None
    test_la_plantilla_puede_exigir_cotizacion_salvo_al_admin = None

    def setUp(self):
        super().setUp()
        self.user.rol = "OPERADOR"
        self.user.save()

    def _con_reglas(self, prefijo, **reglas):
        plantilla = PlantillaOrdenCompra.objects.create(
            tipo_documento="REQUISICION",
            nombre=prefijo,
            prefijo=prefijo,
            rango_desde=1,
            rango_hasta=100,
            vigente=True,
            parametros=validar_parametros(
                {"reglas": {"tope_aprobacion_automatica": 10000, **reglas}}
            ),
        )
        # La solicitud de compra de prueba cuesta 2.000 y su linea no declara categoria.
        return self._requisicion(plantilla=plantilla)

    def _enviar(self, req):
        ok, req, _ = RequisicionCompraBusinessService.enviar_a_aprobacion(
            str(req.uuid), self.perfil
        )
        self.assertTrue(ok, req)
        return req

    def _vincular(self, req, valor):
        self.cotizacion.total_con_impuestos = Decimal(valor)
        self.cotizacion.save(update_fields=["total_con_impuestos"])
        RequisicionCotizacion.objects.create(requisicion=req, cotizacion=self.cotizacion)

    def test_categoria_no_permitida_queda_pendiente(self):
        req = self._con_reglas("CATA", categorias_permitidas=["MATERIALES"])
        datos = RequisicionCompraBusinessService.indicadores_aprobacion(req, "OPERADOR")
        self.assertIn("sin categoría", datos["incumplimientos"][0])
        self.assertEqual(datos["boton"], "Enviar a aprobación de gerencia")
        self.assertEqual(self._enviar(req).estado, "PENDIENTE_APROBACION")

        req = self._con_reglas("CATB", categorias_permitidas=["MATERIALES"])
        req.items.update(categoria_recurso="MATERIALES")
        self.assertEqual(self._enviar(req).estado, "APROBADA")

    def test_tolerancia_frente_a_la_cotizacion(self):
        control = {"controlar_valor_cotizacion": True, "tolerancia_sobrecosto_pct": 10}
        sin_cotizacion = self._con_reglas("TOLA", **control)
        self.assertEqual(self._enviar(sin_cotizacion).estado, "PENDIENTE_APROBACION")

        excede = self._con_reglas("TOLB", **control)
        self._vincular(excede, "1800")  # tolera hasta 1.980
        self.assertEqual(self._enviar(excede).estado, "PENDIENTE_APROBACION")

        dentro = self._con_reglas("TOLC", **control)
        self._vincular(dentro, "1900")  # tolera hasta 2.090
        self.assertEqual(self._enviar(dentro).estado, "APROBADA")

    def test_asociar_varias_es_todo_o_nada(self):
        self.user.rol = "ADMIN"
        self.user.save()
        req = self._requisicion()
        url = f"/api/v1/compras/requisiciones/{req.uuid}/asociar-cotizaciones/"
        inexistente = "00000000-0000-0000-0000-000000000000"
        datos = {"cotizaciones": [str(self.cotizacion.uuid), inexistente]}
        r = self.api_client.post(url, datos, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(req.cotizaciones_vinculadas.exists())
        r = self.api_client.post(url, {"cotizaciones": [str(self.cotizacion.uuid)]}, format="json")
        self.assertEqual((r.status_code, r.data["vinculadas"]), (201, 1), r.content)

        ok, orden, _ = self._orden(self._aprobada(), cotizacion=self.cotizacion)
        self.assertTrue(ok, orden)
        otra, tercera = self._aprobada(), self._requisicion()
        url = f"/api/v1/compras/{orden.uuid}/asociar-requisiciones/"
        datos = {"requisiciones": [str(otra.uuid), str(tercera.uuid)]}
        r = self.api_client.post(url, datos, format="json")
        self.assertEqual(r.status_code, 422, r.content)
        self.assertEqual(orden.requisiciones_vinculadas.count(), 1)
        r = self.api_client.post(url, {"requisiciones": [str(otra.uuid)]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(orden.requisiciones_vinculadas.count(), 2)

    def test_orden_desde_requisicion_sigue_la_politica_de_aprobacion(self):
        self.user.rol = "ADMIN"
        self.user.save()
        req = self._aprobada()
        self._vincular(req, "5000")
        cuerpo = {
            "orden": {
                "plantilla": str(self.plantilla.uuid),
                "proveedor": str(self.proveedor.uuid),
                "fecha": req.fecha_necesidad.isoformat(),
            },
            "items": [{"requisicion_item_uuid": str(req.items.get().uuid), "cantidad": "2"}],
        }
        url = f"/api/v1/compras/requisiciones/{req.uuid}/crear-orden/"
        r = self.api_client.post(url, cuerpo, format="json")
        self.assertEqual((r.status_code, r.data["estado"]), (201, "APROBADA"), r.content)

    def test_categoria_desconocida_se_rechaza(self):
        with self.assertRaises(ValidationError):
            validar_parametros({"reglas": {"categorias_permitidas": ["MIXTO"]}})
