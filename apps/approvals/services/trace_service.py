"""
ApprovalTraceService -- Fase 6 de PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md
(#16): servicio de SOLO LECTURA que construye la ruta visual (grafo +
timeline + resumen financiero) de una SolicitudAprobacion.

    Solicitud
      -> resolver documentos relacionados
      -> construir nodos
      -> construir relaciones
      -> calcular resumen
      -> retornar DTO

Nunca escribe en dominios ajenos -- solo resuelve, agrega y retorna un dict
plano (JSON-serializable) con el contrato exacto del plan:
{request, origin, nodes, relations, timeline, financial_summary, alerts}.

Tipos de documento soportados: REQUISICION (historico -- ya no se crean
solicitudes nuevas de este tipo, ver SolicitudAprobacion.TipoDocumento en
models.py) y ORDEN_COMPRA (el gate real desde 2026-10-06). Agregar
COTIZACION en el futuro es una rama nueva en `construir_trazabilidad()`,
sin tocar el contrato del DTO.

Sin API/UI todavia -- el grafo visual interactivo (nodos clicables que
abren cada documento via Offcanvas) es Fase 9, DEFERRED.
"""

from apps.approvals.models import SolicitudAprobacion
from apps.core.formatting import formatear_cop


def _serializar_solicitud(solicitud) -> dict:
    return {
        "uuid": str(solicitud.uuid),
        "tipo_documento": solicitud.tipo_documento,
        "estado": solicitud.estado,
        "prioridad": solicitud.prioridad,
        "solicitante": str(solicitud.solicitante) if solicitud.solicitante_id else None,
        "aprobador": str(solicitud.aprobador) if solicitud.aprobador_id else None,
        "fecha_envio": solicitud.fecha_envio.isoformat() if solicitud.fecha_envio else None,
        "fecha_decision": solicitud.fecha_decision.isoformat()
        if solicitud.fecha_decision
        else None,
        "comentario_devolucion": solicitud.comentario_devolucion,
        "observaciones": solicitud.observaciones,
    }


def _dto_vacio(solicitud) -> dict:
    return {
        "request": _serializar_solicitud(solicitud),
        "origin": None,
        "nodes": [],
        "relations": [],
        "timeline": [],
        "financial_summary": {},
        "alerts": [],
    }


