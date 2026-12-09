"""
Gobernanza de compras: la plantilla (antes solo «Numeración») define el etiquetado y las reglas de
calculo, retenciones y limites que heredan la Solicitud de Compra y la Orden de Compra. Cada documento guarda
una copia de las reglas con las que se creo, y la obligacion que nace en Cuentas por Pagar es el total
menos las retenciones de la plantilla.
"""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.compras.models import OrdenCompra, PlantillaOrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.requisiciones.services.business_service import RequisicionCompraBusinessService
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.compras.services.gobernanza_service import GobernanzaCompra
from apps.compras.services.plantilla_parametros import ReglasCompra, validar_parametros
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from apps.perfil.models import Perfil
from apps.proveedores.models import CuentasPagar, Proveedor
from tests.base import SintelTestCase

PLANTILLAS = "/api/v1/compras/plantillas/"


def _plantilla(tipo, nombre, **extra):
    parametros = extra.pop("parametros", None)
    return PlantillaOrdenCompra.objects.create(
        tipo_documento=tipo,
        nombre=nombre,
        prefijo=extra.pop("prefijo", nombre[:3].upper()),
        rango_desde=1,
        rango_hasta=100000,
        consecutivo_actual=1,
        vigente=True,
        parametros=validar_parametros(parametros),
        **extra,
    )


class ReglasYCalculoTests(SintelTestCase):
    def test_sin_parametros_el_comportamiento_es_el_de_siempre(self):
        reglas = ReglasCompra(None)
        t = GobernanzaCompra.calcular(reglas, Decimal("1000"), Decimal("190"))
        self.assertEqual(t["descuento"], 0)
        self.assertEqual(t["impuestos"], Decimal("190.00"))
        self.assertEqual(t["total"], Decimal("1190.00"))
        self.assertEqual(t["total_a_pagar"], Decimal("1190.00"))

    def test_descuento_retenciones_y_reteiva_sobre_el_iva(self):
        reglas = ReglasCompra(
            {
                "retenciones": {"retefuente_pct": 4, "reteica_pct": 1, "reteiva_pct": 15},
            }
        )
        t = GobernanzaCompra.calcular(
            reglas, Decimal("1000000"), Decimal("190000"), Decimal("100000")
        )
        # base 900.000; el descuento reduce tambien el IVA: 190.000 * 0,9
        self.assertEqual(t["impuestos"], Decimal("171000.00"))
        self.assertEqual(t["total"], Decimal("1071000.00"))
        self.assertEqual(t["retefuente"], Decimal("36000.00"))
        self.assertEqual(t["reteica"], Decimal("9000.00"))
        self.assertEqual(t["reteiva"], Decimal("25650.00"))
        self.assertEqual(t["total_a_pagar"], Decimal("1000350.00"))

    def test_base_minima_de_retefuente(self):
        reglas = ReglasCompra(
            {"retenciones": {"retefuente_pct": 4, "retefuente_base_minima": 2000000}}
        )
        t = GobernanzaCompra.calcular(reglas, Decimal("1000000"), Decimal("0"))
        self.assertEqual(t["retefuente"], 0)

    def test_descuento_por_defecto_permitido_y_tope(self):
        con_defecto = ReglasCompra({"calculo": {"descuento_defecto_pct": 10}})
        self.assertEqual(
            GobernanzaCompra.calcular(con_defecto, Decimal("1000"), Decimal("0"))["descuento"],
            Decimal("100.00"),
        )
        with self.assertRaises(ValidationError):
            GobernanzaCompra.calcular(
                ReglasCompra({"calculo": {"descuento_permitido": False}}),
                Decimal("1000"),
                Decimal("0"),
                Decimal("1"),
            )
        with self.assertRaises(ValidationError):
            GobernanzaCompra.calcular(
                ReglasCompra({"calculo": {"descuento_max_pct": 5}}),
                Decimal("1000"),
                Decimal("0"),
                Decimal("60"),
            )

    def test_iva_por_defecto_y_no_permitido(self):
        reglas = ReglasCompra({"calculo": {"iva_defecto_pct": 19}})
        items = GobernanzaCompra.aplicar_iva_defecto(reglas, [{"a": 1}, {"porcentaje_iva": 0}])
        self.assertEqual([i["porcentaje_iva"] for i in items], [Decimal("19"), 0])
        sin_iva = ReglasCompra({"calculo": {"iva_permitido": False}})
        with self.assertRaises(ValidationError):
            GobernanzaCompra.aplicar_iva_defecto(sin_iva, [{"porcentaje_iva": 19}])

    def test_parametros_invalidos_con_su_ruta(self):
        with self.assertRaises(ValidationError) as ctx:
            validar_parametros({"retenciones": {"retefuente_pct": 150, "inventado": 1}})
        detalle = ctx.exception.detail["parametros"]
        self.assertIn("retenciones.retefuente_pct", detalle)
        self.assertIn("retenciones.inventado", detalle)

    def test_numeracion_con_sufijo_y_relleno(self):
        p = _plantilla("ORDEN_COMPRA", "Numerada", prefijo="OC", sufijo="-26", relleno_ceros=5)
        self.assertEqual(p.formar_numero(), "OC-00001-26")
        p.sufijo, p.relleno_ceros = "", 0
        self.assertEqual(p.formar_numero(), "OC-1")


class DocumentosGobernadosTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        self.sede = Sede.objects.create(nombre="Sede Gobernanza")
        self.solicitante = Perfil.objects.get_or_create(
            user=self.user, defaults={"cargo": "Comprador"}
        )[0]
        self.proveedor = Proveedor.objects.create(
            razon_social="Proveedor Gobernanza",
            tipo_documento="NIT",
            numero_documento="900123123",
            activo=True,
            plazo_pago_dias=30,
        )
        self.plantilla_oc = _plantilla(
            "ORDEN_COMPRA",
            "Gobernada OC",
            prefijo="GOC",
            parametros={
                "calculo": {"iva_defecto_pct": 19},
                "retenciones": {"retefuente_pct": 4, "reteiva_pct": 15},
            },
        )
        # La solicitud de compra se estima con el mismo IVA que la orden (si no, el control presupuestal
        # rechaza una orden con IVA contra una solicitud de compra sin IVA).
        self.plantilla_req = _plantilla(
            "REQUISICION",
            "Gobernada REQ",
            prefijo="GRQ",
            parametros={"calculo": {"iva_defecto_pct": 19}},
        )
        self.n = 0

    def _requisicion(self, **datos):
        self.n += 1
        cot = Cotizacion.objects.create(
            numero_cotizacion=f"COT-GOB-{self.n}", fecha_vencimiento=date.today()
        )
        data = {
            "fecha_necesidad": date.today(),
            "tipo": "BIEN",
            "prioridad": "MEDIA",
            "justificacion": "Gobernanza",
            "observaciones": "",
            "proyecto": None,
            "responsable_aprobacion": None,
            "cotizaciones": [cot],
            **{**datos_numeracion_requisicion(), "plantilla": self.plantilla_req},
            **datos,
        }
        items = [
            {
                "tipo_item": "BIEN",
                "descripcion": "Item",
                "cantidad_solicitada": "10",
                "valor_unitario_estimado": "1000",
                "unidad_medida": "UND",
            }
        ]
        return RequisicionCompraBusinessService.crear_requisicion(
            data, items, self.sede, self.solicitante
        )

    def _requisicion_aprobada(self):
        ok, req, _ = self._requisicion()
        self.assertTrue(ok, req)
        RequisicionCompraBusinessService.enviar_a_aprobacion(str(req.uuid))
        ok, req, _ = RequisicionCompraBusinessService.aprobar_requisicion(str(req.uuid))
        self.assertTrue(ok, req)
        return req

    def _orden(self, req, plantilla=None, **extra):
        data = {
            "plantilla": str((plantilla or self.plantilla_oc).uuid),
            "proveedor": str(self.proveedor.uuid),
            "fecha": date.today(),
            "requisiciones": [str(req.uuid)],
            **extra,
        }
        items = [
            {
                "descripcion": "Item",
                "cantidad": "10",
                "valor_unitario": "1000",
                "requisicion_item_uuid": req.items.first().uuid,
            }
        ]
        return OrdenCompraBusinessService.crear_orden_compra(data, items, self.sede)

    # --- plantilla obligatoria y valida ---------------------------------------------------

    def test_requisicion_sin_plantilla_no_se_crea(self):
        datos = datos_numeracion_requisicion()
        datos.pop("plantilla")
        ok, resultado, codigo = self._requisicion(plantilla=None)
        self.assertFalse(ok)
        self.assertEqual(codigo, 422)
        self.assertEqual(resultado["error"], "plantilla_requerida")
        self.assertEqual(RequisicionCompra.objects.count(), 0)

    def test_orden_sin_plantilla_no_se_crea(self):
        req = self._requisicion_aprobada()
        ok, resultado, _ = OrdenCompraBusinessService.crear_orden_compra(
            {
                "proveedor": str(self.proveedor.uuid),
                "fecha": date.today(),
                "requisiciones": [str(req.uuid)],
            },
            [{"descripcion": "x", "cantidad": "1", "valor_unitario": "1"}],
            self.sede,
        )
        self.assertFalse(ok)
        self.assertEqual(OrdenCompra.objects.count(), 0)

    def test_plantilla_inactiva_o_de_otro_tipo_se_rechaza(self):
        req = self._requisicion_aprobada()
        PlantillaOrdenCompra.objects.filter(pk=self.plantilla_oc.pk).update(vigente=False)
        ok, _, _ = self._orden(req)
        self.assertFalse(ok)
        PlantillaOrdenCompra.objects.filter(pk=self.plantilla_oc.pk).update(vigente=True)
        ok, _, _ = self._orden(req, plantilla=datos_numeracion_requisicion()["plantilla"])
        self.assertFalse(ok)

    # --- herencia de calculos --------------------------------------------------------------

    def test_la_orden_hereda_iva_y_retenciones_de_su_plantilla(self):
        req = self._requisicion_aprobada()
        ok, orden, codigo = self._orden(req)
        self.assertTrue(ok, orden)
        self.assertEqual(codigo, 201)
        # 10 x 1.000 = 10.000; IVA 19 % por defecto; ReteFuente 4 % de la base; ReteIVA 15 % del IVA
        self.assertEqual(orden.subtotal, Decimal("10000.00"))
        self.assertEqual(orden.impuestos, Decimal("1900.00"))
        self.assertEqual(orden.total, Decimal("11900.00"))
        self.assertEqual(orden.retefuente, Decimal("400.00"))
        self.assertEqual(orden.reteiva, Decimal("285.00"))
        self.assertEqual(orden.total_a_pagar, Decimal("11215.00"))
        self.assertEqual(orden.plantilla_snapshot["nombre"], "Gobernada OC")
        self.assertEqual(orden.items.first().porcentaje_iva, Decimal("19.00"))

    def test_descuento_de_la_orden_y_su_limite(self):
        req = self._requisicion_aprobada()
        ok, orden, _ = self._orden(req, descuento="1000")
        self.assertTrue(ok, orden)
        self.assertEqual(orden.descuento, Decimal("1000.00"))
        self.assertEqual(orden.total, Decimal("10710.00"))  # base 9.000 + IVA 1.710
        p = _plantilla(
            "ORDEN_COMPRA", "Sin descuento", parametros={"calculo": {"descuento_permitido": False}}
        )
        req2 = self._requisicion_aprobada()
        ok, _, _ = self._orden(req2, plantilla=p, descuento="1")
        self.assertFalse(ok)

    def test_reglas_de_la_plantilla_total_maximo_y_proyecto(self):
        p = _plantilla("ORDEN_COMPRA", "Con tope", parametros={"reglas": {"monto_maximo": 5000}})
        req = self._requisicion_aprobada()
        ok, _, _ = self._orden(req, plantilla=p)
        self.assertFalse(ok)
        self.assertEqual(OrdenCompra.objects.count(), 0)
        q = _plantilla(
            "ORDEN_COMPRA", "Con proyecto", parametros={"reglas": {"proyecto_obligatorio": True}}
        )
        ok, _, _ = self._orden(req, plantilla=q)
        self.assertFalse(ok)

    def test_la_requisicion_hereda_plantilla_y_reglas(self):
        p = _plantilla(
            "REQUISICION",
            "Req gobernada",
            parametros={"calculo": {"iva_defecto_pct": 19}, "retenciones": {"retefuente_pct": 4}},
        )
        ok, req, _ = self._requisicion(plantilla=p)
        self.assertTrue(ok, req)
        self.assertEqual(req.subtotal_estimado, Decimal("10000.00"))
        self.assertEqual(req.impuestos_estimados, Decimal("1900.00"))
        self.assertEqual(req.total_estimado, Decimal("11900.00"))
        self.assertEqual(req.retenciones_estimadas, Decimal("400.00"))
        self.assertEqual(req.plantilla_snapshot["nombre"], "Req gobernada")

    def test_requisicion_exige_justificacion_si_la_plantilla_lo_pide(self):
        p = _plantilla(
            "REQUISICION", "Req justif", parametros={"reglas": {"justificacion_obligatoria": True}}
        )
        ok, resultado, _ = self._requisicion(plantilla=p, justificacion="")
        self.assertFalse(ok)
        self.assertEqual(RequisicionCompra.objects.count(), 0)

    # --- aprobacion automatica por tope (el total de la solicitud de compra de prueba es 10.000) ------

    def _estado_al_enviar(self, rol, tope, nombre):
        from django.contrib.auth import get_user_model

        usuario = get_user_model().objects.create_user(
            email=f"{nombre}@sintel.co", password="x-Clave-123", rol=rol
        )
        perfil, _ = Perfil.objects.get_or_create(user=usuario)
        p = _plantilla(
            "REQUISICION",
            f"Req {nombre}",
            prefijo=nombre.upper(),
            parametros={"reglas": {"tope_aprobacion_automatica": tope}},
        )
        ok, req, _ = self._requisicion(plantilla=p)
        self.assertTrue(ok, req)
        return RequisicionCompraBusinessService.aplicar_politica_de_aprobacion(req, perfil).estado

    def test_operador_dentro_del_tope_se_aprueba_sola(self):
        self.assertEqual(self._estado_al_enviar("OPERADOR", 10000, "tp1"), "APROBADA")

    def test_operador_sobre_el_tope_o_sin_tope_espera_al_admin(self):
        self.assertEqual(self._estado_al_enviar("OPERADOR", 9999, "tp2"), "PENDIENTE_APROBACION")
        self.assertEqual(self._estado_al_enviar("OPERADOR", 0, "tp3"), "PENDIENTE_APROBACION")

    def test_admin_se_aprueba_aunque_supere_el_tope(self):
        self.assertEqual(self._estado_al_enviar("ADMIN", 1, "tp4"), "APROBADA")

    # --- copia historica y edicion ---------------------------------------------------------

    def test_editar_la_plantilla_no_cambia_ordenes_ya_creadas(self):
        req = self._requisicion_aprobada()
        ok, orden, _ = self._orden(req)
        self.assertTrue(ok)
        PlantillaOrdenCompra.objects.filter(pk=self.plantilla_oc.pk).update(
            parametros=validar_parametros({"retenciones": {"retefuente_pct": 11}})
        )
        orden.refresh_from_db()
        self.assertEqual(orden.plantilla_snapshot["parametros"]["retenciones"]["retefuente_pct"], 4)
        from apps.compras.services.crud_service import OrdenCompraCRUDService

        OrdenCompraCRUDService.actualizar_orden(
            orden,
            {"observaciones": "cambio"},
            [
                {
                    "descripcion": "Item",
                    "cantidad": "20",
                    "valor_unitario": "1000",
                    "requisicion_item_uuid": req.items.first().uuid,
                }
            ],
        )
        orden.refresh_from_db()
        self.assertEqual(orden.subtotal, Decimal("20000.00"))
        self.assertEqual(orden.retefuente, Decimal("800.00"))  # sigue al 4 % con el que nacio
        self.assertEqual(orden.total_a_pagar, Decimal("22430.00"))

    def test_la_plantilla_no_se_reemplaza_al_editar(self):
        req = self._requisicion_aprobada()
        ok, orden, _ = self._orden(req)
        otra = _plantilla("ORDEN_COMPRA", "Otra")
        from apps.compras.services.crud_service import OrdenCompraCRUDService

        OrdenCompraCRUDService.actualizar_orden(orden, {"plantilla": otra, "observaciones": "x"})
        orden.refresh_from_db()
        self.assertEqual(orden.plantilla_id, self.plantilla_oc.id)

    # --- ciclo posterior -------------------------------------------------------------------

    def test_la_cuenta_por_pagar_nace_por_el_total_a_pagar(self):
        req = self._requisicion_aprobada()
        ok, orden, _ = self._orden(req)
        self.assertTrue(ok)
        ok, _, _ = OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(str(orden.uuid))
        self.assertTrue(ok)
        cxp = CuentasPagar.objects.get(orden_compra_uuid=orden.uuid)
        self.assertEqual(cxp.valor_total, Decimal("11215.00"))


