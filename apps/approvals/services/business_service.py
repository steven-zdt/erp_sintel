"""
ApprovalBusinessService -- motor generico de Solicitudes de Aprobacion.

Fases 1-4 de PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md construyeron el
motor sin enganche real. **Fase 5 (2026-09-26)** lo conecto originalmente a
`RequisicionCompraBusinessService.enviar_a_aprobacion()`.

**CORRECCION 2026-10-06** (pedido explicito del usuario): el documento que
el administrador debe autorizar desde el Dashboard es la Orden de Compra,
no la Requisicion -- `OrdenCompraBusinessService.cambiar_estado_orden_compra()`
crea la `SolicitudAprobacion` real al pasar a PENDIENTE (y bloquea el salto
directo a APROBADA fuera de este flujo). Requisicion ya NO crea solicitudes
nuevas; su entrada en el registry se conserva solo para leer historial.

Regla de oro (#26 del plan): NUNCA `objeto.estado = "APROBADA"` directo desde
aqui. Este servicio solo orquesta el ciclo de vida de la SolicitudAprobacion
en si misma y DELEGA la transicion real al BusinessService del dominio
correspondiente (resuelto via el registry).
"""

import logging
from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.approvals.models import SolicitudAprobacion, SolicitudAprobacionHistorial
from apps.approvals.services.crud_service import SolicitudAprobacionCRUDService

logger = logging.getLogger(__name__)

# Fase 8 del plan (banner/bandeja del Centro de Aprobaciones): umbrales de
# riesgo presupuestal, expresados como % de la Cotizacion de origen ya
# comprometido por Requisiciones activas AL MOMENTO DE ENVIAR a aprobacion
# (congelado en el snapshot, igual criterio que el resto de #13 -- revalidado
# en aprobar()). Constante de backend documentada, nunca hardcodeada en JS
# (#34 del plan).
RIESGO_UMBRAL_ALTO = Decimal("0.90")
RIESGO_UMBRAL_MEDIO = Decimal("0.60")


def _resolver_requisicion(objeto_uuid):
    from apps.compras.requisiciones.models import RequisicionCompra

    return RequisicionCompra.objects.filter(uuid=objeto_uuid).first()


def _aprobar_requisicion(objeto_uuid, usuario, observacion):
    from apps.compras.requisiciones.services.business_service import (
        RequisicionCompraBusinessService,
    )

    return RequisicionCompraBusinessService.aprobar_requisicion(
        str(objeto_uuid), usuario=usuario, comentario=observacion
    )


def _rechazar_requisicion(objeto_uuid, usuario, motivo):
    from apps.compras.requisiciones.services.business_service import (
        RequisicionCompraBusinessService,
    )

    return RequisicionCompraBusinessService.rechazar_requisicion(
        str(objeto_uuid), motivo, usuario=usuario
    )


def _calcular_riesgo_requisicion(requisicion) -> tuple[str, Decimal | None]:
    """Fase 8 (#34 del plan): prioridad/riesgo real, nunca inventado en el
    frontend. % = cuanto de la Cotizacion de origen ya esta comprometido por
    TODAS sus Requisiciones activas (incluyendo esta), en el momento del
    envio -- una Requisicion que satura el presupuesto de su Cotizacion es
    mas critica que una con margen amplio, independientemente de su propio
    valor absoluto. Sin Cotizacion de origen o Cotizacion sin total: BAJA
    (nada que medir), consistente con no inventar un heuristico distinto."""
    from apps.compras.services.budget_control_service import ProcurementBudgetControlService

    origen = (
        requisicion.cotizaciones_vinculadas.filter(tipo_relacion="ORIGEN")
        .select_related("cotizacion")
        .first()
    )
    if not origen or not origen.cotizacion.total_con_impuestos:
        return SolicitudAprobacion.Prioridad.BAJA, None

    cotizacion = origen.cotizacion
    saldo = ProcurementBudgetControlService.obtener_saldo_cotizacion(cotizacion)
    comprometido = cotizacion.total_con_impuestos - saldo
    pct = (comprometido / cotizacion.total_con_impuestos).quantize(Decimal("0.01"))

    if pct >= RIESGO_UMBRAL_ALTO:
        return SolicitudAprobacion.Prioridad.ALTA, pct
    if pct >= RIESGO_UMBRAL_MEDIO:
        return SolicitudAprobacion.Prioridad.MEDIA, pct
    return SolicitudAprobacion.Prioridad.BAJA, pct


