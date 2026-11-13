"""
Motor generico de Solicitudes de Aprobacion - SINTEL FSD.

App propia (app_label 'approvals'), dominio independiente de
Compras/Requisiciones/Cotizaciones (ver PLAN_CENTRO_APROBACIONES_DASHBOARD_
COMPRAS.md #37: "Approval SSoT = workflow de aprobacion", distinto de los
dominios que aprueba). Modelos + Service Layer + API del Centro de Aprobaciones
(/api/v1/dashboard/aprobaciones/, solo ADMIN); el enganche con cada dominio vive
en el registry de services/business_service.py.

Decisiones de diseno relevantes (no repetir el razonamiento fuera de aqui):
- Registry explicito en services/business_service.py (TIPO_DOCUMENTO_REGISTRY),
  NUNCA GenericForeignKey -- riesgo de fuga cross-tenant auditado en el plan
  (#9) y evitado aqui a proposito: `objeto_uuid` es una soft-reference simple,
  resuelta via el registry del Service Layer.
- Sin FK real al documento aprobado (Requisicion/Cotizacion/OrdenCompra) --
  mismo patron de soft-reference que ya usa el resto del proyecto
  (RequisicionDocumento.documento_uuid, Factura.cotizacion_uuid, etc.).
"""

import uuid as uuid_module

from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.core.models import BaseModel


class SolicitudAprobacion(BaseModel):
    """Una solicitud de aprobacion sobre un documento de otro dominio.

    CORRECCION 2026-10-06 (pedido explicito del usuario, panel de admin
    en /workspace/#dashboard): lo que el administrador debe autorizar en el
    ciclo de Compras es la ORDEN_COMPRA (compromiso real de gasto con un
    proveedor), no la Requisicion (solicitud interna de necesidad). Desde
    este cambio, RequisicionCompraBusinessService.enviar_a_aprobacion() ya
    NO crea SolicitudAprobacion -- el gate de Centro de Aprobaciones es
    OrdenCompraBusinessService.cambiar_estado_orden_compra() al pasar a
    PENDIENTE. REQUISICION se conserva en el choice unicamente para no
    romper la lectura de SolicitudAprobacion historicas ya creadas antes de
    este cambio -- no se crean filas nuevas de ese tipo.

    LOOP 2 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md, 2026-10-06):
    contrato de estado oficial del motor = PENDIENTE/APROBADA/
    DEVUELTA_CORRECCION/CANCELADA (#2/#6 del plan). "Rechazar" definitivo
    queda explicitamente FUERA de V1 (#5 del plan: sin semantica empresarial
    clara que lo diferencie de "devolver para correccion") -- se reemplaza
    RECHAZADA por DEVUELTA_CORRECCION en todo el motor. Verificado contra
    datos reales (tenant `admin`/`home`): 0 filas con estado=RECHAZADA al
    momento de este cambio, por lo que el rename no requiere backfill."""

    class TipoDocumento(models.TextChoices):
        REQUISICION = "REQUISICION", _("Requisicion de Compra")
        ORDEN_COMPRA = "ORDEN_COMPRA", _("Orden de Compra")
        # LOOP 5 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md):
        # gate administrativo ANTES de enviar al cliente (confirmado con el
        # usuario -- "ADMIN APPROVAL != CUSTOMER ACCEPTANCE", #4.1 del
        # plan). Cotizacion.estado NO gana un estado nuevo: sigue en
        # BORRADOR durante la aprobacion administrativa, que vive
        # exclusivamente aqui. Gatea CotizacionService.generar_pdf_y_enviar()
        # (la unica via real que mueve BORRADOR->ENVIADA).
        COTIZACION = "COTIZACION", _("Cotización")
        # LOOP 8 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md):
        # objeto_uuid = PeriodoNomina.uuid (confirmado via LOOP 1/decision
        # diferida #1 del plan: PeriodoNomina ya es el agregado real, ver
        # docs/nomina/NOMINA_FLUJO_EMPRESARIAL.md). Gatea
        # PeriodoNominaBusinessService.aprobar_periodo() (EN_REVISION ->
        # APROBADO) -- la ejecucion del pago (marcar_pagado()) queda
        # explicitamente FUERA de este gate, es responsabilidad separada
        # (#4.4 del plan).
        PAGO_NOMINA = "PAGO_NOMINA", _("Pago de Nómina")
        # DEUDA-31 (AUDITORIA_FLUJO_EMPLEADOS.md, 2026-10-09): gate de
        # aprobacion INDIVIDUAL por empleado dentro de un periodo --
        # `objeto_uuid` = Devengo.uuid (no PeriodoNomina.uuid). Complementa
        # PAGO_NOMINA (el gate del periodo completo): un periodo puede
        # entrar a revision/aprobarse como lote y, ademas, cada Devengo
        # dentro de el puede aprobarse/pagarse de forma independiente via
        # este tipo. Resolver/aprobar/rechazar/snapshot viven en este mismo
        # archivo (services/business_service.py), mismo patron que
        # PAGO_NOMINA -- importan DevengoBusinessService de empleados
        # dentro de la funcion, nunca al nivel de modulo (evita import
        # circular approvals<->empleados).
        PAGO_NOMINA_INDIVIDUAL = "PAGO_NOMINA_INDIVIDUAL", _("Pago de Nómina Individual")
        # PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION: gate
        # INICIO -> PLANEACION de Proyectos. `objeto_uuid` = Proyecto.uuid.
        # Registry en apps/tenant/proyectos/services/inicio_service.py
        # (resolver/aprobar/rechazar/snapshot), enganchado en
        # TIPO_DOCUMENTO_REGISTRY de este mismo archivo mas abajo.
        PROYECTO_INICIO = "PROYECTO_INICIO", _("Inicio de Proyecto (Viabilidad)")
        # D-P2 (2026-11-13): pago a proveedor registrado por un OPERADOR; `objeto_uuid` =
        # proveedores.SolicitudPagoProveedor.uuid. Lo aprueba otro ADMIN y recien ahi se aplica.
        PAGO_PROVEEDOR = "PAGO_PROVEEDOR", _("Pago a Proveedor")

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", _("Pendiente")
        APROBADA = "APROBADA", _("Aprobada")
        DEVUELTA_CORRECCION = "DEVUELTA_CORRECCION", _("Devuelta para corrección")
        CANCELADA = "CANCELADA", _("Cancelada")

    class Prioridad(models.TextChoices):
        BAJA = "BAJA", _("Baja")
        MEDIA = "MEDIA", _("Media")
        ALTA = "ALTA", _("Alta")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)

    tipo_documento = models.CharField(
        max_length=30,
        choices=TipoDocumento.choices,
        db_index=True,
        verbose_name=_("Tipo de Documento"),
    )
    objeto_uuid = models.UUIDField(
        db_index=True,
        verbose_name=_("Documento de Origen"),
        help_text=_(
            "Soft-reference al documento real (resuelto via registry, nunca GenericForeignKey)."
        ),
    )
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_index=True,
    )
    prioridad = models.CharField(
        max_length=10,
        choices=Prioridad.choices,
        default=Prioridad.MEDIA,
        help_text=_(
            "La calcula el registry (services/business_service.py, clave `prioridad` de cada tipo); sin funcion queda MEDIA."
        ),
    )
    solicitante = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.PROTECT,
        related_name="solicitudes_aprobacion_enviadas",
        verbose_name=_("Solicitante"),
    )
    aprobador = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="solicitudes_aprobacion_decididas",
        verbose_name=_("Aprobador"),
    )
    fecha_envio = models.DateTimeField(auto_now_add=True, verbose_name=_("Fecha de Envio"))
    fecha_decision = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Fecha de Decision")
    )
    comentario_devolucion = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Comentario de devolución"),
        help_text=_(
            "Obligatorio al devolver para corrección (#8 del plan) -- nunca se sobrescribe, queda también en el historial."
        ),
    )
    observaciones = models.TextField(blank=True, default="")
    snapshot_financiero = models.JSONField(
        default=dict,
        blank=True,
        help_text=_(
            "Resumen de control al momento de enviar (valor, numero, tipo, documento origen, cotizacion, proyecto, cantidad de lineas, hash/version) -- usado para revalidar antes de aprobar, ver #13 del plan."
        ),
    )

    class Meta(BaseModel.Meta):
        verbose_name = _("Solicitud de Aprobacion")
        verbose_name_plural = _("Solicitudes de Aprobacion")
        ordering = ["-fecha_envio"]
        indexes = [
            models.Index(fields=["estado", "-fecha_envio"]),
            models.Index(fields=["tipo_documento", "objeto_uuid"]),
        ]
        constraints = [
            # Idempotencia estructural (ver tambien el chequeo en
            # ApprovalBusinessService.crear_solicitud): nunca 2 solicitudes
            # PENDIENTE simultaneas para el mismo documento. Postgres permite
            # UniqueConstraint con condition sobre un valor fijo del choice.
            models.UniqueConstraint(
                fields=["tipo_documento", "objeto_uuid"],
                condition=models.Q(estado="PENDIENTE"),
                name="unique_solicitud_pendiente_por_documento",
            ),
        ]

    def __str__(self):
        return f"{self.tipo_documento}:{self.objeto_uuid} [{self.estado}]"