@pytest.mark.django_db
class TestPlantillasApi:
    def test_esquema_y_creacion_con_parametros(self, api_admin):
        r = api_admin.get(f"{PLANTILLAS}esquema/")
        assert r.status_code == 200
        assert {s["seccion"] for s in r.json()["esquema"]} == {"calculo", "retenciones", "reglas"}
        r = api_admin.post(
            PLANTILLAS,
            {
                "tipo_documento": "ORDEN_COMPRA",
                "nombre": "API OC",
                "prefijo": "API",
                "rango_desde": 1,
                "rango_hasta": 100,
                "sufijo": "-A",
                "relleno_ceros": 3,
                "parametros": {"retenciones": {"retefuente_pct": 3.5}},
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        assert r.json()["parametros"]["retenciones"]["retefuente_pct"] == 3.5
        assert r.json()["numero_ejemplo"] == "API-001-A"

    def test_parametros_invalidos_se_rechazan(self, api_admin):
        r = api_admin.post(
            PLANTILLAS,
            {
                "nombre": "Mala",
                "rango_desde": 1,
                "rango_hasta": 10,
                "parametros": {"retenciones": {"reteica_pct": 500}},
            },
            format="json",
        )
        assert r.status_code in (400, 422)

    def test_una_sola_plantilla_por_defecto_por_tipo(self, api_admin):
        a = _plantilla("ORDEN_COMPRA", "PorDef A")
        b = _plantilla("ORDEN_COMPRA", "PorDef B")
        for p in (a, b):
            r = api_admin.post(f"{PLANTILLAS}{p.uuid}/por-defecto/")
            assert r.status_code == 200, r.content
        a.refresh_from_db()
        b.refresh_from_db()
        assert not a.por_defecto
        assert b.por_defecto

    def test_operador_y_visor_no_escriben_plantillas(self, api_operador, api_visor):
        p = _plantilla("ORDEN_COMPRA", "Solo lectura")
        for cliente in (api_operador, api_visor):
            assert cliente.post(f"{PLANTILLAS}{p.uuid}/por-defecto/").status_code == 403


@pytest.mark.django_db
class TestFormulariosMuestranLaGobernanza:
    """Los formularios HTMX traen la plantilla por defecto, sus reglas y el campo de descuento."""

    def test_formularios_de_orden_requisicion_y_plantilla(self, api_admin):
        oc = _plantilla("ORDEN_COMPRA", "Form OC", prefijo="FOC", parametros={"calculo": {"iva_defecto_pct": 19}})
        PlantillaOrdenCompra.objects.filter(pk=oc.pk).update(por_defecto=True)
        _plantilla("REQUISICION", "Form REQ", prefijo="FRQ")

        html = api_admin.get("/api/v1/compras/render-offcanvas/crear/").content.decode()
        assert 'data-por-defecto="1"' in html
        assert "data-reglas=" in html and "iva_defecto_pct" in html
        assert 'id="compra-descuento"' in html and 'id="plantilla-reglas"' in html

        html = api_admin.get("/api/v1/compras/requisiciones/render-offcanvas/crear/").content.decode()
        assert 'id="req-descuento"' in html and 'id="req-plantilla-reglas"' in html
        assert "data-reglas=" in html

        html = api_admin.get(f"/api/v1/compras/plantillas/render-offcanvas/editar/?uuid={oc.uuid}").content.decode()
        assert 'id="plt-gobernanza"' in html and 'id="plt-parametros-data"' in html
        assert 'id="plt-sufijo"' in html
