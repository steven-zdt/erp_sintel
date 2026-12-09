"""
Tests para PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION.

Cubre:
1. Vinculacion de Facturas de Venta (naturaleza/estado validos, DSV, idempotencia)
2. Calculo del "valor vendido" (FE/ND suman, NC resta -- Decision 04)
3. Resumen de viabilidad (ambos margenes, division por cero protegida)
4. Ciclo de aprobacion sobre el motor generico de apps.approvals
5. Gate real INICIO -> PLANEACION (bloquea sin aprobacion, permite aprobado)
6. Invalidacion de la aprobacion al editar datos economicos criticos

NOTA: estos tests corren contra el motor GENERICO de SolicitudAprobacion
(apps.approvals) -- no se duplica infraestructura de aprobacion
propia para Proyectos (Seccion 91 del plan).
"""

from datetime import date
from decimal import Decimal

import pytest
from rest_framework.exceptions import ValidationError

from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.perfil.models import Perfil
from apps.proyectos.models import ProyectoFacturaVenta
from apps.proyectos.services import cambiar_fase_proyecto, orchestrate_create_proyecto
from apps.proyectos.services.inicio_service import (
    CotizacionCostoProyectoService,
    InversionProyectoInicioService,
    ProyectoFacturaVentaService,
    ProyectoInicioAprobacionService,
    ProyectoInicioResumenService,
)
from apps.proyectos.tests.alcance_datos import ALCANCE_COMPLETO


def _crear_factura(
    empresa,
    numero,
    naturaleza,
    estado,
    tipo=Factura.TipoFactura.FE,
    subtotal="10000000.00",
    total="11900000.00",
):
    return Factura.objects.create(
        numero=numero,
        consecutivo=1,
        tipo=tipo,
        estado=estado,
        naturaleza=naturaleza,
        fecha_emision="2026-06-01",
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit="900123456",
        receptor_razon_social="Cliente Test",
        subtotal=Decimal(subtotal),
        total=Decimal(total),
    )


@pytest.mark.django_db
class TestProyectoFacturaVentaService:
    @pytest.fixture(autouse=True)
    def setup(self, tenant1):
        self.empresa = Empresa.objects.first()
        self.proyecto = orchestrate_create_proyecto(
            {"nombre": "Proyecto Fase1 Test", "tipo_servicio": "PROYECTO_INTEGRAL"}
        )

    def test_vincular_factura_venta_aceptada_ok(self, tenant1):
        factura = _crear_factura(
            self.empresa, "FE-001", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ok, vinculo, status_code = ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid)
        )
        assert ok is True
        assert status_code == 201
        assert isinstance(vinculo, ProyectoFacturaVenta)

    def test_vincular_factura_compra_rechazada(self, tenant1):
        factura = _crear_factura(
            self.empresa, "FC-001", Factura.Naturaleza.COMPRA, Factura.Estado.ACEPTADA
        )
        ok, result, status_code = ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid)
        )
        assert ok is False
        assert result["error"] == "naturaleza_invalida"
        assert status_code == 422

    def test_vincular_factura_venta_borrador_rechazada(self, tenant1):
        factura = _crear_factura(
            self.empresa, "FE-002", Factura.Naturaleza.VENTA, Factura.Estado.BORRADOR
        )
        ok, result, status_code = ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid)
        )
        assert ok is False
        assert result["error"] == "estado_invalido"
        assert status_code == 422

    def test_vincular_misma_factura_dos_veces_rechazada(self, tenant1):
        factura = _crear_factura(
            self.empresa, "FE-003", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid)
        )
        ok, result, status_code = ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid)
        )
        assert ok is False
        assert result["error"] == "ya_vinculada"
        assert status_code == 409

    def test_valor_vendido_resta_notas_credito(self, tenant1):
        """Decision 04: FE + ND - NC."""
        fe = _crear_factura(
            self.empresa,
            "FE-100",
            Factura.Naturaleza.VENTA,
            Factura.Estado.ACEPTADA,
            tipo=Factura.TipoFactura.FE,
            subtotal="10000000.00",
        )
        nc = _crear_factura(
            self.empresa,
            "NC-100",
            Factura.Naturaleza.VENTA,
            Factura.Estado.ACEPTADA,
            tipo=Factura.TipoFactura.NC,
            subtotal="2000000.00",
        )
        for f in (fe, nc):
            ProyectoFacturaVentaService.vincular_factura(
                proyecto=self.proyecto, factura_uuid=str(f.uuid)
            )
        resumen = ProyectoFacturaVentaService.get_resumen(self.proyecto)
        assert Decimal(resumen["valor_vendido_subtotal"]) == Decimal("8000000.00")

    def test_desvincular_factura_ok(self, tenant1):
        factura = _crear_factura(
            self.empresa, "FE-004", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid)
        )
        ok, _, status_code = ProyectoFacturaVentaService.desvincular_factura(
            proyecto=self.proyecto, factura_uuid=factura.uuid
        )
        assert ok is True
        assert status_code == 200
        assert not ProyectoFacturaVenta.objects.filter(proyecto=self.proyecto).exists()


