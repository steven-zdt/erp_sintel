"""
Rediseño UI del modulo de Empleados (rediseño_app_empleados.txt, 2026-10-29).

Cubre lo que se agrego al ciclo de vida del colaborador:
- Fase B: verificacion en tiempo real de documento duplicado.
- Fase C: estado de revision de cada nomina (Borrador -> Pendiente Admin -> Devuelta con
  motivo -> Aprobada -> Pagada), visible en la tabla del periodo y en el detalle, y bloqueo de
  edicion de la nomina aprobada o pagada.
- Resoluciones DIAN: aviso de vencimiento / consecutivos por agotarse.
- Fase D: el extractor contable de nomina solo toma nominas aprobadas.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status

from apps.approvals.models import SolicitudAprobacion
from apps.approvals.services.business_service import ApprovalBusinessService
from apps.contabilidad.integracion.extractores.nomina import ExtractorNomina
from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina, ResolucionDIAN
from apps.empleados.services.resolucion_alertas import alerta_resolucion
from apps.empleados.services.selectors import DevengoSelector
from tests.base import APITestCase

URL_EMPLEADOS = "/api/v1/empleados/"
URL_PERIODOS = "/api/v1/empleados/periodos-nomina/"
URL_DEVENGOS = "/api/v1/empleados/devengos/"
URL_RESOLUCIONES = "/api/v1/empleados/resoluciones-dian/"


def _resolucion(**kwargs):
    datos = {
        "numero_resolucion": "18760000099",
        "prefijo": "NE",
        "rango_desde": 1,
        "rango_hasta": 1000,
        "fecha_resolucion": datetime.date(2024, 1, 1),
        "fecha_inicio": datetime.date(2024, 1, 1),
        "fecha_fin": datetime.date(2030, 12, 31),
        "vigente": True,
    }
    datos.update(kwargs)
    return ResolucionDIAN.objects.create(**datos)


def _empleado_con_contrato(doc, nombre="Rediseno"):
    empleado = Empleado.objects.create(
        tipo_documento="CC",
        numero_documento=doc,
        primer_nombre=nombre,
        primer_apellido="Test",
        email=f"{doc}@example.com",
        eps="EPS001",
        afp="AFP001",
        arl="ARL001",
        estado="ACTIVO",
        fecha_ingreso="2020-01-01",
    )
    contrato = Contrato.objects.create(
        empleado=empleado,
        tipo="INDEF",
        fecha_inicio="2020-01-01",
        salario_mensual=Decimal("2000000.00"),
        estado="ACTIVO",
        activo=True,
    )
    return empleado, contrato


@override_settings(ALLOWED_HOSTS=["*"])
class TestRevisionNominaIndividual(APITestCase):
    def setUp(self):
        super().setUp()
        # La mecanica de la solicitud pendiente (la politica ADMIN se prueba aparte).
        patcher = patch(
            "apps.empleados.api.viewsets.aplicar_politica_de_aprobacion", return_value=[]
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        _resolucion()
        res = self.tpost(
            URL_PERIODOS,
            data={
                "periodo_mes": "2026-06",
                "fecha_inicio": "2026-06-01",
                "fecha_fin": "2026-06-15",
                "fecha_pago": "2026-06-15",
            },
        )
        self.assertJSONResponse(res, status.HTTP_201_CREATED)
        self.periodo_uuid = res.data["uuid"]
        empleado, contrato = _empleado_con_contrato("800199001")
        res = self.tpost(
            URL_DEVENGOS,
            data={
                "empleado": empleado.id,
                "contrato": contrato.id,
                "periodo": self.periodo_uuid,
                "periodo_mes": "2026-06",
                "dias_laborados": "15",
                "fecha_pago": "2026-06-15",
            },
        )
        self.assertJSONResponse(res, status.HTTP_201_CREATED)
        self.devengo = Devengo.objects.get(uuid=res.data["uuid"])

    def _estado(self):
        self.devengo.refresh_from_db()
        return DevengoSelector.revision_por_devengo([self.devengo])[self.devengo.id]

    def _solicitud(self):
        return SolicitudAprobacion.objects.get(
            tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL,
            objeto_uuid=self.devengo.uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        )

    def _tabla_periodo(self):
        res = self.client.get(
            f"/ui/empleados/nominas/periodo/detalle/tabla/?periodo_uuid={self.periodo_uuid}"
        )
        self.assertEqual(res.status_code, 200)
        return res.content.decode()

    def test_ciclo_borrador_pendiente_devuelta_aprobada_pagada(self):
        self.assertEqual(self._estado()["estado"], "BORRADOR")

        self.tpost(f"{URL_DEVENGOS}{self.devengo.uuid}/enviar-revision/")
        self.assertEqual(self._estado()["estado"], "EN_REVISION")
        html = self._tabla_periodo()
        self.assertIn("Pendiente de aprobación del Admin", html)
        # Mientras espera al Admin el panel se refresca solo (HTMX).
        self.assertIn('hx-trigger="every 30s"', html)

        ok, _data, _codigo = ApprovalBusinessService.devolver_para_correccion(
            str(self._solicitud().uuid), aprobador=self.perfil, comentario="Faltan las horas extra."
        )
        self.assertTrue(ok)
        estado = self._estado()
        self.assertEqual(estado["estado"], "DEVUELTO")
        self.assertEqual(estado["comentario"], "Faltan las horas extra.")
        html = self._tabla_periodo()
        self.assertIn("Devuelta con novedad", html)
        self.assertIn("Faltan las horas extra.", html)
        self.assertIn("Reenviar al Admin", html)
        detalle = self.client.get(
            f"{URL_DEVENGOS}{self.devengo.uuid}/render-offcanvas/detalle/"
        ).content.decode()
        self.assertIn("El Admin devolvió esta nómina", detalle)
        self.assertIn("Faltan las horas extra.", detalle)

        # Reenviada: vuelve a quedar pendiente del Admin (otra solicitud).
        self.tpost(f"{URL_DEVENGOS}{self.devengo.uuid}/enviar-revision/")
        self.assertEqual(self._estado()["estado"], "EN_REVISION")
        # Hallazgo A7 (2026-10-30): el motor generico ya no permite
        # aprobador == solicitante -- un segundo perfil para aprobar de
        # verdad (la politica ADMIN/OPERADOR se prueba aparte).
        from django.contrib.auth import get_user_model

        from apps.perfil.services.crud_service import PerfilCRUDService

        otro_admin = PerfilCRUDService.perfil_de(
            get_user_model().objects.create_user(
                email="otro-admin-rediseno@sintel.co", password="x-Clave-123", rol="ADMIN"
            )
        )
        ok, _data, _codigo = ApprovalBusinessService.aprobar(
            str(self._solicitud().uuid), otro_admin, ""
        )
        self.assertTrue(ok)
        self.assertEqual(self._estado()["estado"], "APROBADO")

        self.tpost(f"{URL_DEVENGOS}{self.devengo.uuid}/marcar-pagado/")
        self.assertEqual(self._estado()["estado"], "PAGADO")
        self.assertIn("Pagada", self._tabla_periodo())

    def test_nomina_aprobada_o_pagada_se_puede_editar(self):
        # Pedido del usuario 2026-12-01 (CRUD completo): revierte el bloqueo del rediseño 2026-10-29.
        for estado in ("APROBADO", "PAGADO"):
            Devengo.objects.filter(pk=self.devengo.pk).update(estado_pago=estado, dias_laborados=15)
            self.assertIn("btn-editar-nomina", self._tabla_periodo(), estado)
            res = self.tpatch(f"{URL_DEVENGOS}{self.devengo.uuid}/", data={"dias_laborados": "10"})
            self.assertEqual(res.status_code, 200, (estado, res.content))
            self.devengo.refresh_from_db()
            self.assertEqual(self.devengo.dias_laborados, Decimal("10"), estado)
            self.assertEqual(self.devengo.estado_pago, estado)

    def test_nomina_anulada_no_se_puede_editar(self):
        Devengo.objects.filter(pk=self.devengo.pk).update(anulado=True)
        res = self.tpatch(f"{URL_DEVENGOS}{self.devengo.uuid}/", data={"dias_laborados": "10"})
        self.assertIn(res.status_code, (400, 422), res.content)
        self.assertNotIn("btn-editar-nomina", self._tabla_periodo())

    def test_extractor_contable_solo_toma_nominas_aprobadas(self):
        ids = lambda: {dto.documento_origen.id for dto in ExtractorNomina().extraer_pendientes()}  # noqa: E731
        self.assertNotIn(self.devengo.id, ids())

        Devengo.objects.filter(pk=self.devengo.pk).update(estado_pago="APROBADO")
        self.assertIn(self.devengo.id, ids())

        # Aprobada en lote: el periodo aprobado basta aunque la individual siga pendiente.
        Devengo.objects.filter(pk=self.devengo.pk).update(estado_pago="PENDIENTE")
        PeriodoNomina.objects.filter(uuid=self.periodo_uuid).update(estado="APROBADO")
        self.assertIn(self.devengo.id, ids())


@override_settings(ALLOWED_HOSTS=["*"])
class TestVerificarDocumentoEmpleado(APITestCase):
    def test_avisa_duplicado_y_mismo_numero_con_otro_tipo(self):
        empleado, _ = _empleado_con_contrato("1054862354", nombre="Duplicado")
        url = f"{URL_EMPLEADOS}verificar-documento/"

        res = self.tget(url, data={"numero_documento": "1054862354", "tipo_documento": "CC"})
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data["existe"])
        self.assertEqual(res.data["coincidencias"][0]["nombre"], "Duplicado Test")

        res = self.tget(url, data={"numero_documento": "1054862354", "tipo_documento": "CE"})
        self.assertFalse(res.data["existe"])
        self.assertEqual(len(res.data["coincidencias"]), 1)

        # Editando al mismo colaborador no es duplicado.
        res = self.tget(
            url,
            data={
                "numero_documento": "1054862354",
                "tipo_documento": "CC",
                "excluir_uuid": str(empleado.uuid),
            },
        )
        self.assertFalse(res.data["existe"])

        res = self.tget(url, data={"numero_documento": "999", "excluir_uuid": "no-es-uuid"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["coincidencias"], [])


@override_settings(ALLOWED_HOSTS=["*"])
class TestAlertaResolucionDIAN(APITestCase):
    HOY = datetime.date(2026, 10, 29)

    def test_niveles(self):
        casos = [
            ({"fecha_fin": datetime.date(2026, 10, 1)}, "danger", "Vencida"),
            ({"fecha_fin": datetime.date(2026, 11, 15)}, "warning", "Vence en 17 días"),
            ({"rango_hasta": 100}, "ok", "quedan 100"),
        ]
        for i, (datos, nivel, texto) in enumerate(casos):
            r = _resolucion(numero_resolucion=f"R{i}", vigente=False, **datos)
            alerta = alerta_resolucion(r, self.HOY)
            self.assertEqual(alerta["nivel"], nivel, datos)
            self.assertIn(texto, alerta["mensaje"])

        r = _resolucion(numero_resolucion="RAGOT", vigente=False, rango_hasta=100)
        ResolucionDIAN.objects.filter(pk=r.pk).update(consecutivo=96)
        r.refresh_from_db()
        self.assertEqual(alerta_resolucion(r, self.HOY)["nivel"], "warning")
        ResolucionDIAN.objects.filter(pk=r.pk).update(consecutivo=101)
        r.refresh_from_db()
        alerta = alerta_resolucion(r, self.HOY)
        self.assertEqual((alerta["nivel"], alerta["numeros_disponibles"]), ("danger", 0))

    def test_endpoint_alerta_vigente_y_campo_en_lista(self):
        res = self.tget(f"{URL_RESOLUCIONES}alerta-vigente/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["nivel"], "danger")
        self.assertIsNone(res.data["resolucion"])

        _resolucion()
        res = self.tget(f"{URL_RESOLUCIONES}alerta-vigente/")
        self.assertEqual(res.data["resolucion"]["prefijo"], "NE")
        self.assertIn(res.data["nivel"], ("ok", "warning"))

        res = self.tget(URL_RESOLUCIONES)
        fila = (res.data.get("results") if isinstance(res.data, dict) else res.data)[0]
        self.assertIn("alerta", fila)