def _snapshot_requisicion(requisicion) -> dict:
    """#13 del plan: "al enviar para aprobacion guardar resumen de control:
    valor, numero, tipo, documento origen, cotizacion, proyecto, cantidad de
    lineas, version/hash". Todos los valores como str/int planos (JSONField)
    -- se compara por igualdad de dict completo en vez de un hash separado
    (mismo efecto, sin una dependencia extra). Fase 8: agrega `riesgo_pct`
    (ver `_calcular_riesgo_requisicion`) -- consumido por la bandeja del
    Centro de Aprobaciones sin recalcular nada en el frontend."""
    origen = requisicion.cotizaciones_vinculadas.filter(tipo_relacion="ORIGEN").first()
    _, riesgo_pct = _calcular_riesgo_requisicion(requisicion)
    return {
        "valor": str(requisicion.total_estimado),
        "numero": requisicion.numero_documento,
        "tipo": requisicion.tipo,
        "documento_origen": "REQUISICION",
        "cotizacion_uuid": str(origen.cotizacion.uuid) if origen else None,
        "cotizacion_numero": origen.cotizacion.numero_cotizacion if origen else None,
        "proyecto_id": requisicion.proyecto_id,
        "proyecto_nombre": requisicion.proyecto.nombre if requisicion.proyecto_id else None,
        # PLAN_NUEVA_REQUISICION_NUMERACION_CLIENTE_COTIZACIONES.md #31: el
        # snapshot de aprobacion debe incluir cliente y plantilla (ahora
        # obligatorios, Fases B/C) -- se congelan aqui igual que
        # proyecto_id/proyecto_nombre; si cambian despues del envio,
        # ApprovalBusinessService.aprobar() ya revalida snapshot vs. estado
        # actual del documento (#13 del plan original) y bloquea.
        "cliente_id": requisicion.cliente_id,
        "cliente_nombre": requisicion.cliente.razon_social if requisicion.cliente_id else None,
        "plantilla_id": requisicion.plantilla_id,
        "plantilla_nombre": requisicion.plantilla.nombre if requisicion.plantilla_id else None,
        "cantidad_lineas": requisicion.items.count(),
        "riesgo_pct": str(riesgo_pct) if riesgo_pct is not None else None,
    }


def _calcular_prioridad_requisicion(requisicion) -> str:
    prioridad, _ = _calcular_riesgo_requisicion(requisicion)
    return prioridad


def _resolver_orden_compra(objeto_uuid):
    from apps.compras.models import OrdenCompra

    return OrdenCompra.objects.filter(uuid=objeto_uuid).first()


def _aprobar_orden_compra(objeto_uuid, usuario, observacion):
    from apps.compras.services.business_service import OrdenCompraBusinessService

    return OrdenCompraBusinessService.aplicar_aprobacion_desde_centro(
        str(objeto_uuid), usuario=usuario, observacion=observacion
    )


def _rechazar_orden_compra(objeto_uuid, usuario, motivo):
    from apps.compras.services.business_service import OrdenCompraBusinessService

    return OrdenCompraBusinessService.aplicar_rechazo_desde_centro(
        str(objeto_uuid), usuario=usuario, motivo=motivo
    )


def _snapshot_orden_compra(orden) -> dict:
    """Mismo criterio que _snapshot_requisicion (#13 del plan): valores
    planos (JSONField), comparados por igualdad completa al aprobar para
    detectar si la orden cambio despues de enviarse."""
    return {
        "valor": str(orden.total),
        "numero": orden.numero_documento,
        "tipo": "ORDEN_COMPRA",
        "documento_origen": "ORDEN_COMPRA",
        "proveedor_id": orden.proveedor_id,
        "proveedor_nombre": orden.proveedor.razon_social if orden.proveedor_id else None,
        "proyecto_id": orden.proyecto_id,
        "proyecto_nombre": orden.proyecto.nombre if orden.proyecto_id else None,
        "sede_id": orden.sede_id,
        "cantidad_lineas": orden.items.count(),
    }


def _calcular_prioridad_orden_compra(orden) -> str:
    """Simplificacion deliberada (vs. _calcular_riesgo_requisicion): una
    Orden de Compra ya tiene su presupuesto validado por la(s) Requisicion(es)
    APROBADA(S) que la originan (gate exigido en
    OrdenCompraBusinessService.cambiar_estado_orden_compra()) -- no hay un
    "saldo de Cotizacion" adicional que comprometer aqui. Prioridad real por
    valor absoluto: montos altos ameritan mas atencion del administrador,
    sin inventar un umbral de riesgo presupuestal que no aplica a este
    documento."""
    if orden.total >= Decimal("20000000"):
        return SolicitudAprobacion.Prioridad.ALTA
    if orden.total >= Decimal("5000000"):
        return SolicitudAprobacion.Prioridad.MEDIA
    return SolicitudAprobacion.Prioridad.BAJA


# Registry explicito (#9 del plan: "Preferir un registry explicito", nunca
# GenericForeignKey). Extensible a COTIZACION sin tocar el modelo
# SolicitudAprobacion ni el resto de este servicio -- solo se agrega una
# entrada nueva aqui.
def _resolver_cotizacion(objeto_uuid):
    from apps.cotizaciones.models import Cotizacion

    return Cotizacion.objects.filter(uuid=objeto_uuid).first()