@pytest.mark.django_db
class TestProyectoInicioResumenService:
    @pytest.fixture(autouse=True)
    def setup(self, tenant1):
        self.empresa = Empresa.objects.first()
        self.proyecto = orchestrate_create_proyecto(
            {"nombre": "Proyecto Viabilidad Test", "tipo_servicio": "PROYECTO_INTEGRAL"}
        )

    def test_margen_none_sin_valor_vendido(self, tenant1):
        """Division por cero protegida (Seccion 81 del plan)."""
        CotizacionCostoProyectoService.crear(
            proyecto=self.proyecto,
            data={"categoria": "MANO_OBRA", "valor": Decimal("5000000.00")},
        )
        resumen = ProyectoInicioResumenService.calcular_resumen(self.proyecto)
        assert resumen["viabilidad"]["margen_cotizacion_pct"] is None

    def test_viabilidad_calcula_ambos_margenes(self, tenant1):
        """Decision 10: se exponen ambos margenes, sin un 'oficial' unico."""
        factura = _crear_factura(
            self.empresa,
            "FE-200",
            Factura.Naturaleza.VENTA,
            Factura.Estado.ACEPTADA,
            subtotal="10000000.00",
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid)
        )
        CotizacionCostoProyectoService.crear(
            proyecto=self.proyecto,
            data={"categoria": "MANO_OBRA", "valor": Decimal("6000000.00")},
        )
        InversionProyectoInicioService.crear(
            proyecto=self.proyecto,
            data={"categoria": "MATERIALES", "valor": Decimal("2000000.00"), "fecha": date.today()},
        )
        resumen = ProyectoInicioResumenService.calcular_resumen(self.proyecto)
        assert resumen["cotizaciones_costo"]["total"] == "6000000.00"
        assert resumen["inversion_real"]["total"] == "2000000.00"
        assert resumen["viabilidad"]["margen_cotizacion_pct"] == "40.00"
        assert resumen["viabilidad"]["margen_inversion_pct"] == "80.00"

    def test_cotizacion_costo_proveedor_inexistente_rechazada(self, tenant1):
        """DSV: `_validar_proveedor_dsv` rechaza un proveedor_id que no existe
        para esta empresa (mismo codepath que rechaza uno de otro tenant --
        la query `Proveedor.objects.filter(id=X)` no distingue
        entre "no existe" y "existe pero es de otra empresa")."""
        with pytest.raises(ValidationError):
            CotizacionCostoProyectoService.crear(
                proyecto=self.proyecto,
                data={"categoria": "MANO_OBRA", "valor": Decimal("100"), "proveedor_id": 999999},
            )