class SolicitudAprobacionHistorial(BaseModel):
    """Historial append-only de eventos de una SolicitudAprobacion. Mismo
    patron que RequisicionHistorialEstado (apps.compras.requisiciones.
    models) -- no existe infraestructura transversal reutilizable en el
    proyecto para esto (auditado, ver Fase 0 de esta mision). Solo
    `crear_entrada` en el Service Layer; ningun endpoint permite update/delete."""

    class Evento(models.TextChoices):
        CREADA = "CREADA", _("Creada")
        ENVIADA = "ENVIADA", _("Enviada")
        VISTA = "VISTA", _("Vista")
        APROBADA = "APROBADA", _("Aprobada")
        DEVUELTA_CORRECCION = "DEVUELTA_CORRECCION", _("Devuelta para corrección")
        REENVIADA = "REENVIADA", _("Reenviada tras corrección")
        CANCELADA = "CANCELADA", _("Cancelada")

    uuid = models.UUIDField(default=uuid_module.uuid4, unique=True, db_index=True, editable=False)
    solicitud = models.ForeignKey(
        SolicitudAprobacion,
        related_name="historial",
        on_delete=models.CASCADE,
    )
    evento = models.CharField(max_length=20, choices=Evento.choices)
    estado_anterior = models.CharField(max_length=20, blank=True, default="")
    estado_nuevo = models.CharField(max_length=20)
    usuario = models.ForeignKey(
        "perfil.Perfil",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    observacion = models.TextField(blank=True, default="")
    snapshot = models.JSONField(default=dict, blank=True)

    class Meta(BaseModel.Meta):
        verbose_name = _("Historial de Solicitud de Aprobacion")
        verbose_name_plural = _("Historiales de Solicitud de Aprobacion")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["solicitud", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.solicitud_id}: {self.estado_anterior} -> {self.estado_nuevo} ({self.evento})"
