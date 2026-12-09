import logging
import uuid as uuid_lib
from decimal import Decimal
from typing import Any

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.compras.models import PlantillaOrdenCompra
from apps.compras.requisiciones.models import (
    RequisicionCompra,
    RequisicionCotizacion,
    RequisicionDocumento,
    RequisicionFactura,
)
from apps.compras.requisiciones.services.crud_service import RequisicionCompraCRUDService
from apps.compras.services.business_service import OrdenCompraBusinessService
from apps.compras.services.gobernanza_service import reglas_del_documento
from apps.core.formatting import formatear_cop
from apps.core.tipos_suministro import TIPOS_SUMINISTRO

logger = logging.getLogger(__name__)


class RequisicionCompraBusinessService:
    """
    Logica de negocio para Solicitudes de Compra: maquina de estados,
    DSV, y orquestacion de la generacion de OrdenCompra a partir de una
    solicitud de compra APROBADA. Ver docs/compras/REQUISICIONES_DESIGN.md.
    """

    # Ver docs/compras/REQUISICIONES_DESIGN.md #4. EN_PROCESO_COMPRA/
    # PARCIALMENTE_ATENDIDA/ATENDIDA son derivados por recalcular_estado(),
    # nunca disparados manualmente por el usuario -- por eso no aparecen
    # como destino de una transicion "manual" salvo el self-loop.
    TRANSICIONES_VALIDAS = {
        "BORRADOR": {"BORRADOR", "PENDIENTE_APROBACION", "CANCELADA"},
        "PENDIENTE_APROBACION": {"PENDIENTE_APROBACION", "APROBADA", "RECHAZADA"},
        "APROBADA": {"APROBADA", "EN_PROCESO_COMPRA", "CANCELADA"},
        "EN_PROCESO_COMPRA": {
            "EN_PROCESO_COMPRA",
            "PARCIALMENTE_ATENDIDA",
            "ATENDIDA",
            "CANCELADA",
        },
        "PARCIALMENTE_ATENDIDA": {"PARCIALMENTE_ATENDIDA", "ATENDIDA", "CANCELADA"},
        "ATENDIDA": {"ATENDIDA"},
        "RECHAZADA": {"RECHAZADA"},
        "CANCELADA": {"CANCELADA"},
    }

    ESTADOS_CON_ORDENES_PERMITIDAS = {"APROBADA", "EN_PROCESO_COMPRA", "PARCIALMENTE_ATENDIDA"}
    # Una solicitud de compra rechazada o cancelada pierde su vinculo con la cotizacion (decision del usuario
    # 2026-11-30).
    ESTADOS_SIN_COTIZACION = {"RECHAZADA", "CANCELADA"}

    @staticmethod
    def _obtener_entidad_por_id_o_uuid(model_class, lookup_value):
        """Mismo helper DSV anti-IDOR que OrdenCompraBusinessService (cada
        business_service de este proyecto lo mantiene autocontenido -- ver
        arquitectura Zero-Coupling de apps.proyectos.models)."""
        if not lookup_value:
            return None
        if isinstance(lookup_value, model_class):
            return lookup_value
        if isinstance(lookup_value, uuid_lib.UUID):
            return model_class.objects.filter(uuid=lookup_value).first()

        is_uuid = False
        if isinstance(lookup_value, str) and len(lookup_value) >= 32:
            try:
                uuid_lib.UUID(str(lookup_value))
                is_uuid = True
            except ValueError, TypeError:
                pass

        if is_uuid:
            return model_class.objects.filter(uuid=lookup_value).first()
        try:
            return model_class.objects.filter(id=int(lookup_value)).first()
        except ValueError, TypeError:
            return None

    @staticmethod
    def _validar_cotizacion(cotizacion, cliente=None):
        """Regla compartida por `crear_requisicion()` y `vincular_cotizacion()`.

        Una cotizacion puede tener varias requisiciones (decision del usuario 2026-11-30). Solo se
        exige que, si la cotizacion tiene Cliente, sea el de la requisicion: nunca se reasigna el
        Cliente automaticamente (la fuente de verdad es el elegido en Informacion General)."""
        if cliente is not None and cotizacion.cliente_id and cotizacion.cliente_id != cliente.id:
            raise ValidationError(
                {
                    "cotizacion": "La cotización seleccionada pertenece a un cliente diferente al cliente de la solicitud de compra."
                }
            )
        return cotizacion

    # ==================================================================
    # CRUD orquestado (DSV)
    # ==================================================================

    @staticmethod
    @transaction.atomic
    def crear_requisicion(
        data: dict, items_data: list, sede: Any, solicitante: Any
    ) -> tuple[bool, Any, int]:
        """Crea la solicitud de compra con el numero que asigna su plantilla. Si algo falla se deshace
        todo, tambien el consecutivo reservado: un intento rechazado no gasta numeros."""
        ok, resultado, codigo = RequisicionCompraBusinessService._crear_requisicion(
            data, items_data, sede, solicitante
        )
        if not ok:
            transaction.set_rollback(True)
        return ok, resultado, codigo

    @staticmethod
    @transaction.atomic
    def _crear_requisicion(
        data: dict, items_data: list, sede: Any, solicitante: Any
    ) -> tuple[bool, Any, int]:
        """Orquesta la creacion de una RequisicionCompra. `sede` y
        `solicitante` son parametros explicitos (ADR-003 / mismo criterio
        que OrdenCompraBusinessService.crear_orden_compra) -- nunca
        re-derivados dentro de esta capa.

        Decision explicita del usuario (2026-09-26): la Cotizacion de origen
        pasa a ser OBLIGATORIA al crear -- ya no es solo trazabilidad
        opcional (contrasta con vincular_cotizacion(), que sigue existiendo
        para vincular cotizaciones ADICIONALES despues de creada). Se valida
        y se vincula (RequisicionCotizacion, tipo_relacion='ORIGEN',
        es_principal=True) dentro de la misma transaccion atomica que la
        creacion: si la cotizacion no es valida, no se crea nada."""
        try:
            if sede is None:
                return (
                    False,
                    {
                        "error": "sede_requerida",
                        "message": "No hay ninguna Sede registrada.",
                    },
                    422,
                )
            if solicitante is None:
                return (
                    False,
                    {
                        "error": "solicitante_requerido",
                        "message": "No se pudo determinar el perfil del usuario solicitante.",
                    },
                    422,
                )

            data = dict(data)
            data["solicitante"] = solicitante

            # DSV: Plantilla de Numeracion (OBLIGATORIA -- PLAN_NUEVA_
            # REQUISICION_NUMERACION_CLIENTE_COTIZACIONES.md Fase B). La
            # resolucion/DSV de la plantilla y la asignacion atomica del
            # consecutivo son UNA sola operacion en
            # OrdenCompraBusinessService._dsv_y_asignar_plantilla() (motor
            # compartido con OrdenCompra, select_for_update + F()+1) --
            # nunca se separan en dos pasos.
            plantilla_raw = data.pop("plantilla", None) or data.pop("plantilla_uuid", None)
            if not plantilla_raw:
                return (
                    False,
                    {
                        "error": "plantilla_requerida",
                        "message": "Debe seleccionar la plantilla de numeracion de esta solicitud de compra.",
                    },
                    422,
                )
            plantilla, numero_documento, consecutivo = (
                OrdenCompraBusinessService._dsv_y_asignar_plantilla(
                    plantilla_raw,
                    tipo_documento_esperado=PlantillaOrdenCompra.TipoDocumento.REQUISICION,
                )
            )
            data["plantilla"] = plantilla
            data["numero_documento"] = numero_documento
            data["consecutivo"] = consecutivo

            # DSV: Cliente (OBLIGATORIO -- Fase C del mismo plan). FK real
            # (nunca snapshot), mismo helper DSV que el resto de esta
            # funcion.
            from apps.clientes.models import Cliente

            cliente_raw = data.pop("cliente", None) or data.pop("cliente_uuid", None)
            if not cliente_raw:
                return (
                    False,
                    {
                        "error": "cliente_requerido",
                        "message": "Debe seleccionar el cliente de esta solicitud de compra.",
                    },
                    422,
                )
            cliente = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
                Cliente, cliente_raw
            )
            if not cliente:
                return (
                    False,
                    {
                        "error": "cliente_invalido",
                        "message": "El cliente especificado no es valido.",
                    },
                    400,
                )
            data["cliente"] = cliente

            # DSV: Cotizaciones (0..N, ninguna obligatoria -- PLAN_NUEVA_
            # REQUISICION_FORMULARIO.md #1, revierte la decision del
            # 2026-09-26 "cotizacion de origen obligatoria"). Cada una se
            # revalida con select_for_update() + coherencia de Cliente via
            # el helper compartido con vincular_cotizacion() (#2/#3 del
            # mismo documento) -- se resuelven y validan ANTES de crear la
            # Requisicion (fail fast, nunca queda una Solicitud de Compra creada
            # con una cotizacion invalida a medias).
            from apps.cotizaciones.models import Cotizacion

            cotizaciones_raw = data.pop("cotizaciones", None) or []
            cotizaciones_validadas = []
            for cotizacion_raw in cotizaciones_raw:
                cot = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
                    Cotizacion, cotizacion_raw
                )
                if not cot:
                    return (
                        False,
                        {
                            "error": "cotizacion_invalida",
                            "message": f"La cotización {cotizacion_raw} no es válida.",
                        },
                        400,
                    )
                cot = RequisicionCompraBusinessService._validar_cotizacion(cot, cliente)
                cotizaciones_validadas.append(cot)

            # DSV: Area (opcional, misma regla sede/area que Compras)
            area_raw = data.get("area") or data.get("area_uuid")
            if area_raw:
                from apps.empresa.models import Area

                area = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
                    Area, area_raw
                )
                if not area:
                    return (
                        False,
                        {
                            "error": "area_invalida",
                            "message": "El area especificada no es valida.",
                        },
                        400,
                    )
                if area.sede_id != sede.id:
                    return (
                        False,
                        {
                            "error": "area_invalida",
                            "message": "El area especificada no pertenece a la sede de esta solicitud de compra.",
                        },
                        400,
                    )
                data.pop("area_uuid", None)
                data["area"] = area
            else:
                data.pop("area_uuid", None)
                data["area"] = None

            # DSV: Proyecto (opcional)
            proyecto_raw = data.get("proyecto") or data.get("proyecto_uuid")
            if proyecto_raw:
                from apps.proyectos.models import Proyecto

                proyecto = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
                    Proyecto, proyecto_raw
                )
                if not proyecto:
                    return (
                        False,
                        {
                            "error": "proyecto_invalido",
                            "message": "El proyecto especificado no es valido.",
                        },
                        400,
                    )
                data.pop("proyecto_uuid", None)
                data["proyecto"] = proyecto
            else:
                data.pop("proyecto_uuid", None)
                data["proyecto"] = None

            # DSV: Responsable de Aprobacion (opcional)
            from apps.perfil.models import Perfil

            resp_raw = data.get("responsable_aprobacion") or data.get("responsable_aprobacion_uuid")
            if resp_raw:
                responsable = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
                    Perfil, resp_raw
                )
                if not responsable:
                    return (
                        False,
                        {
                            "error": "responsable_invalido",
                            "message": "El responsable de aprobacion especificado no es valido.",
                        },
                        400,
                    )
                data.pop("responsable_aprobacion_uuid", None)
                data["responsable_aprobacion"] = responsable
            else:
                data.pop("responsable_aprobacion_uuid", None)
                data["responsable_aprobacion"] = None

            requisicion = RequisicionCompraCRUDService.crear_requisicion(data, items_data, sede)

            # La primera cotizacion vinculada con exito queda tipo_relacion=
            # 'ORIGEN' (compatibilidad con el snapshot de Aprobaciones y
            # `cotizacion_origen_numero` del serializer, ambos fuera de
            # alcance de este plan) -- el resto 'CONTEXTO'. Si no se
            # vinculo ninguna, no hay ORIGEN (ya manejado por esos lectores
            # con `.first()` -> None).
            for idx, cot in enumerate(cotizaciones_validadas):
                RequisicionCotizacion.objects.create(
                    requisicion=requisicion,
                    cotizacion=cot,
                    tipo_relacion="ORIGEN" if idx == 0 else "CONTEXTO",
                    es_principal=(idx == 0),
                )

            # Hallazgo real (2026-09-25, pedido explicito del usuario): si la
            # requisicion nace con un Proyecto, se intenta encontrar y
            # vincular automaticamente su Cotizacion/Factura de origen
            # (trazabilidad de solo lectura, ver
            # _sincronizar_trazabilidad_desde_proyecto) -- best-effort,
            # nunca bloquea la creacion de la solicitud de compra si no se
            # encuentra nada o si algo falla en la resolucion.
            if requisicion.proyecto_id:
                try:
                    RequisicionCompraBusinessService._sincronizar_trazabilidad_desde_proyecto(
                        requisicion
                    )
                except Exception as exc:
                    logger.warning(
                        "[RequisicionBS] No se pudo sincronizar trazabilidad desde proyecto para requisicion id=%s: %s",
                        requisicion.id,
                        exc,
                    )

            return True, requisicion, 201
        except ValidationError as e:
            return False, e.detail, 400
        except Exception as e:
            logger.error(f"Error en crear_requisicion: {e}", exc_info=True)
            return False, {"detail": f"Error interno del servidor: {str(e)}"}, 500

    @staticmethod
    @transaction.atomic
    def actualizar_requisicion(
        requisicion_uuid: str, data: dict, items_data: list
    ) -> tuple[bool, Any, int]:
        try:
            requisicion = RequisicionCompra.objects.filter(uuid=requisicion_uuid).first()
            if not requisicion:
                return (
                    False,
                    {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                    404,
                )

            data = dict(data)
            if "proyecto" in data or "proyecto_uuid" in data:
                proyecto_raw = data.get("proyecto") or data.get("proyecto_uuid")
                if proyecto_raw:
                    from apps.proyectos.models import Proyecto

                    proyecto = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
                        Proyecto, proyecto_raw
                    )
                    if not proyecto:
                        return (
                            False,
                            {
                                "error": "proyecto_invalido",
                                "message": "El proyecto especificado no es valido.",
                            },
                            400,
                        )
                    data.pop("proyecto_uuid", None)
                    data["proyecto"] = proyecto
                else:
                    data.pop("proyecto_uuid", None)
                    data["proyecto"] = None

            # Cliente: editable en BORRADOR (documento original #13), pero a
            # diferencia de Proyecto es OBLIGATORIO -- nunca se acepta
            # vaciarlo via PATCH, solo reemplazarlo por otro Cliente valido.
            if "cliente" in data or "cliente_uuid" in data:
                cliente_raw = data.get("cliente") or data.get("cliente_uuid")
                if not cliente_raw:
                    return (
                        False,
                        {
                            "error": "cliente_requerido",
                            "message": "El cliente es obligatorio, no se puede dejar vacio.",
                        },
                        422,
                    )
                from apps.clientes.models import Cliente

                cliente = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
                    Cliente, cliente_raw
                )
                if not cliente:
                    return (
                        False,
                        {
                            "error": "cliente_invalido",
                            "message": "El cliente especificado no es valido.",
                        },
                        400,
                    )
                data.pop("cliente_uuid", None)
                data["cliente"] = cliente

            requisicion = RequisicionCompraCRUDService.actualizar_requisicion(
                requisicion, data, items_data
            )
            return True, requisicion, 200
        except ValidationError as e:
            return False, e.detail, 400
        except Exception as e:
            logger.error(f"Error en actualizar_requisicion: {e}", exc_info=True)
            return False, {"detail": f"Error interno del servidor: {str(e)}"}, 500

    # ==================================================================
    # Maquina de estados
    # ==================================================================

    @staticmethod
    @transaction.atomic
    def _transicionar(
        requisicion_uuid: str,
        nuevo_estado: str,
        *,
        usuario=None,
        comentario: str = "",
    ) -> tuple[bool, Any, int]:
        requisicion = (
            RequisicionCompra.objects.select_for_update().filter(uuid=requisicion_uuid).first()
        )
        if not requisicion:
            return (
                False,
                {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                404,
            )

        actual = requisicion.estado
        if nuevo_estado == actual:
            return True, requisicion, 200

        permitidos = RequisicionCompraBusinessService.TRANSICIONES_VALIDAS.get(actual, set())
        if nuevo_estado not in permitidos:
            return (
                False,
                {
                    "error": "transicion_invalida",
                    "message": f"No se puede pasar de '{actual}' a '{nuevo_estado}'. Transiciones validas: {sorted(permitidos) or 'ninguna'}.",
                },
                400,
            )

        requisicion = RequisicionCompraCRUDService.cambiar_estado(
            requisicion,
            nuevo_estado,
            usuario=usuario,
            comentario=comentario,
        )
        if nuevo_estado in RequisicionCompraBusinessService.ESTADOS_SIN_COTIZACION:
            RequisicionCompraCRUDService.desvincular_cotizaciones(requisicion)
        return True, requisicion, 200

    @staticmethod
    @transaction.atomic
    def enviar_a_aprobacion(requisicion_uuid: str, usuario=None) -> tuple[bool, Any, int]:
        """Fase 5 de PLAN_CENTRO_APROBACIONES_DASHBOARD_COMPRAS.md (#11):
        BORRADOR -> Enviar -> PENDIENTE_APROBACION.

        CORRECCION 2026-10-06 (pedido explicito del usuario): este metodo ya
        NO crea una SolicitudAprobacion -- el documento que el administrador
        autoriza desde el Centro de Aprobaciones del Dashboard es la Orden
        de Compra (ver OrdenCompraBusinessService.cambiar_estado_orden_compra()),
        no la Solicitud de Compra. La aprobacion de la Solicitud de Compra sigue siendo un
        paso real del flujo de Compras (aprobar_requisicion()/
        rechazar_requisicion(), mismo permiso de siempre), simplemente ya no
        aparece en el Dashboard."""
        requisicion = RequisicionCompra.objects.filter(uuid=requisicion_uuid).first()
        if not requisicion:
            return (
                False,
                {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                404,
            )
        if not (requisicion.justificacion or "").strip():
            return (
                False,
                {
                    "error": "justificacion_requerida",
                    "message": "La justificacion es obligatoria para enviar la solicitud de compra a aprobacion.",
                },
                422,
            )

        # Decision del usuario 2026-12-08: opcion de cada plantilla; no aplica al ADMIN.
        if (
            getattr(getattr(usuario, "user", None), "rol", None) != "ADMIN"
            and reglas_del_documento(requisicion).flag("reglas", "cotizacion_obligatoria")
            and not requisicion.cotizaciones_vinculadas.exists()
        ):
            return (
                False,
                {
                    "error": "cotizacion_requerida",
                    "message": "La plantilla exige asociar una cotización antes de enviar a aprobación.",
                },
                422,
            )

        ok, resultado, codigo = RequisicionCompraBusinessService._transicionar(
            requisicion_uuid,
            RequisicionCompra.Estado.PENDIENTE_APROBACION,
            usuario=usuario,
        )
        if ok and getattr(getattr(usuario, "user", None), "rol", None) == "OPERADOR":
            return RequisicionCompraBusinessService._aprobar_por_tope(resultado, usuario)
        return ok, resultado, codigo

    @staticmethod
    def _tope(requisicion) -> tuple[Decimal, bool]:
        """(tope de la plantilla, si la solicitud de compra cabe en el con todas sus lineas valoradas)."""
        tope = reglas_del_documento(requisicion).dec("reglas", "tope_aprobacion_automatica")
        dentro = bool(
            tope > 0
            and 0 < requisicion.total_estimado <= tope
            and not requisicion.items.filter(total_estimado__lte=0).exists()
        )
        return tope, dentro

    @staticmethod
    def _incumplimientos(requisicion) -> list[str]:
        """Lo que impide la aprobacion automatica ademas del tope (categorias y valor cotizado). No bloquea:
        la solicitud de compra queda pendiente y la aprueba un ADMIN."""
        reglas = reglas_del_documento(requisicion)
        motivos = []
        permitidas = reglas.lista("reglas", "categorias_permitidas")
        if permitidas:
            fuera = {i.categoria_recurso for i in requisicion.items.all()} - set(permitidas)
            if fuera:
                nombres = dict(TIPOS_SUMINISTRO)
                texto = ", ".join(sorted(nombres.get(c, "sin categoría") for c in fuera))
                motivos.append(
                    f"Hay líneas de categorías que la plantilla no aprueba sola: {texto}."
                )
        if reglas.flag("reglas", "controlar_valor_cotizacion"):
            cotizado = sum(
                (
                    v.cotizacion.total_con_impuestos or Decimal("0")
                    for v in requisicion.cotizaciones_vinculadas.select_related("cotizacion")
                ),
                Decimal("0"),
            )
            tolerancia = reglas.dec("reglas", "tolerancia_sobrecosto_pct")
            maximo = cotizado * (1 + tolerancia / 100)
            if cotizado <= 0:
                motivos.append("No hay una cotización con valor contra la cual comparar.")
            elif requisicion.total_estimado > maximo:
                motivos.append(
                    f"El total ({formatear_cop(requisicion.total_estimado)}) supera lo cotizado "
                    f"({formatear_cop(cotizado)}) más la tolerancia de {tolerancia.normalize():f} %."
                )
        return motivos

    @staticmethod
    def indicadores_aprobacion(requisicion, rol: str | None) -> dict:
        """Lo que se muestra antes de «Enviar a aprobacion»: mismas reglas que aplica el envio."""
        tope, dentro = RequisicionCompraBusinessService._tope(requisicion)
        tiene = requisicion.cotizaciones_vinculadas.exists()
        exige = reglas_del_documento(requisicion).flag("reglas", "cotizacion_obligatoria")
        bloqueada = exige and not tiene and rol != "ADMIN"
        motivos = RequisicionCompraBusinessService._incumplimientos(requisicion)
        if rol == "OPERADOR" and dentro and not bloqueada and not motivos:
            boton = "Aprobar y habilitar para compra"
        elif rol == "OPERADOR" and tope > 0:
            boton = "Enviar a aprobación de gerencia"
        else:
            boton = "Enviar a Aprobación"
        return {
            "tiene_cotizacion": tiene,
            "exige_cotizacion": exige,
            "bloqueada": bloqueada,
            "tope": tope,
            "dentro_del_tope": dentro,
            "incumplimientos": motivos,
            "boton": boton,
        }

    @staticmethod
    def _aprobar_por_tope(requisicion, usuario) -> tuple[bool, Any, int]:
        """Decision del usuario 2026-12-08: con tope en su plantilla (copia del documento), la solicitud de compra
        de un OPERADOR que no lo supera se aprueba sola; sin tope, o con alguna linea sin valor (el total
        no es confiable), la aprueba un ADMIN."""
        tope, dentro = RequisicionCompraBusinessService._tope(requisicion)
        if not dentro or RequisicionCompraBusinessService._incumplimientos(requisicion):
            return True, requisicion, 200
        return RequisicionCompraBusinessService.aprobar_requisicion(
            str(requisicion.uuid),
            usuario,
            f"Aprobada automáticamente: no supera el tope de la plantilla (${tope:,.0f}).",
        )

    @staticmethod
    def _cerrar_solicitud_aprobacion_si_existe(
        requisicion, nuevo_estado: str, usuario, observacion: str = ""
    ):
        """Fase 5 (#26/#28 del plan): si esta solicitud de compra tiene una
        SolicitudAprobacion PENDIENTE (creada por enviar_a_aprobacion()), se
        cierra aqui mismo. Import local (Solicitudes de Compra -> Approvals, nunca
        al reves) -- si la app Approvals no esta disponible por alguna
        razon, no bloquea la transicion real del dominio (best-effort,
        igual criterio que _sincronizar_trazabilidad_desde_proyecto).

        CORRECCION 2026-10-06: enviar_a_aprobacion() ya no crea
        SolicitudAprobacion de tipo REQUISICION, asi que en la practica este
        metodo nunca encuentra nada que cerrar (la query de abajo no
        devuelve filas) -- se conserva solo para cerrar correctamente
        solicitudes REQUISICION historicas que hayan quedado PENDIENTE desde
        antes de este cambio, sin necesidad de una migracion de datos."""

        try:
            from apps.approvals.models import (
                SolicitudAprobacion,
                SolicitudAprobacionHistorial,
            )
            from apps.approvals.services.crud_service import SolicitudAprobacionCRUDService

            solicitud = (
                SolicitudAprobacion.objects.select_for_update()
                .filter(
                    tipo_documento=SolicitudAprobacion.TipoDocumento.REQUISICION,
                    objeto_uuid=requisicion.uuid,
                    estado=SolicitudAprobacion.Estado.PENDIENTE,
                )
                .first()
            )
            if solicitud:
                # nuevo_estado es vocabulario PROPIO de Solicitud de Compra
                # ("APROBADA"/"RECHAZADA", #2.1 del plan) -- se traduce al
                # vocabulario del motor (LOOP 2: RECHAZADA ya no existe ahi,
                # es DEVUELTA_CORRECCION).
                es_aprobada = nuevo_estado == SolicitudAprobacion.Estado.APROBADA
                estado_motor = (
                    SolicitudAprobacion.Estado.APROBADA
                    if es_aprobada
                    else SolicitudAprobacion.Estado.DEVUELTA_CORRECCION
                )
                evento = (
                    SolicitudAprobacionHistorial.Evento.APROBADA
                    if es_aprobada
                    else SolicitudAprobacionHistorial.Evento.DEVUELTA_CORRECCION
                )
                SolicitudAprobacionCRUDService.cambiar_estado(
                    solicitud,
                    estado_motor,
                    evento=evento,
                    usuario=usuario,
                    observacion=observacion,
                )
        except Exception as exc:
            logger.warning(
                "[RequisicionBS] No se pudo cerrar la SolicitudAprobacion de la solicitud de compra id=%s: %s",
                requisicion.id,
                exc,
            )

    @staticmethod
    def aplicar_politica_de_aprobacion(requisicion: RequisicionCompra, perfil) -> RequisicionCompra:
        """
        Politica del usuario (2026-10-24, memoria.md): la solicitud de compra que crea un ADMIN queda APROBADA sola (pasa por enviar_a_aprobacion y
        aprobar_requisicion); la de un OPERADOR se envia a aprobacion y la aprueba un ADMIN con la accion `aprobar`.
        Un fallo no deshace la creacion: queda en BORRADOR con la advertencia en `requisicion._advertencias`.
        """
        rol = getattr(getattr(perfil, "user", None), "rol", None)
        requisicion._advertencias = []
        if rol in ("ADMIN", "OPERADOR"):
            ok, resultado, _codigo = RequisicionCompraBusinessService.enviar_a_aprobacion(
                str(requisicion.uuid), perfil
            )
            if ok and rol == "ADMIN":
                ok, resultado, _codigo = RequisicionCompraBusinessService.aprobar_requisicion(
                    str(requisicion.uuid), perfil, "Autoaprobada: creada por un ADMIN"
                )
            if not ok:
                requisicion._advertencias.append(
                    (resultado or {}).get("message") or "No se pudo enviar a aprobacion."
                )
        requisicion.refresh_from_db()
        return requisicion

    @staticmethod
    @transaction.atomic
    def aprobar_requisicion(
        requisicion_uuid: str, usuario=None, comentario: str = ""
    ) -> tuple[bool, Any, int]:
        success, result, status_code = RequisicionCompraBusinessService._transicionar(
            requisicion_uuid,
            RequisicionCompra.Estado.APROBADA,
            usuario=usuario,
            comentario=comentario,
        )
        if not success:
            return success, result, status_code
        # Por defecto, cantidad_aprobada = cantidad_solicitada (design #5) --
        # salvo que ya se haya ajustado explicitamente antes de aprobar.
        for item in result.items.all():
            if item.cantidad_aprobada == Decimal("0.00"):
                item.cantidad_aprobada = item.cantidad_solicitada
                item.save(update_fields=["cantidad_aprobada"])
        RequisicionCompraBusinessService._cerrar_solicitud_aprobacion_si_existe(
            result,
            "APROBADA",
            usuario,
            comentario,
        )
        return True, result, 200

    @staticmethod
    @transaction.atomic
    def rechazar_requisicion(
        requisicion_uuid: str, motivo: str, usuario=None
    ) -> tuple[bool, Any, int]:
        if not (motivo or "").strip():
            return (
                False,
                {"error": "motivo_requerido", "message": "Debe indicar el motivo de rechazo."},
                422,
            )
        success, result, status_code = RequisicionCompraBusinessService._transicionar(
            requisicion_uuid,
            RequisicionCompra.Estado.RECHAZADA,
            usuario=usuario,
            comentario=motivo,
        )
        if not success:
            return success, result, status_code
        RequisicionCompraBusinessService._cerrar_solicitud_aprobacion_si_existe(
            result,
            "RECHAZADA",
            usuario,
            motivo,
        )
        return True, result, status_code

    @staticmethod
    def cancelar_requisicion(
        requisicion_uuid: str, motivo: str = "", usuario=None
    ) -> tuple[bool, Any, int]:
        return RequisicionCompraBusinessService._transicionar(
            requisicion_uuid,
            RequisicionCompra.Estado.CANCELADA,
            usuario=usuario,
            comentario=motivo,
        )

    # ==================================================================
    # Vinculos de trazabilidad (Cotizacion/Factura)
    # ==================================================================

    @staticmethod
    @transaction.atomic
    def vincular_cotizacion(
        requisicion_uuid: str,
        cotizacion_uuid: str,
        *,
        tipo_relacion: str = "CONTEXTO",
        es_principal: bool = False,
        observacion: str = "",
    ) -> tuple[bool, Any, int]:
        requisicion = RequisicionCompra.objects.filter(uuid=requisicion_uuid).first()
        if not requisicion:
            return (
                False,
                {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                404,
            )

        if requisicion.estado in RequisicionCompraBusinessService.ESTADOS_SIN_COTIZACION:
            return (
                False,
                {
                    "error": "requisicion_cerrada",
                    "message": "Una solicitud de compra rechazada o cancelada no se vincula a cotizaciones.",
                },
                422,
            )

        from apps.cotizaciones.models import Cotizacion

        cotizacion = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
            Cotizacion, cotizacion_uuid
        )
        if not cotizacion:
            return (
                False,
                {
                    "error": "cotizacion_invalida",
                    "message": "La cotizacion especificada no es valida.",
                },
                400,
            )

        # Idempotencia: un doble click devuelve el vinculo existente.
        existente = RequisicionCotizacion.objects.filter(
            requisicion=requisicion, cotizacion=cotizacion
        ).first()
        if existente:
            return True, existente, 200

        cotizacion = RequisicionCompraBusinessService._validar_cotizacion(
            cotizacion, requisicion.cliente
        )

        vinculo, _created = RequisicionCotizacion.objects.get_or_create(
            requisicion=requisicion,
            cotizacion=cotizacion,
            defaults={
                "tipo_relacion": tipo_relacion,
                "es_principal": es_principal,
                "observacion": observacion,
            },
        )
        return True, vinculo, 201

    @staticmethod
    @transaction.atomic
    def vincular_cotizaciones(requisicion_uuid: str, cotizaciones: list) -> tuple[bool, Any, int]:
        """Varias de una vez: si una falla no queda vinculada ninguna. No copia items (decision 2026-11-30)."""
        vinculadas = 0
        for cotizacion_uuid in cotizaciones:
            ok, resultado, codigo = RequisicionCompraBusinessService.vincular_cotizacion(
                requisicion_uuid, str(cotizacion_uuid)
            )
            if not ok:
                transaction.set_rollback(True)
                return ok, resultado, codigo
            vinculadas += codigo == 201
        return True, {"vinculadas": vinculadas, "total": len(cotizaciones)}, 201

    @staticmethod
    def vincular_factura(
        requisicion_uuid: str,
        factura_uuid: str,
        *,
        tipo_relacion: str = "EVIDENCIA",
        es_principal: bool = False,
        observacion: str = "",
    ) -> tuple[bool, Any, int]:
        requisicion = RequisicionCompra.objects.filter(uuid=requisicion_uuid).first()
        if not requisicion:
            return (
                False,
                {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                404,
            )

        from apps.facturas.models import Factura

        factura = RequisicionCompraBusinessService._obtener_entidad_por_id_o_uuid(
            Factura, factura_uuid
        )
        if not factura:
            return (
                False,
                {
                    "error": "factura_invalida",
                    "message": "La factura especificada no es valida.",
                },
                400,
            )

        vinculo, _created = RequisicionFactura.objects.get_or_create(
            requisicion=requisicion,
            factura=factura,
            defaults={
                "tipo_relacion": tipo_relacion,
                "es_principal": es_principal,
                "observacion": observacion,
            },
        )
        return True, vinculo, 201

    # ==================================================================
    # Trazabilidad automatica desde Proyecto (pedido explicito del usuario,
    # 2026-09-25): dado el Proyecto de una Solicitud de Compra, resuelve y vincula
    # (solo lectura/trazabilidad, nunca reinterpretacion de negocio) la
    # Cotizacion y Factura reales de origen, usando UNICAMENTE mecanismos
    # ya existentes -- Proyecto es Zero-Coupling (sin FK a Cotizaciones,
    # ver docstring de CotizacionService.convertir_a_proyecto()) asi que la
    # unica forma real de encontrar su Cotizacion de origen es el mismo
    # codigo determinista que ese metodo ya genera: "PRJ-COT-<codigo>".
    # ==================================================================

    @staticmethod
    def _resolver_cotizacion_desde_proyecto(proyecto) -> Any:
        """Devuelve la Cotizacion real que origino este Proyecto, o None si
        no aplica (proyecto no viene de una conversion de Cotizacion, o la
        Cotizacion ya no existe). Nunca inventa una relacion -- si el
        codigo no sigue el patron esperado, retorna None sin error."""
        from apps.cotizaciones.models import Cotizacion

        codigo = proyecto.codigo or ""
        prefijo = "PRJ-COT-"
        if not codigo.startswith(prefijo):
            return None
        identificador = codigo[len(prefijo) :]
        if not identificador:
            return None

        # convertir_a_proyecto() usa codigo_unico si existe, si no
        # numero_cotizacion -- se prueban ambos, en ese mismo orden.
        return (
            Cotizacion.objects.filter(codigo_unico=identificador).first()
            or Cotizacion.objects.filter(numero_cotizacion=identificador).first()
        )

    @staticmethod
    def _resolver_factura_desde_proyecto(proyecto, cotizacion) -> Any:
        """Resuelve la Factura real asociada, en orden de confiabilidad:
        1. Proyecto.factura_costo (FK real y directa, ya existente en el
           dominio Proyectos).
        2. Si hay Cotizacion resuelta y esta fue convertida a Venta
           (Venta.cotizacion_uuid), la Factura asociada a esa Venta
           (Venta.factura_asociada, mismo patron que OrdenCompra.
           factura_asociada). Ninguno de los 2 caminos es inventado -- son
           campos reales que ya existen en Proyectos/Ventas."""
        if proyecto.factura_costo_id:
            return proyecto.factura_costo

        if not cotizacion:
            return None

        from apps.ventas.models import Venta

        venta = (
            Venta.objects.filter(cotizacion_uuid=cotizacion.uuid)
            .exclude(factura_asociada=None)
            .select_related("factura_asociada")
            .first()
        )
        return venta.factura_asociada if venta else None

    @staticmethod
    @transaction.atomic
    def _sincronizar_trazabilidad_desde_proyecto(requisicion: RequisicionCompra) -> dict:
        """Resuelve y vincula (idempotente, via get_or_create -- mismo
        criterio que vincular_cotizacion()/vincular_factura()) la
        Cotizacion/Factura de origen del Proyecto de esta solicitud de compra.
        Retorna {'cotizacion': bool, 'factura': bool} indicando que se
        encontro/vinculo. No falla si no encuentra nada -- ausencia de
        trazabilidad es un resultado valido, no un error."""
        resultado = {"cotizacion": False, "factura": False}
        if not requisicion.proyecto_id:
            return resultado

        proyecto = requisicion.proyecto
        cotizacion = RequisicionCompraBusinessService._resolver_cotizacion_desde_proyecto(proyecto)
        if (
            cotizacion
            and requisicion.estado not in RequisicionCompraBusinessService.ESTADOS_SIN_COTIZACION
        ):
            RequisicionCotizacion.objects.get_or_create(
                requisicion=requisicion,
                cotizacion=cotizacion,
                defaults={
                    "tipo_relacion": "ORIGEN_PROYECTO",
                    "es_principal": True,
                    "observacion": "Vinculada automaticamente desde el Proyecto de la solicitud de compra.",
                },
            )
            resultado["cotizacion"] = True

        factura = RequisicionCompraBusinessService._resolver_factura_desde_proyecto(
            proyecto, cotizacion
        )
        if factura:
            RequisicionFactura.objects.get_or_create(
                requisicion=requisicion,
                factura=factura,
                defaults={
                    "tipo_relacion": "ORIGEN_PROYECTO",
                    "es_principal": True,
                    "observacion": "Vinculada automaticamente desde el Proyecto de la solicitud de compra.",
                },
            )
            resultado["factura"] = True

        return resultado

    @staticmethod
    def sincronizar_trazabilidad_proyecto(requisicion_uuid: str) -> tuple[bool, Any, int]:
        """Entrada publica (API) para re-disparar la sincronizacion
        manualmente -- util si el Proyecto se asigna/cambia despues de
        creada la solicitud de compra, o si la Factura/Venta aparece mas tarde."""
        requisicion = (
            RequisicionCompra.objects.select_related("proyecto")
            .filter(
                uuid=requisicion_uuid,
            )
            .first()
        )
        if not requisicion:
            return (
                False,
                {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                404,
            )
        if not requisicion.proyecto_id:
            return (
                False,
                {
                    "error": "sin_proyecto",
                    "message": "Esta solicitud de compra no tiene un proyecto asignado.",
                },
                422,
            )

        resultado = RequisicionCompraBusinessService._sincronizar_trazabilidad_desde_proyecto(
            requisicion
        )
        return True, resultado, 200

    # ==================================================================
    # Generacion de OrdenCompra desde una Solicitud de Compra
    # ==================================================================

    @staticmethod
    @transaction.atomic
    def crear_orden_desde_requisicion(
        requisicion_uuid: str,
        oc_data: dict,
        items_ordenados: list,
        sede: Any,
    ) -> tuple[bool, Any, int]:
        """
        Pseudoflujo (plan original #20): resuelve requisicion -> verifica
        estado -> valida cantidades disponibles -> delega la
        creacion real de la OrdenCompra a OrdenCompraBusinessService (nunca
        duplica su logica DSV de plantilla/proveedor) -> acumula
        cantidad_ordenada en los items de la solicitud de compra -> recalcula estado.

        `items_ordenados`: lista de {requisicion_item_uuid, cantidad,
        valor_unitario (opcional, default = valor_unitario_estimado),
        porcentaje_iva (opcional, default = el del item)}.
        """
        requisicion = (
            RequisicionCompra.objects.select_for_update().filter(uuid=requisicion_uuid).first()
        )
        if not requisicion:
            return (
                False,
                {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                404,
            )

        if (
            requisicion.estado
            not in RequisicionCompraBusinessService.ESTADOS_CON_ORDENES_PERMITIDAS
        ):
            return (
                False,
                {
                    "error": "requisicion_no_disponible",
                    "message": f"No se pueden generar ordenes desde una solicitud de compra en estado {requisicion.estado}.",
                },
                422,
            )

        oc_items_data = []
        for linea in items_ordenados:
            req_item = (
                requisicion.items.select_for_update()
                .filter(uuid=linea["requisicion_item_uuid"])
                .first()
            )
            if not req_item:
                return (
                    False,
                    {
                        "error": "item_invalido",
                        "message": f"El item {linea.get('requisicion_item_uuid')} no pertenece a esta solicitud de compra.",
                    },
                    400,
                )

            cantidad = Decimal(str(linea["cantidad"]))
            if cantidad <= 0:
                return (
                    False,
                    {
                        "error": "cantidad_invalida",
                        "message": "La cantidad a ordenar debe ser mayor a cero.",
                    },
                    400,
                )
            if cantidad > req_item.cantidad_pendiente:
                return (
                    False,
                    {
                        "error": "cantidad_excede_pendiente",
                        "message": f"El item '{req_item.descripcion}' solo tiene {req_item.cantidad_pendiente} pendiente por ordenar.",
                    },
                    422,
                )

            oc_items_data.append(
                {
                    "descripcion": req_item.descripcion,
                    "item_inventario_uuid": req_item.item_inventario_uuid,
                    "requisicion_item_uuid": req_item.uuid,
                    "cantidad": cantidad,
                    "valor_unitario": linea.get("valor_unitario", req_item.valor_unitario_estimado),
                    "porcentaje_iva": linea.get("porcentaje_iva", req_item.porcentaje_iva),
                }
            )

        if not oc_items_data:
            return (
                False,
                {"error": "sin_items", "message": "Debe indicar al menos un item a ordenar."},
                400,
            )

        from apps.compras.services.business_service import OrdenCompraBusinessService

        oc_data = dict(oc_data)
        oc_data["requisiciones"] = [requisicion.uuid]
        success, orden_o_error, status_code = OrdenCompraBusinessService.crear_orden_compra(
            oc_data,
            oc_items_data,
            sede,
        )
        if not success:
            return False, orden_o_error, status_code

        # crear_orden_compra ya dejo la cantidad ordenada y el estado de la solicitud de compra al dia.
        requisicion.refresh_from_db()
        return True, orden_o_error, status_code

    @staticmethod
    @transaction.atomic
    def recalcular_estado(requisicion: RequisicionCompra) -> RequisicionCompra:
        """Deriva EN_PROCESO_COMPRA/PARCIALMENTE_ATENDIDA/ATENDIDA a partir
        del agregado real de items -- nunca disparado manualmente por el
        usuario (design #4/#10)."""
        if (
            requisicion.estado
            not in RequisicionCompraBusinessService.ESTADOS_CON_ORDENES_PERMITIDAS
        ):
            return requisicion

        items = list(requisicion.items.all())
        if not items:
            return requisicion

        todos_atendidos = all(
            (item.cantidad_ordenada + item.cantidad_cancelada) >= item.cantidad_aprobada
            for item in items
        )
        algo_ordenado = any(item.cantidad_ordenada > 0 for item in items)

        if todos_atendidos:
            nuevo_estado = RequisicionCompra.Estado.ATENDIDA
        elif algo_ordenado:
            nuevo_estado = RequisicionCompra.Estado.PARCIALMENTE_ATENDIDA
        else:
            nuevo_estado = requisicion.estado

        if nuevo_estado != requisicion.estado:
            requisicion = RequisicionCompraCRUDService.cambiar_estado(
                requisicion,
                nuevo_estado,
                comentario="Recalculo automatico por atencion de items.",
            )
        return requisicion

    # ==================================================================
    # Documentos adjuntos
    # ==================================================================

    @staticmethod
    def adjuntar_documento(requisicion_uuid: str, data: dict) -> tuple[bool, Any, int]:
        requisicion = RequisicionCompra.objects.filter(uuid=requisicion_uuid).first()
        if not requisicion:
            return (
                False,
                {"error": "requisicion_no_encontrada", "message": "La solicitud de compra no existe."},
                404,
            )

        documento = RequisicionDocumento.objects.create(
            requisicion=requisicion,
            tipo=data.get("tipo"),
            nombre=data.get("nombre"),
            numero_referencia=data.get("numero_referencia", ""),
            documento_uuid=data.get("documento_uuid"),
            archivo=data.get("archivo"),
            descripcion=data.get("descripcion", ""),
        )
        return True, documento, 201