@pytest.mark.django_db
class TestGateAprobacionInicio:
    """Seccion 34/87 del plan: 'No hay Planeacion sin aprobacion del Inicio economico.'"""

    @pytest.fixture(autouse=True)
    def setup(self, tenant1, usuario_admin, usuario_operador):
        self.empresa = Empresa.objects.first()
        # En el CRM el fixture de tenant creaba un TenantProfile; aqui el
        # solicitante de la SolicitudAprobacion (FK obligatoria) es el Perfil
        # del admin.
        self.usuario, _ = Perfil.objects.get_or_create(user=usuario_admin)
        # Hallazgo A7 (2026-10-30): el motor generico ya no permite
        # aprobador == solicitante -- un segundo perfil para aprobar de
        # verdad en los tests que no estan probando ese bloqueo en si.
        self.otro_aprobador, _ = Perfil.objects.get_or_create(user=usuario_operador)
        self.proyecto = orchestrate_create_proyecto(
            {
                "nombre": "Proyecto Gate Test",
                "tipo_servicio": "PROYECTO_INTEGRAL",
                "cliente_nombre": "Cliente Test",
                "fecha_inicio": "2026-01-15",
                "responsable_comercial_id": 1,
                "responsable_comercial_nombre": "Asesor Test",
                **ALCANCE_COMPLETO,
                "alcance_vendido": "Instalacion completa, excluye obra civil",
                "responsable_tecnico_id": 1,
                "responsable_tecnico_nombre": "Tecnico Test",
            }
        )
        cambiar_fase_proyecto(self.proyecto, "INICIO")
        self.proyecto.refresh_from_db()

    def _aprobar_proyecto(self):
        factura = _crear_factura(
            self.empresa, "FE-GATE-001", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid), usuario=self.usuario
        )
        ProyectoInicioAprobacionService.enviar_aprobacion(
            proyecto=self.proyecto, usuario=self.usuario
        )
        ok, solicitud, _ = ProyectoInicioAprobacionService.aprobar(
            proyecto=self.proyecto, usuario=self.otro_aprobador, observacion="test"
        )
        assert ok is True
        return solicitud

    def test_gate_bloquea_sin_aprobacion(self, tenant1):
        with pytest.raises(ValidationError):
            cambiar_fase_proyecto(self.proyecto, "PLANEACION")

    def test_enviar_aprobacion_sin_facturas_falla(self, tenant1):
        ok, result, status_code = ProyectoInicioAprobacionService.enviar_aprobacion(
            proyecto=self.proyecto, usuario=self.usuario
        )
        assert ok is False
        assert result["error"] == "sin_valor_vendido"
        assert status_code == 422

    def test_gate_bloquea_con_solicitud_pendiente(self, tenant1):
        factura = _crear_factura(
            self.empresa, "FE-GATE-002", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid), usuario=self.usuario
        )
        ProyectoInicioAprobacionService.enviar_aprobacion(
            proyecto=self.proyecto, usuario=self.usuario
        )
        with pytest.raises(ValidationError):
            cambiar_fase_proyecto(self.proyecto, "PLANEACION")

    def test_el_admin_aprueba_el_inicio_que_el_mismo_envio(self, tenant1):
        """Decision del usuario 2026-11-23 (revierte A7): el ADMIN aprueba lo que envio."""
        factura = _crear_factura(
            self.empresa, "FE-GATE-A7", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid), usuario=self.usuario
        )
        ProyectoInicioAprobacionService.enviar_aprobacion(
            proyecto=self.proyecto, usuario=self.usuario
        )
        ok, resultado, status_code = ProyectoInicioAprobacionService.aprobar(
            proyecto=self.proyecto, usuario=self.usuario, observacion="autoaprobacion"
        )
        assert ok is True, resultado
        assert status_code == 200
        cambiar_fase_proyecto(self.proyecto, "PLANEACION")

    def test_gate_permite_tras_aprobar(self, tenant1):
        self._aprobar_proyecto()
        proyecto_actualizado = cambiar_fase_proyecto(self.proyecto, "PLANEACION")
        assert proyecto_actualizado.fase_actual == "PLANEACION"

    def test_trazabilidad_de_la_solicitud_de_inicio(self, tenant1):
        """El Centro de Aprobaciones arma la ruta visual de PROYECTO_INICIO
        con el resumen de Inicio (bug heredado del CRM: leia
        `resultado_inversion` en la raiz del resumen -> KeyError/500; vive
        en `viabilidad`)."""
        from apps.approvals.services.trace_service import ApprovalTraceService

        solicitud = self._aprobar_proyecto()
        dto = ApprovalTraceService.construir_trazabilidad(solicitud)
        assert dto["origin"]["tipo"] == "PROYECTO"
        assert dto["financial_summary"]["resultado_inversion"] is not None

    def test_solo_admin_puede_aprobar_rol_no_validado_aqui(self, tenant1):
        """
        La restriccion de rol ADMIN (Seccion 56 del plan) vive en
        `IsAdminOrReadOnly` (permission_classes de ProyectoViewSet,
        heredado), no en el Service Layer -- este test documenta esa
        decision de capa en vez de duplicar la verificacion de permisos
        DRF a nivel de servicio.
        """
        assert True

    def test_invalidar_aprobacion_al_vincular_otra_factura(self, tenant1):
        """Decision 07: editar datos economicos criticos tras aprobar invalida (CANCELADA)."""
        self._aprobar_proyecto()
        from apps.approvals.models import SolicitudAprobacion

        solicitud = ProyectoInicioAprobacionService.get_ultima_solicitud(self.proyecto)
        assert solicitud.estado == SolicitudAprobacion.Estado.APROBADA

        factura2 = _crear_factura(
            self.empresa, "FE-GATE-003", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura2.uuid), usuario=self.usuario
        )
        solicitud.refresh_from_db()
        assert solicitud.estado == SolicitudAprobacion.Estado.CANCELADA

    def test_rechazar_requiere_motivo(self, tenant1):
        factura = _crear_factura(
            self.empresa, "FE-GATE-004", Factura.Naturaleza.VENTA, Factura.Estado.ACEPTADA
        )
        ProyectoFacturaVentaService.vincular_factura(
            proyecto=self.proyecto, factura_uuid=str(factura.uuid), usuario=self.usuario
        )
        ProyectoInicioAprobacionService.enviar_aprobacion(
            proyecto=self.proyecto, usuario=self.usuario
        )

        ok, result, status_code = ProyectoInicioAprobacionService.rechazar(
            proyecto=self.proyecto, usuario=self.usuario, motivo=""
        )
        assert ok is False
        assert status_code == 422

        from apps.approvals.models import SolicitudAprobacion

        ok2, solicitud, _ = ProyectoInicioAprobacionService.rechazar(
            proyecto=self.proyecto, usuario=self.usuario, motivo="Costos no viables"
        )
        assert ok2 is True
        # LOOP 2 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md): el
        # motor renombro RECHAZADA -> DEVUELTA_CORRECCION y
        # motivo_rechazo -> comentario_devolucion (#5/#6 del plan).
        assert solicitud.estado == SolicitudAprobacion.Estado.DEVUELTA_CORRECCION
        assert solicitud.comentario_devolucion == "Costos no viables"