def _aprobar_cotizacion(objeto_uuid, usuario, observacion):
    """LOOP 5 del plan: a diferencia de Requisicion/OrdenCompra/Proyecto,
    "aprobar" una Cotizacion NO transiciona ningun estado de dominio -- el
    gate administrativo vive exclusivamente en SolicitudAprobacion
    (Cotizacion.estado permanece en BORRADOR). El efecto real es que
    CotizacionService.generar_pdf_y_enviar() queda habilitado (verifica la
    SolicitudAprobacion directamente, ver ese metodo). No hay nada que
    escribir en el dominio aqui -- cumple igual la regla de oro (#26: nunca
    escribir estado de dominio directo desde Approvals) porque simplemente
    no hay un estado de dominio que tocar."""
    from apps.cotizaciones.models import Cotizacion

    cotizacion = Cotizacion.objects.filter(uuid=objeto_uuid).first()
    if not cotizacion:
        return (
            False,
            {"error": "cotizacion_no_encontrada", "message": "La cotización no existe."},
            404,
        )
    return True, cotizacion, 200


def _devolver_cotizacion(objeto_uuid, usuario, motivo):
    """Simetrico a _aprobar_cotizacion(): nada que escribir en el dominio
    -- la cotizacion sigue en BORRADOR, editable de nuevo (el bloqueo de
    edicion solo aplicaba mientras la SolicitudAprobacion estaba PENDIENTE,
    ver CotizacionService.actualizar_cotizacion())."""
    from apps.cotizaciones.models import Cotizacion

    cotizacion = Cotizacion.objects.filter(uuid=objeto_uuid).first()
    if not cotizacion:
        return (
            False,
            {"error": "cotizacion_no_encontrada", "message": "La cotización no existe."},
            404,
        )
    return True, cotizacion, 200


def _snapshot_cotizacion(cotizacion) -> dict:
    """#10 del plan (snapshot de Cotizacion): solo campos reales y
    disponibles en el modelo -- Cotizacion no tiene FK a responsable/
    proyecto (auditado, LOOP 1), asi que esos 2 campos del mandato original
    se omiten en vez de inventarlos."""
    return {
        "valor": str(cotizacion.total_con_impuestos),
        "numero": cotizacion.numero_cotizacion,
        "tipo": "COTIZACION",
        "documento_origen": "COTIZACION",
        "cliente_id": cotizacion.cliente_id,
        "cliente_nombre": cotizacion.destinatario_nombre or None,
        "fecha_emision": cotizacion.fecha_emision.isoformat() if cotizacion.fecha_emision else None,
        "cantidad_lineas": cotizacion.items.count(),
    }


def _calcular_prioridad_cotizacion(cotizacion) -> str:
    """Mismo criterio por valor absoluto que _calcular_prioridad_orden_compra()
    -- Cotizacion es el tope de la cadena (no hay un saldo de otro
    documento que comprometer todavia)."""
    if cotizacion.total_con_impuestos >= Decimal("20000000"):
        return SolicitudAprobacion.Prioridad.ALTA
    if cotizacion.total_con_impuestos >= Decimal("5000000"):
        return SolicitudAprobacion.Prioridad.MEDIA
    return SolicitudAprobacion.Prioridad.BAJA


def _resolver_pago_nomina(objeto_uuid):
    from apps.empleados.models import PeriodoNomina

    return PeriodoNomina.objects.filter(uuid=objeto_uuid).first()


def _aprobar_pago_nomina(objeto_uuid, usuario, observacion):
    from apps.empleados.services.business_service import PeriodoNominaBusinessService

    return PeriodoNominaBusinessService.aplicar_aprobacion_desde_centro(
        str(objeto_uuid), usuario=usuario, observacion=observacion
    )


def _devolver_pago_nomina(objeto_uuid, usuario, motivo):
    from apps.empleados.services.business_service import PeriodoNominaBusinessService

    return PeriodoNominaBusinessService.aplicar_rechazo_desde_centro(
        str(objeto_uuid), usuario=usuario, motivo=motivo
    )


