"""
La solicitud de compra se arma a mano viendo los valores de la cotizacion (equipos, materiales, mano de obra) y
su numero lo da la plantilla que la crea (decision del usuario 2026-11-30).
"""

import html
import re
from datetime import date, timedelta

from apps.compras.models import PlantillaOrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra
from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.core.tipos_suministro import TIPOS_SUMINISTRO
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede
from tests.base import SintelTestCase

API = "/api/v1/compras/requisiciones/"


class RequisicionManualTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        Sede.objects.create(nombre="Sede Req Manual")
        self.cotizacion = Cotizacion.objects.create(
            numero_cotizacion="STS00092026",
            codigo_unico="STS00092026",
            estado=Cotizacion.Estado.APROBADA,
            fecha_vencimiento=date.today() + timedelta(days=30),
            iva_porcentaje="19.00",
        )
        for orden, (tipo, descripcion, cantidad, costo) in enumerate(
            (
                ("PRODUCTO", "Camara domo", "4", "150000.00"),
                ("MATERIAL", "Cable UTP", "100", "1200.50"),
                ("SERVICIO", "Instalacion", "1", "300000.00"),
            ),
            1,
        ):
            self.cotizacion.items.create(
                tipo_item=tipo,
                descripcion=descripcion,
                cantidad=cantidad,
                costo_unitario=costo,
                orden=orden,
            )

    def test_los_valores_se_ven_por_grupo_y_nada_se_copia_solo(self):
        r = self.api_client.get(f"{API}render-valores-cotizacion/?uuid={self.cotizacion.uuid}")
        self.assertEqual(r.status_code, 200, r.content)
        texto = html.unescape(r.content.decode())
        posiciones = [
            texto.index(g)
            for g in ("Equipos (1)", "Materiales (1)", "Mano de obra y servicios (1)")
        ]
        self.assertEqual(posiciones, sorted(posiciones))
        # Costo (lo que se compra) sin formato local en los datos que pasan a la solicitud de compra
        self.assertEqual(
            re.findall(r'data-valor="([^"]+)"', texto), ["150000.00", "1200.50", "300000.00"]
        )
        self.assertEqual(re.findall(r'data-tipo="([^"]+)"', texto), ["BIEN", "BIEN", "SERVICIO"])
        self.assertEqual(
            re.findall(r'data-categoria="([^"]+)"', texto), ["EQUIPOS", "MATERIALES", "MANO_OBRA"]
        )
        self.assertIn("Costo $1.020.050", texto)

        r = self.api_client.get(f"{API}render-offcanvas/crear/?cotizacion={self.cotizacion.uuid}")
        formulario = r.content.decode()
        self.assertIn('id="req-valores-cotizacion"', formulario)
        self.assertNotIn("sincronizar-cotizacion", formulario)
        for codigo, _ in TIPOS_SUMINISTRO:
            self.assertIn(f'<option value="{codigo}">', formulario)
        self.assertEqual(
            self.api_client.get(f"{API}render-valores-cotizacion/?uuid=x").status_code, 400
        )

    def test_el_numero_lo_da_la_plantilla_y_un_intento_rechazado_no_lo_gasta(self):
        datos = datos_numeracion_requisicion(as_uuid=True)
        plantilla = PlantillaOrdenCompra.objects.get(uuid=datos["plantilla"])
        PlantillaOrdenCompra.objects.filter(pk=plantilla.pk).update(
            relleno_ceros=4, sufijo="-2026", consecutivo_actual=7
        )
        plantilla.refresh_from_db()
        esperado = plantilla.formar_numero()
        formulario = self.api_client.get(f"{API}render-offcanvas/crear/").content.decode()
        self.assertIn(f'data-proximo="{esperado}"', formulario)

        cuerpo = {
            **datos,
            "fecha_solicitud": date.today().isoformat(),
            "fecha_necesidad": (date.today() + timedelta(days=7)).isoformat(),
            "tipo": "BIEN",
            "prioridad": "MEDIA",
            "justificacion": "Compra manual",
            "items": [
                {
                    "tipo_item": "BIEN",
                    "descripcion": "Camara domo",
                    "cantidad_solicitada": "2",
                    "valor_unitario_estimado": "150000",
                    "porcentaje_iva": "19",
                }
            ],
        }
        # Rechazada: la cotizacion es de otro cliente (se valida despues de elegir la plantilla)
        ajena = datos_numeracion_requisicion()["cliente"].__class__.objects.create(
            razon_social="Otro", numero_documento="800111222", tipo_documento="NIT"
        )
        Cotizacion.objects.filter(pk=self.cotizacion.pk).update(cliente=ajena)
        r = self.api_client.post(
            API, {**cuerpo, "cotizaciones": [str(self.cotizacion.uuid)]}, format="json"
        )
        self.assertEqual(r.status_code, 400, r.content)
        plantilla.refresh_from_db()
        self.assertEqual(plantilla.consecutivo_actual, 7)
        self.assertFalse(RequisicionCompra.objects.exists())

        r = self.api_client.post(API, cuerpo, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["numero_documento"], esperado)
        plantilla.refresh_from_db()
        self.assertEqual(plantilla.consecutivo_actual, 8)

    def test_al_editar_un_borrador_siguen_a_la_vista_los_valores_de_su_cotizacion(self):
        datos = datos_numeracion_requisicion(as_uuid=True)
        Cotizacion.objects.filter(pk=self.cotizacion.pk).update(cliente=None)
        r = self.api_client.post(
            API,
            {
                **datos,
                "cotizaciones": [str(self.cotizacion.uuid)],
                "fecha_solicitud": date.today().isoformat(),
                "fecha_necesidad": date.today().isoformat(),
                "tipo": "BIEN",
                "justificacion": "Borrador",
                "items": [
                    {
                        "tipo_item": "BIEN",
                        "descripcion": "Camara domo",
                        "cantidad_solicitada": "1",
                        "valor_unitario_estimado": "150000",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        RequisicionCompra.objects.update(estado="BORRADOR")
        r = self.api_client.get(f"{API}render-offcanvas/editar/?uuid={r.json()['uuid']}")
        formulario = r.content.decode()
        self.assertIn(f'data-cotizaciones="{self.cotizacion.uuid} "', formulario)
        self.assertIn('id="req-valores-cotizacion"', formulario)

    def test_editar_sin_enviar_un_dato_del_item_no_lo_borra_y_enviarlo_vacio_si(self):
        item = {
            "tipo_item": "BIEN",
            "descripcion": "Cable UTP",
            "cantidad_solicitada": "1",
            "valor_unitario_estimado": "1200",
        }
        guardado = {
            "categoria_recurso": "MATERIALES",
            "unidad_medida": "ROLLO",
            "observaciones": "Cat 6",
            "item_inventario_uuid": "3f1c2a9e-8b7d-4c1a-9e55-0a1b2c3d4e5f",
        }
        r = self.api_client.post(
            API,
            {
                **datos_numeracion_requisicion(as_uuid=True),
                "fecha_solicitud": date.today().isoformat(),
                "fecha_necesidad": date.today().isoformat(),
                "tipo": "BIEN",
                "justificacion": "Categoria",
                "items": [{**item, **guardado}],
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        RequisicionCompra.objects.update(estado="BORRADOR")
        requisicion = RequisicionCompra.objects.get()
        url = f"{API}{requisicion.uuid}/"
        item["uuid"] = str(requisicion.items.get().uuid)

        cambiado = {
            "categoria_recurso": "EQUIPOS",
            "unidad_medida": "MT",
            "observaciones": "Cat 6A",
            "item_inventario_uuid": "9a0b1c2d-3e4f-4a5b-8c6d-7e8f9a0b1c2d",
        }
        vaciado = {
            "categoria_recurso": "",
            "unidad_medida": "UND",
            "observaciones": "",
            "item_inventario_uuid": None,
        }
        for enviado, esperado in (({}, guardado), (cambiado, cambiado), (vaciado, vaciado)):
            r = self.api_client.patch(url, {"items": [{**item, **enviado}]}, format="json")
            self.assertEqual(r.status_code, 200, r.content)
            fila = requisicion.items.get()
            actual = {campo: getattr(fila, campo) for campo in esperado}
            if actual["item_inventario_uuid"]:
                actual["item_inventario_uuid"] = str(actual["item_inventario_uuid"])
            self.assertEqual(actual, esperado, enviado)