class ApprovalTraceService:
    @staticmethod
    def construir_trazabilidad(solicitud: SolicitudAprobacion) -> dict:
        if solicitud.tipo_documento == SolicitudAprobacion.TipoDocumento.REQUISICION:
            return ApprovalTraceService._trazabilidad_requisicion(solicitud)
        if solicitud.tipo_documento == SolicitudAprobacion.TipoDocumento.ORDEN_COMPRA:
            return ApprovalTraceService._trazabilidad_orden_compra(solicitud)
        if solicitud.tipo_documento == SolicitudAprobacion.TipoDocumento.PROYECTO_INICIO:
            return ApprovalTraceService._trazabilidad_proyecto_inicio(solicitud)
        if solicitud.tipo_documento == SolicitudAprobacion.TipoDocumento.COTIZACION:
            return ApprovalTraceService._trazabilidad_cotizacion(solicitud)
        if solicitud.tipo_documento == SolicitudAprobacion.TipoDocumento.PAGO_NOMINA:
            return ApprovalTraceService._trazabilidad_pago_nomina(solicitud)
        if solicitud.tipo_documento == SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL:
            return ApprovalTraceService._trazabilidad_pago_nomina_individual(solicitud)
        if solicitud.tipo_documento == SolicitudAprobacion.TipoDocumento.PAGO_PROVEEDOR:
            return ApprovalTraceService._trazabilidad_pago_proveedor(solicitud)
        return _dto_vacio(solicitud)

    @staticmethod
    def _trazabilidad_pago_proveedor(solicitud: SolicitudAprobacion) -> dict:
        """Solicitud de pago a proveedor: nodo del pago pedido y su valor (el detalle esta en el snapshot)."""
        from apps.proveedores.models import SolicitudPagoProveedor

        dto = _dto_vacio(solicitud)
        pedido = (
            SolicitudPagoProveedor.objects.filter(uuid=solicitud.objeto_uuid)
            .select_related("proveedor")
            .first()
        )
        if not pedido:
            return dto
        nodo = {
            "tipo": "PAGO_PROVEEDOR",
            "uuid": str(pedido.uuid),
            "numero": f"Pago a {pedido.proveedor.razon_social}",
            "estado": pedido.estado,
            "valor": str(pedido.total),
            "fecha": pedido.datos.get("fecha"),
        }
        dto["nodes"].append(nodo)
        dto["origin"] = nodo
        dto["financial_summary"] = {
            "valor_pago": str(pedido.total),
            "proveedor": pedido.proveedor.razon_social,
            "facturas": len(pedido.datos.get("aplicaciones", [])),
        }
        return dto

    @staticmethod
    def _trazabilidad_orden_compra(solicitud: SolicitudAprobacion) -> dict:
        from apps.compras.models import OrdenCompra

        dto = _dto_vacio(solicitud)

        orden = (
            OrdenCompra.objects.filter(uuid=solicitud.objeto_uuid)
            .select_related("proveedor", "proyecto")
            .first()
        )
        if not orden:
            return dto

        nodo_oc = {
            "tipo": "ORDEN_COMPRA",
            "uuid": str(orden.uuid),
            "numero": orden.numero_documento,
            "estado": orden.estado,
            "valor": str(orden.total),
            "fecha": orden.fecha.isoformat() if orden.fecha else None,
        }
        dto["nodes"].append(nodo_oc)
        dto["origin"] = nodo_oc

        if orden.proyecto_id:
            proyecto = orden.proyecto
            nodo_proyecto = {
                "tipo": "PROYECTO",
                "uuid": str(proyecto.uuid),
                "numero": proyecto.nombre,
                "estado": proyecto.fase_actual,
                "valor": str(proyecto.valor_contrato_proyectado),
                "fecha": None,
            }
            dto["nodes"].append(nodo_proyecto)
            dto["relations"].append(
                {"from": nodo_proyecto["uuid"], "to": nodo_oc["uuid"], "tipo": "CONTEXTO"}
            )

        # Solicitudes de Compra de origen (N:N, ver OrdenCompraRequisicion) -- cada
        # una que no este APROBADA bloqueara la aprobacion real (ver
        # OrdenCompraBusinessService.aplicar_aprobacion_desde_centro()); se
        # alerta aqui ANTES de que el administrador intente aprobar.
        alerts = []
        from apps.compras.requisiciones.services.selectors import ESTADOS_DISPONIBLES_PARA_COMPRA

        estados_aprobados = {*ESTADOS_DISPONIBLES_PARA_COMPRA, "ATENDIDA"}
        for vinculo in orden.requisiciones_vinculadas.select_related("requisicion").all():
            requisicion = vinculo.requisicion
            nodo_requisicion = {
                "tipo": "REQUISICION",
                "uuid": str(requisicion.uuid),
                "numero": requisicion.numero_documento,
                "estado": requisicion.estado,
                "valor": str(requisicion.total_estimado),
                "fecha": requisicion.fecha_solicitud.isoformat()
                if requisicion.fecha_solicitud
                else None,
            }
            dto["nodes"].append(nodo_requisicion)
            dto["relations"].append(
                {"from": nodo_requisicion["uuid"], "to": nodo_oc["uuid"], "tipo": "GENERA"}
            )
            # Mismos estados que acepta cambiar_estado_orden_compra al aprobar: generar la orden
            # ya saca la solicitud de compra de APROBADA.
            if requisicion.estado not in estados_aprobados:
                alerts.append(
                    {
                        "nivel": "ROJO",
                        "mensaje": f"La solicitud de compra {requisicion.numero_documento} todavia no esta APROBADA -- bloqueara la aprobacion de esta orden.",
                    }
                )

        from apps.compras.services.control_costos_service import ControlCostosService

        control = ControlCostosService.evaluar(orden)
        for centro in control["controles"]:
            if centro["exceso"] > 0:
                alerts.append({"nivel": "ROJO", "mensaje": ControlCostosService.describir(centro)})
        if orden.nota_sobrecosto:
            alerts.append(
                {"nivel": "ROJO", "mensaje": f"Motivo del sobrecosto: {orden.nota_sobrecosto}"}
            )

        # Timeline: unica fuente real para Orden de Compra (no tiene su
        # propio historial append-only como Solicitud de Compra).
        dto["timeline"] = sorted(
            (
                {
                    "fuente": "SOLICITUD",
                    "evento": h.evento,
                    "estado_anterior": h.estado_anterior,
                    "estado_nuevo": h.estado_nuevo,
                    "usuario": str(h.usuario) if h.usuario_id else None,
                    "fecha": h.created_at.isoformat(),
                    "observacion": h.observacion,
                }
                for h in solicitud.historial.all()
            ),
            key=lambda e: e["fecha"],
        )

        dto["financial_summary"] = {
            "valor_orden": str(orden.total),
            "proveedor": orden.proveedor.razon_social if orden.proveedor_id else None,
            "cantidad_requisiciones": orden.requisiciones_vinculadas.count(),
        }
        dto["alerts"] = alerts
        return dto

    @staticmethod
    def _trazabilidad_requisicion(solicitud: SolicitudAprobacion) -> dict:
        from apps.compras.models import OrdenCompraRequisicion
        from apps.compras.requisiciones.models import RequisicionCompra
        from apps.compras.services.budget_control_service import (
            ProcurementBudgetControlService,
        )

        dto = _dto_vacio(solicitud)

        requisicion = (
            RequisicionCompra.objects.filter(
                uuid=solicitud.objeto_uuid,
            )
            .select_related("proyecto")
            .first()
        )
        if not requisicion:
            return dto

        nodo_requisicion = {
            "tipo": "REQUISICION",
            "uuid": str(requisicion.uuid),
            "numero": requisicion.numero_documento,
            "estado": requisicion.estado,
            "valor": str(requisicion.total_estimado),
            "fecha": requisicion.fecha_solicitud.isoformat()
            if requisicion.fecha_solicitud
            else None,
        }
        dto["nodes"].append(nodo_requisicion)
        dto["origin"] = nodo_requisicion

        # Cotizacion de origen (ver RequisicionCotizacion, tipo_relacion='ORIGEN').
        cotizacion = None
        vinculo_origen = (
            requisicion.cotizaciones_vinculadas.filter(tipo_relacion="ORIGEN")
            .select_related("cotizacion")
            .first()
        )
        if vinculo_origen:
            cotizacion = vinculo_origen.cotizacion
            nodo_cotizacion = {
                "tipo": "COTIZACION",
                "uuid": str(cotizacion.uuid),
                "numero": cotizacion.numero_cotizacion,
                "estado": cotizacion.estado,
                "valor": str(cotizacion.total_con_impuestos),
                "fecha": None,
            }
            dto["nodes"].append(nodo_cotizacion)
            dto["relations"].append(
                {"from": nodo_cotizacion["uuid"], "to": nodo_requisicion["uuid"], "tipo": "ORIGEN"}
            )

        # Proyecto (contexto, opcional).
        if requisicion.proyecto_id:
            proyecto = requisicion.proyecto
            nodo_proyecto = {
                "tipo": "PROYECTO",
                "uuid": str(proyecto.uuid),
                "numero": proyecto.nombre,
                "estado": proyecto.fase_actual,
                "valor": str(proyecto.valor_contrato_proyectado),
                "fecha": None,
            }
            dto["nodes"].append(nodo_proyecto)
            dto["relations"].append(
                {"from": nodo_proyecto["uuid"], "to": nodo_requisicion["uuid"], "tipo": "CONTEXTO"}
            )

        # Ordenes de Compra generadas (N:N, ver OrdenCompraRequisicion).
        for vinculo_oc in OrdenCompraRequisicion.objects.filter(
            requisicion=requisicion,
        ).select_related("orden_compra"):
            oc = vinculo_oc.orden_compra
            nodo_oc = {
                "tipo": "ORDEN_COMPRA",
                "uuid": str(oc.uuid),
                "numero": oc.numero_documento,
                "estado": oc.estado,
                "valor": str(vinculo_oc.monto_asignado),
                "fecha": oc.fecha.isoformat() if oc.fecha else None,
            }
            dto["nodes"].append(nodo_oc)
            dto["relations"].append(
                {"from": nodo_requisicion["uuid"], "to": nodo_oc["uuid"], "tipo": "GENERA"}
            )

        # Timeline: merge de 2 fuentes reales de historial append-only, sin
        # inventar un tercer modelo de eventos.
        eventos = []
        for h in solicitud.historial.all():
            eventos.append(
                {
                    "fuente": "SOLICITUD",
                    "evento": h.evento,
                    "estado_anterior": h.estado_anterior,
                    "estado_nuevo": h.estado_nuevo,
                    "usuario": str(h.usuario) if h.usuario_id else None,
                    "fecha": h.created_at.isoformat(),
                    "observacion": h.observacion,
                }
            )
        for h in requisicion.historial_estados.all():
            eventos.append(
                {
                    "fuente": "REQUISICION",
                    "evento": h.estado_nuevo,
                    "estado_anterior": h.estado_anterior,
                    "estado_nuevo": h.estado_nuevo,
                    "usuario": str(h.usuario) if h.usuario_id else None,
                    "fecha": h.created_at.isoformat(),
                    "observacion": h.comentario,
                }
            )
        dto["timeline"] = sorted(eventos, key=lambda e: e["fecha"])

        # Resumen financiero (#17 del plan) -- unica fuente de calculo real:
        # ProcurementBudgetControlService, nunca reimplementado aqui.
        saldo_requisicion = ProcurementBudgetControlService.obtener_saldo_requisicion(requisicion)
        resumen = {
            "valor_requisicion": str(requisicion.total_estimado),
            "comprometido_requisicion": str(requisicion.total_estimado - saldo_requisicion),
            "saldo_requisicion": str(saldo_requisicion),
        }
        alerts = []
        if saldo_requisicion < 0:
            alerts.append(
                {
                    "nivel": "ROJO",
                    "mensaje": f"Las ordenes de compra generadas superan el valor estimado de la solicitud de compra en {formatear_cop(-saldo_requisicion)}.",
                }
            )
        if cotizacion:
            saldo_cotizacion = ProcurementBudgetControlService.obtener_saldo_cotizacion(cotizacion)
            resumen["valor_cotizacion"] = str(cotizacion.total_con_impuestos)
            resumen["saldo_cotizacion"] = str(saldo_cotizacion)
            if saldo_cotizacion < 0:
                alerts.append(
                    {
                        "nivel": "ROJO",
                        "mensaje": f"Las solicitudes de compra de la cotizacion {cotizacion.numero_cotizacion} superan el valor autorizado en {formatear_cop(-saldo_cotizacion)}.",
                    }
                )
        dto["financial_summary"] = resumen
        dto["alerts"] = alerts

        return dto

    @staticmethod
    def _trazabilidad_proyecto_inicio(solicitud: SolicitudAprobacion) -> dict:
        """LOOP 6 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md): gap
        real encontrado en LOOP 1 -- PROYECTO_INICIO ya existia en el
        registry desde antes de este plan, pero nunca tuvo su propia rama
        aqui (caia en _dto_vacio()). El resumen financiero reutiliza
        ProyectoInicioResumenService.calcular_resumen() -- unica fuente de
        calculo real, nunca reimplementado aqui (mismo criterio que las
        otras ramas de este servicio)."""
        from apps.proyectos.models import Proyecto
        from apps.proyectos.services.inicio_service import ProyectoInicioResumenService

        dto = _dto_vacio(solicitud)

        proyecto = Proyecto.objects.filter(uuid=solicitud.objeto_uuid).first()
        if not proyecto:
            return dto

        nodo_proyecto = {
            "tipo": "PROYECTO",
            "uuid": str(proyecto.uuid),
            "numero": proyecto.nombre,
            "estado": proyecto.fase_actual,
            "valor": str(proyecto.valor_contrato_proyectado or 0),
            "fecha": proyecto.fecha_inicio.isoformat() if proyecto.fecha_inicio else None,
        }
        dto["nodes"].append(nodo_proyecto)
        dto["origin"] = nodo_proyecto

        resumen = ProyectoInicioResumenService.calcular_resumen(proyecto)
        dto["financial_summary"] = {
            "valor_vendido_subtotal": resumen["facturas_venta"]["valor_vendido_subtotal"],
            "total_cotizado": resumen["cotizaciones_costo"]["total"],
            "total_invertido": resumen["inversion_real"]["total"],
            "resultado_inversion": resumen["viabilidad"]["resultado_inversion"],
        }
        dto["alerts"] = []
        return dto

    @staticmethod
    def _trazabilidad_cotizacion(solicitud: SolicitudAprobacion) -> dict:
        """LOOP 5: gap encontrado al cerrar LOOP 6 -- COTIZACION tampoco
        tenia rama propia (mismo _dto_vacio() de PROYECTO_INICIO)."""
        from apps.cotizaciones.models import Cotizacion

        dto = _dto_vacio(solicitud)

        cotizacion = (
            Cotizacion.objects.filter(uuid=solicitud.objeto_uuid).select_related("cliente").first()
        )
        if not cotizacion:
            return dto

        nodo_cotizacion = {
            "tipo": "COTIZACION",
            "uuid": str(cotizacion.uuid),
            "numero": cotizacion.numero_cotizacion,
            "estado": cotizacion.estado,
            "valor": str(cotizacion.total_con_impuestos),
            "fecha": cotizacion.fecha_emision.isoformat() if cotizacion.fecha_emision else None,
        }
        dto["nodes"].append(nodo_cotizacion)
        dto["origin"] = nodo_cotizacion

        dto["financial_summary"] = {
            "valor_cotizacion": str(cotizacion.total_con_impuestos),
            "cliente_nombre": cotizacion.destinatario_nombre or None,
            "cantidad_lineas": cotizacion.items.count(),
        }
        dto["alerts"] = []
        return dto

    @staticmethod
    def _trazabilidad_pago_nomina(solicitud: SolicitudAprobacion) -> dict:
        """LOOP 8: gap encontrado al cerrar LOOP 6 -- PAGO_NOMINA tampoco
        tenia rama propia."""
        from django.db.models import Count, Sum

        from apps.empleados.models import PeriodoNomina

        dto = _dto_vacio(solicitud)

        periodo = PeriodoNomina.objects.filter(uuid=solicitud.objeto_uuid).first()
        if not periodo:
            return dto

        agregados = periodo.devengos.filter(anulado=False).aggregate(
            neto_total=Sum("neto_pagar"), empleados_count=Count("id")
        )
        nodo_periodo = {
            "tipo": "PAGO_NOMINA",
            "uuid": str(periodo.uuid),
            "numero": periodo.periodo_mes,
            "estado": periodo.estado,
            "valor": str(agregados["neto_total"] or 0),
            "fecha": periodo.fecha_pago.isoformat() if periodo.fecha_pago else None,
        }
        dto["nodes"].append(nodo_periodo)
        dto["origin"] = nodo_periodo

        dto["financial_summary"] = {
            "neto_total": str(agregados["neto_total"] or 0),
            "empleados_count": agregados["empleados_count"] or 0,
        }
        # G7-02 / G5-01: avisa ANTES de aprobar si se le pagaria a quien ya estaba retirado.
        from apps.approvals.services.business_service import devengos_posteriores_al_retiro

        dto["alerts"] = [
            {
                "nivel": "ROJO",
                "mensaje": (
                    f"{nombre} se retiro el {retiro:%d/%m/%Y} y este periodo le paga "
                    f"{formatear_cop(neto)} con fecha {pago:%d/%m/%Y}."
                ),
            }
            for nombre, retiro, pago, neto in devengos_posteriores_al_retiro(periodo.devengos.all())
        ]
        return dto

    @staticmethod
    def _trazabilidad_pago_nomina_individual(solicitud: SolicitudAprobacion) -> dict:
        """Devengo individual enviado a revision (sin rama propia hasta la auditoria de approvals)."""
        from apps.empleados.models import Devengo

        dto = _dto_vacio(solicitud)

        devengo = (
            Devengo.objects.filter(uuid=solicitud.objeto_uuid).select_related("empleado").first()
        )
        if not devengo:
            return dto

        nodo = {
            "tipo": "PAGO_NOMINA_INDIVIDUAL",
            "uuid": str(devengo.uuid),
            "numero": f"{devengo.periodo_mes} · {devengo.empleado.nombre_completo}",
            "estado": devengo.estado_pago,
            "valor": str(devengo.neto_pagar or 0),
            "fecha": devengo.fecha_pago.isoformat() if devengo.fecha_pago else None,
        }
        dto["nodes"].append(nodo)
        dto["origin"] = nodo

        dto["financial_summary"] = {
            "neto_pagar": str(devengo.neto_pagar or 0),
            "periodo_mes": devengo.periodo_mes,
            "empleado_nombre": devengo.empleado.nombre_completo,
        }
        if devengo.anulado:
            dto["alerts"] = ["El devengo esta anulado."]
        else:
            from apps.approvals.services.business_service import devengos_posteriores_al_retiro

            dto["alerts"] = [
                {
                    "nivel": "ROJO",
                    "mensaje": (
                        f"{nombre} se retiro el {retiro:%d/%m/%Y} y este pago es del "
                        f"{pago:%d/%m/%Y}."
                    ),
                }
                for nombre, retiro, pago, _neto in devengos_posteriores_al_retiro(
                    type(devengo).objects.filter(pk=devengo.pk)
                )
            ]
        return dto