def _snapshot_pago_nomina(periodo) -> dict:
    """#10 del plan (snapshot de Nómina): periodo, empleados incluidos,
    neto, total a pagar -- "devengos/deducciones" detallados por empleado
    se omiten del snapshot (viven en Devengo, no se duplican aqui; el
    Centro de Aprobaciones puede consultarlos via trazabilidad si hace
    falta mas detalle, LOOP 9)."""
    from django.db.models import Count, Sum

    agregados = periodo.devengos.filter(anulado=False).aggregate(
        neto_total=Sum("neto_pagar"),
        empleados_count=Count("id"),
    )
    return {
        "valor": str(agregados["neto_total"] or 0),
        "numero": periodo.periodo_mes,
        "tipo": "PAGO_NOMINA",
        "documento_origen": "PAGO_NOMINA",
        "periodo_mes": periodo.periodo_mes,
        "fecha_pago": periodo.fecha_pago.isoformat() if periodo.fecha_pago else None,
        "empleados_count": agregados["empleados_count"] or 0,
        "neto_total": str(agregados["neto_total"] or 0),
        "retirados_con_pago": len(devengos_posteriores_al_retiro(periodo.devengos.all())),
    }


def devengos_posteriores_al_retiro(devengos) -> list:
    """G7-02 / G5-01: ver `apps.empleados.services.selectors.devengos_posteriores_al_retiro`."""
    from apps.empleados.services.selectors import devengos_posteriores_al_retiro as _fn

    return _fn(devengos)


def _prioridad_nomina(total, fecha_pago, con_retirados: bool) -> str:
    """G7-02: la prioridad de un pago de nomina depende del monto y de la urgencia (antes era ALTA
    siempre y no distinguia nada). ALTA: un retirado cobraria despues de su retiro, monto >= $20 M,
    o pago vencido / en 3 dias o menos. MEDIA: monto >= $5 M o pago en 7 dias o menos. Si no, BAJA."""
    from django.utils import timezone

    dias = (fecha_pago - timezone.localdate()).days if fecha_pago else None
    if con_retirados or total >= Decimal("20000000") or (dias is not None and dias <= 3):
        return SolicitudAprobacion.Prioridad.ALTA
    if total >= Decimal("5000000") or (dias is not None and dias <= 7):
        return SolicitudAprobacion.Prioridad.MEDIA
    return SolicitudAprobacion.Prioridad.BAJA


def _calcular_prioridad_pago_nomina(periodo) -> str:
    from django.db.models import Sum

    devengos = periodo.devengos.filter(anulado=False)
    total = devengos.aggregate(t=Sum("neto_pagar"))["t"] or Decimal("0")
    return _prioridad_nomina(
        total, periodo.fecha_pago, bool(devengos_posteriores_al_retiro(periodo.devengos.all()))
    )


def _resolver_pago_nomina_individual(objeto_uuid):
    from apps.empleados.models import Devengo

    return Devengo.objects.filter(uuid=objeto_uuid, anulado=False).first()


def _aprobar_pago_nomina_individual(objeto_uuid, usuario, observacion):
    from apps.empleados.services.business_service import DevengoBusinessService

    return DevengoBusinessService.aplicar_aprobacion_individual_desde_centro(
        str(objeto_uuid), usuario=usuario, observacion=observacion
    )


def _devolver_pago_nomina_individual(objeto_uuid, usuario, motivo):
    from apps.empleados.services.business_service import DevengoBusinessService

    return DevengoBusinessService.aplicar_rechazo_individual_desde_centro(
        str(objeto_uuid), usuario=usuario, motivo=motivo
    )


def _snapshot_pago_nomina_individual(devengo) -> dict:
    """DEUDA-31: snapshot de UN Devengo (no del periodo completo) -- empleado,
    periodo_mes, neto a pagar. Mismo criterio que _snapshot_pago_nomina():
    sin duplicar el detalle de devengos/deducciones, ya vive en Devengo."""
    return {
        "valor": str(devengo.neto_pagar),
        "numero": f"{devengo.periodo_mes} · {devengo.empleado.nombre_completo}",
        "tipo": "PAGO_NOMINA_INDIVIDUAL",
        "documento_origen": "PAGO_NOMINA_INDIVIDUAL",
        "periodo_mes": devengo.periodo_mes,
        "empleado_nombre": devengo.empleado.nombre_completo,
        "neto_pagar": str(devengo.neto_pagar),
    }


def _calcular_prioridad_pago_nomina_individual(devengo) -> str:
    """Mismo criterio que _calcular_prioridad_pago_nomina() (monto + urgencia + retiro)."""
    return _prioridad_nomina(
        devengo.neto_pagar or Decimal("0"),
        devengo.fecha_pago,
        bool(devengos_posteriores_al_retiro(type(devengo).objects.filter(pk=devengo.pk))),
    )


def _resolver_proyecto_inicio(objeto_uuid):
    from apps.proyectos.services.inicio_service import ProyectoInicioAprobacionService

    return ProyectoInicioAprobacionService.resolver_proyecto(objeto_uuid)


def _aprobar_proyecto_inicio(objeto_uuid, usuario, observacion):
    from apps.proyectos.services.inicio_service import ProyectoInicioAprobacionService

    return ProyectoInicioAprobacionService.confirmar_aprobacion_dominio(
        objeto_uuid, usuario, observacion
    )