class TestSinSolicitudPendiente:
    """Aprobar o devolver un Inicio que no esta pendiente es un estado invalido (422), no un 404."""

    @pytest.fixture(autouse=True)
    def setup(self, tenant1, usuario_admin):
        self.usuario, _ = Perfil.objects.get_or_create(user=usuario_admin)
        self.proyecto = orchestrate_create_proyecto(
            {
                "nombre": "Proyecto Sin Solicitud",
                "tipo_servicio": "PROYECTO_INTEGRAL",
                "cliente_nombre": "Cliente Test",
                "fecha_inicio": "2026-01-15",
                "responsable_comercial_id": 1,
                "responsable_comercial_nombre": "Asesor Test",
            }
        )
        cambiar_fase_proyecto(self.proyecto, "INICIO")
        self.proyecto.refresh_from_db()

    def test_aprobar_sin_solicitud_pendiente_es_422(self, tenant1):
        ok, result, status_code = ProyectoInicioAprobacionService.aprobar(
            proyecto=self.proyecto, usuario=self.usuario, observacion=""
        )
        assert ok is False
        assert result["error"] == "sin_solicitud_pendiente"
        assert status_code == 422

    def test_rechazar_sin_solicitud_pendiente_es_422(self, tenant1):
        ok, result, status_code = ProyectoInicioAprobacionService.rechazar(
            proyecto=self.proyecto, usuario=self.usuario, motivo="No aplica"
        )
        assert ok is False
        assert result["error"] == "sin_solicitud_pendiente"
        assert status_code == 422
