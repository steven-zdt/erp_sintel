"""Bandeja de revision manual (PLAN_ACCION_PARSEO Fases 3-4): fecha ausente/invalida -> retenida, nunca inventada."""

from apps.facturas.models import Factura, FacturaRevisionManual, MailIngestionCandidate
from apps.facturas.services.business_service import FacturaBusinessService
from apps.facturas.services.mail_ingestion_service import evaluar_xml
from apps.facturas.tests.test_parsers_ubl_equivalencia import factura as xml_factura
from tests.base import APITestCase

URL = "/api/v1/facturas/revision-manual/"


class RevisionManualTests(APITestCase):
    def _xml(self, **kw):
        # receptor = la empresa del test, para que la factura sea de COMPRA valida
        return xml_factura(**kw).decode().replace("901123299", self.empresa.nit)

    def _rev(self, xml=None):
        xml = xml or self._xml(fecha="")
        r, code = FacturaBusinessService.guardar_desde_dto(
            {
                "document_type": "invoice.ubl21",
                "tipo": "FE",
                "numero": "SETT1001",
                "emisor": {"nit": "900111222", "razon_social": "Proveedor SA"},
                "receptor": {"nit": self.empresa.nit, "razon_social": "X"},
                "identificadores": {"cufe": "a1b2c3d4" * 12},
                "totales": {"subtotal": "100", "impuestos": "19", "total": "119", "moneda": "COP"},
                "items": [],
            },
            xml_text=xml,
        )
        self.assertEqual(code, 422, r)
        return FacturaRevisionManual.objects.get(
            sha256=__import__("hashlib").sha256(xml.encode()).hexdigest()
        )

    def test_sin_fecha_queda_en_la_bandeja_y_no_hay_factura(self):
        rev = self._rev()
        self.assertEqual(rev.estado, "PENDIENTE")
        self.assertEqual(rev.motivo, "fecha_emision_ausente")
        self.assertFalse(Factura.objects.filter(numero="SETT1001").exists())
        # reintentar el mismo XML no duplica: suma un intento
        self._rev()
        self.assertEqual(FacturaRevisionManual.objects.count(), 1)
        rev.refresh_from_db()
        self.assertEqual(rev.intentos, 2)

    def test_correccion_exige_soporte_y_libera_sin_duplicar(self):
        rev = self._rev()
        base = f"{URL}{rev.uuid}/corregir/"
        r = self.api_client.post(
            base,
            {
                "fecha_emision": "2026-03-10",
                "fuente_soporte": "OTRO",
                "referencia_soporte": "corto",
                "motivo": "x",
            },
            format="json",
        )
        self.assertEqual(r.status_code, 422, r.content)
        self.assertFalse(Factura.objects.filter(numero="SETT1001").exists())
        futura = self.api_client.post(
            base,
            {
                "fecha_emision": "2999-01-01",
                "fuente_soporte": "OTRO",
                "referencia_soporte": "PDF recibido del proveedor",
                "motivo": "Fecha tomada de la representacion grafica",
            },
            format="json",
        )
        self.assertEqual(futura.status_code, 422)
        ok = self.api_client.post(
            base,
            {
                "fecha_emision": "2025-12-31",
                "fuente_soporte": "REPRESENTACION_GRAFICA",
                "referencia_soporte": "PDF SETT1001 pagina 1, recuadro Fecha de emision",
                "motivo": "El XML llego sin IssueDate; fecha tomada del PDF",
            },
            format="json",
        )
        self.assertIn(ok.status_code, (200, 201), ok.content)
        f = Factura.objects.get(numero="SETT1001")
        self.assertEqual(
            f.fecha_emision.astimezone(f.fecha_emision.tzinfo).date().isoformat()[:4], "2025"
        )
        rev.refresh_from_db()
        self.assertEqual(
            (rev.estado, rev.factura_id, rev.fuente_soporte),
            ("CORREGIDA", f.id, "REPRESENTACION_GRAFICA"),
        )
        self.assertEqual(rev.valor_extraido, "")  # el valor extraido original se conserva
        acciones = [h["accion"] for h in rev.historial]
        self.assertEqual(acciones[0], "REGISTRADA")
        self.assertEqual(acciones[-1], "CORREGIDA")
        # no se puede corregir dos veces ni duplica la factura
        again = self.api_client.post(
            base,
            {
                "fecha_emision": "2025-12-30",
                "fuente_soporte": "OTRO",
                "referencia_soporte": "otra referencia larga",
                "motivo": "intento repetido de correccion",
            },
            format="json",
        )
        self.assertEqual(again.status_code, 409)
        self.assertEqual(Factura.objects.filter(numero="SETT1001").count(), 1)

    def test_listado_xml_descartar_y_permisos(self):
        rev = self._rev()
        lista = self.api_client.get(URL + "?estado=PENDIENTE").json()
        filas = lista["results"] if isinstance(lista, dict) else lista
        self.assertEqual(len(filas), 1)
        self.assertNotIn("xml_text", filas[0])
        self.assertEqual(self.api_client.get(URL + "resumen/").json()["pendientes"], 1)
        xml = self.api_client.get(f"{URL}{rev.uuid}/xml/").json()["xml_text"]
        self.assertIn("SETT1001", xml)
        corto = self.api_client.post(f"{URL}{rev.uuid}/descartar/", {"motivo": "x"}, format="json")
        self.assertEqual(corto.status_code, 422)
        d = self.api_client.post(
            f"{URL}{rev.uuid}/descartar/",
            {"motivo": "Documento duplicado enviado por error"},
            format="json",
        )
        self.assertEqual(d.status_code, 200, d.content)
        self.assertFalse(Factura.objects.filter(numero="SETT1001").exists())

    def test_candidato_de_correo_sin_fecha_no_es_ready(self):
        campos = evaluar_xml(
            {"xml_text": self._xml(fecha=""), "source_filename": "a.xml"},
            empresa_nit=self.empresa.nit,
            sha256="s" * 64,
        )
        self.assertEqual(campos["status"], MailIngestionCandidate.Status.REQUIRES_REVIEW)
        self.assertTrue(campos["validation_message"].startswith("fecha_emision_ausente:"))
        con_fecha = evaluar_xml(
            {"xml_text": self._xml(), "source_filename": "b.xml"},
            empresa_nit=self.empresa.nit,
            sha256="t" * 64,
        )
        self.assertEqual(con_fecha["status"], MailIngestionCandidate.Status.READY)