def _rechazar_proyecto_inicio(objeto_uuid, usuario, motivo):
    from apps.proyectos.services.inicio_service import ProyectoInicioAprobacionService

    return ProyectoInicioAprobacionService.confirmar_rechazo_dominio(objeto_uuid, usuario, motivo)


def _snapshot_proyecto_inicio(proyecto):
    from apps.proyectos.services.inicio_service import ProyectoInicioAprobacionService

    return ProyectoInicioAprobacionService.snapshot_proyecto(proyecto)


def _resolver_pago_proveedor(objeto_uuid):
    from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

    return SolicitudPagoProveedorService.resolver(objeto_uuid)


def _aprobar_pago_proveedor(objeto_uuid, usuario, observacion):
    from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

    return SolicitudPagoProveedorService.aprobar_desde_centro(objeto_uuid, usuario, observacion)


def _devolver_pago_proveedor(objeto_uuid, usuario, motivo):
    from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

    return SolicitudPagoProveedorService.devolver_desde_centro(objeto_uuid, usuario, motivo)


def _snapshot_pago_proveedor(solicitud):
    from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

    return SolicitudPagoProveedorService.snapshot(solicitud)


def _prioridad_pago_proveedor(solicitud):
    from apps.proveedores.services.solicitud_pago_service import SolicitudPagoProveedorService

    return SolicitudPagoProveedorService.prioridad(solicitud)


# PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION: extiende el
# registry existente (sin tocar el modelo SolicitudAprobacion ni el resto
# de este servicio, tal como preve el comentario de arriba) para el gate
# INICIO -> PLANEACION de Proyectos. `objeto_uuid` = Proyecto.uuid. Sin
# `prioridad` explicita -- usa el default MEDIA del motor generico (esta
# aprobacion no participa del Centro de Aprobaciones de riesgo/Compras).
TIPO_DOCUMENTO_REGISTRY = {
    # CORRECCION 2026-10-06: se conserva SOLO para resolver/leer
    # SolicitudAprobacion historicas de tipo REQUISICION ya existentes --
    # desde este cambio no se crean filas nuevas de este tipo (ver docstring
    # de SolicitudAprobacion.TipoDocumento en models.py). El gate real del
    # administrador es ORDEN_COMPRA, mas abajo.
    SolicitudAprobacion.TipoDocumento.REQUISICION: {
        "resolver": _resolver_requisicion,
        "aprobar": _aprobar_requisicion,
        "devolver_para_correccion": _rechazar_requisicion,
        "snapshot": _snapshot_requisicion,
        "prioridad": _calcular_prioridad_requisicion,
    },
    SolicitudAprobacion.TipoDocumento.ORDEN_COMPRA: {
        "resolver": _resolver_orden_compra,
        "aprobar": _aprobar_orden_compra,
        "devolver_para_correccion": _rechazar_orden_compra,
        "snapshot": _snapshot_orden_compra,
        "prioridad": _calcular_prioridad_orden_compra,
    },
    SolicitudAprobacion.TipoDocumento.COTIZACION: {
        "resolver": _resolver_cotizacion,
        "aprobar": _aprobar_cotizacion,
        "devolver_para_correccion": _devolver_cotizacion,
        "snapshot": _snapshot_cotizacion,
        "prioridad": _calcular_prioridad_cotizacion,
    },
    SolicitudAprobacion.TipoDocumento.PAGO_NOMINA: {
        "resolver": _resolver_pago_nomina,
        "aprobar": _aprobar_pago_nomina,
        "devolver_para_correccion": _devolver_pago_nomina,
        "snapshot": _snapshot_pago_nomina,
        "prioridad": _calcular_prioridad_pago_nomina,
    },
    SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL: {
        "resolver": _resolver_pago_nomina_individual,
        "aprobar": _aprobar_pago_nomina_individual,
        "devolver_para_correccion": _devolver_pago_nomina_individual,
        "snapshot": _snapshot_pago_nomina_individual,
        "prioridad": _calcular_prioridad_pago_nomina_individual,
    },
    SolicitudAprobacion.TipoDocumento.PROYECTO_INICIO: {
        "resolver": _resolver_proyecto_inicio,
        "aprobar": _aprobar_proyecto_inicio,
        "devolver_para_correccion": _rechazar_proyecto_inicio,
        "snapshot": _snapshot_proyecto_inicio,
    },
    SolicitudAprobacion.TipoDocumento.PAGO_PROVEEDOR: {
        "resolver": _resolver_pago_proveedor,
        "aprobar": _aprobar_pago_proveedor,
        "devolver_para_correccion": _devolver_pago_proveedor,
        "snapshot": _snapshot_pago_proveedor,
        "prioridad": _prioridad_pago_proveedor,
    },
}


def _respuesta_si_ya_decidida(solicitud, *, repite: str, accion: str) -> tuple[bool, Any, int]:
    """Solicitud que ya no esta PENDIENTE. Repetir la MISMA decision es idempotente (200: doble clic o
    reintento, #28 del plan); pedir una distinta (aprobar una devuelta/cancelada, devolver una aprobada)
    es 409 `estado_invalido`: el 200 anterior hacia creer al admin que su decision se habia aplicado."""
    if solicitud.estado == repite:
        return True, solicitud, 200
    return (
        False,
        {
            "error": "estado_invalido",
            "message": (
                f"No se puede {accion} la solicitud: ya esta en estado "
                f"'{solicitud.get_estado_display()}'. Actualice la bandeja."
            ),
            "estado_actual": solicitud.estado,
        },
        409,
    )


def _documento_inexistente(accion: str) -> tuple[bool, Any, int]:
    """El documento de origen se borro: la solicitud ya quedo CANCELADA (se persiste antes de llamar
    aqui), pero la accion pedida NO se aplico."""
    return (
        False,
        {
            "error": "documento_inexistente",
            "message": (
                f"No se puede {accion} la solicitud: el documento de origen ya no existe. "
                "La solicitud fue cancelada."
            ),
        },
        409,
    )


class ApprovalBusinessService:
    @staticmethod
    @transaction.atomic
    def cancelar_pendientes_de_documento(objeto_uuid, motivo: str, usuario=None) -> int:
        """ERP SINTEL (paso 11): el dominio llama esto ANTES de borrar un
        documento que puede tener una solicitud PENDIENTE (Cotizacion
        BORRADOR, Proyecto). Sin esto la solicitud quedaba huerfana en la
        bandeja y en los KPIs del Centro hasta que alguien intentara
        decidirla (aprobar()/devolver() la cancelan recien entonces).
        Devuelve cuantas solicitudes cancelo."""
        pendientes = SolicitudAprobacion.objects.select_for_update().filter(
            objeto_uuid=objeto_uuid, estado=SolicitudAprobacion.Estado.PENDIENTE
        )
        n = 0
        for solicitud in pendientes:
            SolicitudAprobacionCRUDService.cambiar_estado(
                solicitud,
                SolicitudAprobacion.Estado.CANCELADA,
                evento=SolicitudAprobacionHistorial.Evento.CANCELADA,
                usuario=usuario,
                observacion=motivo,
            )
            n += 1
        return n

    @staticmethod
    @transaction.atomic
    def crear_solicitud(
        *,
        tipo_documento: str,
        objeto_uuid,
        solicitante,
        snapshot: dict | None = None,
        observaciones: str = "",
    ) -> tuple[bool, Any, int]:
        """Crea (o reutiliza, si ya hay una PENDIENTE) la solicitud de
        aprobacion de un documento real. El documento debe existir antes de
        crear nada. `snapshot`: si no se
        provee explicito, se calcula via `entry['snapshot'](objeto)` del
        registry (#13 del plan) -- el caller real
        (RequisicionCompraBusinessService.enviar_a_aprobacion()) no necesita
        conocer el formato del snapshot de Approvals."""
        entry = TIPO_DOCUMENTO_REGISTRY.get(tipo_documento)
        if not entry:
            return (
                False,
                {
                    "error": "tipo_documento_invalido",
                    "message": f"Tipo de documento no soportado: {tipo_documento}.",
                },
                400,
            )

        # ERP SINTEL: `solicitante` es FK obligatoria a Perfil y los callers
        # pasan `getattr(request.user, "perfil", None)` -- el Perfil se crea
        # perezosamente (GET /perfil/me/), asi que un usuario que nunca abrio
        # el workspace (ej. cliente JWT) llegaria aqui con None y la creacion
        # reventaria con IntegrityError (500).
        if solicitante is None:
            return (
                False,
                {
                    "error": "perfil_requerido",
                    "message": "El usuario no tiene un perfil asociado; no puede enviar documentos a aprobacion.",
                },
                422,
            )

        objeto = entry["resolver"](objeto_uuid)
        if not objeto:
            return (
                False,
                {
                    "error": "documento_invalido",
                    "message": "El documento no existe.",
                },
                400,
            )

        existente = (
            SolicitudAprobacion.objects.select_for_update()
            .filter(
                tipo_documento=tipo_documento,
                objeto_uuid=objeto_uuid,
                estado=SolicitudAprobacion.Estado.PENDIENTE,
            )
            .first()
        )
        if snapshot is None:
            snapshot_fn = entry.get("snapshot")
            snapshot = snapshot_fn(objeto) if snapshot_fn else {}

        if existente:
            # Reenvio sin cambios (doble clic, reintento): se reutiliza. Si el documento CAMBIO desde que
            # se envio, la solicitud vieja ya no sirve (aprobar() la rechazaria con 409
            # `documento_modificado` para siempre): se cancela y se crea una nueva con el snapshot actual.
            # No se "refresca" en sitio a proposito: un admin con la revision abierta aprobaria sin ver
            # lo nuevo; asi su clic recibe 409 `estado_invalido` y vuelve a revisar.
            if not existente.snapshot_financiero or existente.snapshot_financiero == snapshot:
                return True, existente, 200
            SolicitudAprobacionCRUDService.cambiar_estado(
                existente,
                SolicitudAprobacion.Estado.CANCELADA,
                evento=SolicitudAprobacionHistorial.Evento.CANCELADA,
                usuario=solicitante,
                observacion="Reemplazada por un reenvio: el documento cambio despues de enviarse.",
            )

        prioridad_fn = entry.get("prioridad")
        prioridad = prioridad_fn(objeto) if prioridad_fn else SolicitudAprobacion.Prioridad.MEDIA

        solicitud = SolicitudAprobacionCRUDService.crear_solicitud(
            tipo_documento=tipo_documento,
            objeto_uuid=objeto_uuid,
            solicitante=solicitante,
            snapshot=snapshot,
            observaciones=observaciones,
            prioridad=prioridad,
        )
        return True, solicitud, 201

    @staticmethod
    @transaction.atomic
    def aprobar(solicitud_uuid: str, aprobador, observacion: str = "") -> tuple[bool, Any, int]:
        """Revalida estado PENDIENTE + snapshot vs. estado actual del
        documento real (#13: si cambio, bloquea) y delega la transicion real
        al BusinessService del dominio (#26) -- nunca escribe el estado
        directo. select_for_update() sobre la solicitud para idempotencia
        bajo concurrencia (#28: doble aprobacion nunca duplica efectos)."""
        solicitud = (
            SolicitudAprobacion.objects.select_for_update()
            .filter(
                uuid=solicitud_uuid,
            )
            .first()
        )
        if not solicitud:
            return (
                False,
                {"error": "solicitud_no_encontrada", "message": "La solicitud no existe."},
                404,
            )

        if solicitud.estado != SolicitudAprobacion.Estado.PENDIENTE:
            return _respuesta_si_ya_decidida(
                solicitud, repite=SolicitudAprobacion.Estado.APROBADA, accion="aprobar"
            )

        # Hallazgo A7 (memoria.md, 2026-10-30): nadie aprueba su propia solicitud, sin
        # excepcion -- bloqueo generico en el motor compartido, decision del usuario. Antes de
        # esto el unico freno real era que `aplicar_politica_de_aprobacion` de Requisiciones y
        # Ordenes de Compra NUNCA llama aqui para el caso ADMIN (llaman directo a la funcion del
        # dominio, sin pasar por este metodo); Nomina si llamaba aqui con el mismo perfil como
        # solicitante Y aprobador -- ese camino especifico tambien queda bloqueado por este
        # chequeo (decision explicita del usuario: prefiere consistencia a mantener esa
        # autoaprobacion). Cotizaciones y Proyecto(inicio), que nunca tuvieron ninguna politica,
        # tambien quedan cubiertos.
        if aprobador is not None and solicitud.solicitante_id == getattr(aprobador, "id", None):
            return (
                False,
                {
                    "error": "autoaprobacion_no_permitida",
                    "message": "No puede aprobar una solicitud que usted mismo envio a aprobacion.",
                },
                403,
            )

        entry = TIPO_DOCUMENTO_REGISTRY.get(solicitud.tipo_documento)
        if not entry:
            return (
                False,
                {
                    "error": "tipo_documento_invalido",
                    "message": f"Tipo de documento no soportado: {solicitud.tipo_documento}.",
                },
                400,
            )

        # Gap real (pruebas de humo CRUD 2026-10-07): el documento origen
        # puede haber sido eliminado despues de crear la solicitud (ej.
        # Proyecto borrado). Sin este chequeo, entry["aprobar"] fallaba con
        # 400/404 y la solicitud quedaba PENDIENTE para siempre, bloqueando
        # el Centro de Aprobaciones sin ninguna via de la UI para resolverla
        # (ni Aprobar ni Devolver funcionaban). Se verifica existencia ANTES
        # de delegar al dominio y, si ya no existe, se cancela sola -- no
        # hay nada que aprobar.
        objeto_actual = entry["resolver"](solicitud.objeto_uuid)
        if not objeto_actual:
            SolicitudAprobacionCRUDService.cambiar_estado(
                solicitud,
                SolicitudAprobacion.Estado.CANCELADA,
                evento=SolicitudAprobacionHistorial.Evento.CANCELADA,
                usuario=aprobador,
                observacion="Cancelada automaticamente: el documento ya no existe.",
            )
            return _documento_inexistente("aprobar")

        # #13 del plan: revalidar snapshot antes de aprobar -- recalcula y
        # compara contra el capturado al enviar. Si cambio, BLOQUEA (nunca
        # aprueba "a ciegas" un documento distinto al que se reviso). Solo
        # aplica si el snapshot fue capturado (dict no vacio) -- una
        # solicitud creada sin snapshot explicito no tiene nada que comparar.
        if solicitud.snapshot_financiero and entry.get("snapshot"):
            snapshot_actual = entry["snapshot"](objeto_actual)
            if snapshot_actual != solicitud.snapshot_financiero:
                return (
                    False,
                    {
                        "error": "documento_modificado",
                        "message": "El documento cambio despues de ser enviado a aprobacion. Debe revisarse y reenviarse.",
                    },
                    409,
                )

        ok, result, status_code = entry["aprobar"](solicitud.objeto_uuid, aprobador, observacion)
        if not ok:
            return False, result, status_code

        # El BusinessService del dominio (ej. RequisicionCompraBusinessService.
        # aprobar_requisicion()) ya cierra su propia SolicitudAprobacion
        # PENDIENTE como parte de la transicion real -- se re-verifica en vez
        # de volver a escribir siempre, para nunca duplicar el historial. Si
        # el dominio todavia no implementa ese cierre (fallback), se cierra
        # aqui.
        solicitud.refresh_from_db()
        if solicitud.estado == SolicitudAprobacion.Estado.PENDIENTE:
            SolicitudAprobacionCRUDService.cambiar_estado(
                solicitud,
                SolicitudAprobacion.Estado.APROBADA,
                evento=SolicitudAprobacionHistorial.Evento.APROBADA,
                usuario=aprobador,
                observacion=observacion,
            )
            solicitud.refresh_from_db()
        return True, solicitud, 200

    @staticmethod
    @transaction.atomic
    def devolver_para_correccion(
        solicitud_uuid: str, aprobador, comentario: str
    ) -> tuple[bool, Any, int]:
        """LOOP 2/3/8 del plan (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_
        LOOP.md): reemplaza al antiguo `rechazar()` -- "rechazar" definitivo
        queda fuera de V1 (#5 del plan). El comentario es obligatorio (#8) y
        queda en el historial append-only, nunca se sobrescribe."""
        if not (comentario or "").strip():
            return (
                False,
                {
                    "error": "comentario_requerido",
                    "message": "Debe indicar un comentario para devolver la solicitud a corrección.",
                },
                422,
            )

        solicitud = (
            SolicitudAprobacion.objects.select_for_update()
            .filter(
                uuid=solicitud_uuid,
            )
            .first()
        )
        if not solicitud:
            return (
                False,
                {"error": "solicitud_no_encontrada", "message": "La solicitud no existe."},
                404,
            )

        if solicitud.estado != SolicitudAprobacion.Estado.PENDIENTE:
            return _respuesta_si_ya_decidida(
                solicitud,
                repite=SolicitudAprobacion.Estado.DEVUELTA_CORRECCION,
                accion="devolver",
            )

        entry = TIPO_DOCUMENTO_REGISTRY.get(solicitud.tipo_documento)
        if not entry:
            return (
                False,
                {
                    "error": "tipo_documento_invalido",
                    "message": f"Tipo de documento no soportado: {solicitud.tipo_documento}.",
                },
                400,
            )

        # Mismo chequeo que en aprobar(): si el documento ya no existe, no
        # hay nada que devolver -- se cancela la solicitud en vez de fallar
        # con 404 y dejarla atascada en PENDIENTE para siempre.
        objeto_actual = entry["resolver"](solicitud.objeto_uuid)
        if not objeto_actual:
            SolicitudAprobacionCRUDService.cambiar_estado(
                solicitud,
                SolicitudAprobacion.Estado.CANCELADA,
                evento=SolicitudAprobacionHistorial.Evento.CANCELADA,
                usuario=aprobador,
                observacion="Cancelada automaticamente: el documento ya no existe.",
            )
            return _documento_inexistente("devolver")

        ok, result, status_code = entry["devolver_para_correccion"](
            solicitud.objeto_uuid, aprobador, comentario
        )
        if not ok:
            return False, result, status_code

        # Mismo criterio que en aprobar() -- evita duplicar el historial si
        # el dominio ya cerro su propia solicitud.
        solicitud.refresh_from_db()
        if solicitud.estado == SolicitudAprobacion.Estado.PENDIENTE:
            SolicitudAprobacionCRUDService.cambiar_estado(
                solicitud,
                SolicitudAprobacion.Estado.DEVUELTA_CORRECCION,
                evento=SolicitudAprobacionHistorial.Evento.DEVUELTA_CORRECCION,
                usuario=aprobador,
                observacion=comentario,
            )
            solicitud.refresh_from_db()
        return True, solicitud, 200
