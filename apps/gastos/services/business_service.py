import contextlib
import logging
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.gastos.services.crud_service import DocumentoCRUDService, ResolucionCRUDService

# Lazy imports for cross-domain dependencies (proveedores, inventario, contabilidad)
# kept inside def blocks to avoid circular imports at module load time
HAS_ACCOUNTING = False

logger = logging.getLogger(__name__)


def _recalcular_proyecto(proyecto_uuid) -> None:
    """
    GASTOS_PROYECTOS_01: dispara el recalculo de indicadores financieros del
    Proyecto asociado a un Gasto. Pull Model via import perezoso -- mismo
    patron ya usado por este servicio para Contabilidad/Inventario/Proveedores.
    No usa Signals (regla de negocio): se llama explicitamente desde el
    Service Layer de Gastos en cada mutacion que afecte el costo.

    Silenciosa si el proyecto ya no existe (UUID huerfano) -- el gasto sigue
    siendo valido independientemente del proyecto.
    """
    if not proyecto_uuid:
        return
    from apps.proyectos.models import Proyecto
    from apps.proyectos.services.business_service import calcular_indicadores_financieros

    proyecto = Proyecto.objects.filter(uuid=proyecto_uuid).first()
    if proyecto:
        calcular_indicadores_financieros(proyecto)


class GastoBusinessService:
    """
    Logica de negocio centralizada para Gastos.
    SSoT para calculos, validaciones y orquestacion de procesos.
    """

    # [REMOVED v3.7.1] calcular_retenciones moved to contabilidad.RetencionesService

    @staticmethod
    @transaction.atomic
    def anular_gasto(gasto_id: int, motivo: str, usuario: Any) -> tuple[bool, dict[str, Any], int]:
        """Orquesta la anulacion de un gasto (Inmutabilidad legal)."""
        try:
            qs = DocumentoSoporte.objects.filter(id=gasto_id)

            documento = qs.first()
            if not documento:
                return (
                    False,
                    {"detail": "Documento no encontrado."},
                    404,
                )

            if documento.anulado:
                return False, {"detail": "El documento ya se encuentra anulado."}, 400

            # REM P0-02 (docs/remediation/REM-P0-02.md): PeriodoContable.__doc__
            # afirma "Bloquea edicion/anulacion de Facturas y Gastos en
            # periodos cerrados", pero verificar_periodo_cerrado() nunca se
            # invocaba desde gastos -- un documento podia anularse libremente
            # con fecha dentro de un periodo ya cerrado, descuadrando
            # reportes ya emitidos de ese periodo.
            from apps.contabilidad.services.selectors import verificar_periodo_cerrado

            cerrado, periodo_nombre = verificar_periodo_cerrado(documento.fecha)
            if cerrado:
                return (
                    False,
                    {
                        "detail": (
                            f"No se puede anular este documento: su fecha "
                            f"({documento.fecha}) pertenece al periodo contable "
                            f"'{periodo_nombre}', que ya esta CERRADO."
                        )
                    },
                    400,
                )

            # G-10: un gasto contabilizado no se anula mientras su asiento siga vigente (anularlo
            # dejaba el gasto en la contabilidad sin documento que lo respalde).
            from apps.contabilidad.models import AsientoContable

            asiento = (
                AsientoContable.objects.filter(
                    documento_origen_app="gastos",
                    documento_origen_modelo="DocumentoSoporte",
                    documento_origen_id=documento.id,
                    documento_origen_reversado=False,
                )
                .only("numero")
                .first()
            )
            if asiento is not None:
                return (
                    False,
                    {
                        "detail": (
                            f"No se puede anular: el gasto ya esta contabilizado en el asiento "
                            f"{asiento.numero}. Reverse ese asiento primero."
                        )
                    },
                    400,
                )

            # Logica de negocio: Anulacion es irreversible. v2.62: Trazabilidad
            DocumentoCRUDService.anular_documento(documento, motivo, usuario)

            # Las retenciones practicadas al proveedor dejan de existir con el documento: se
            # reversan (misma mecanica que la nota credito), asi el reporte de retenciones, que
            # suma original + reversa, queda en neto cero para este documento.
            from apps.contabilidad.services.retenciones_service import RetencionesService

            for retencion in RetencionesService.listar_retenciones_por_documento(
                documento_origen_app="gastos",
                documento_origen_modelo="DocumentoSoporte",
                documento_origen_id=documento.id,
            ):
                RetencionesService.reversar_retencion(
                    retencion, notas=f"Reversal por anulacion del gasto #{documento.consecutivo}"
                )

            # GASTOS_PROYECTOS_01: un gasto anulado sale del costo del proyecto
            _recalcular_proyecto(documento.proyecto_uuid)

            return True, {"message": "Gasto anulado correctamente."}, 200
        except ValidationError as e:
            return False, e.detail, 400
        except Exception as e:
            logger.error(f"Error en anular_gasto: {e}", exc_info=True)
            return False, {"detail": f"Error interno: {str(e)}"}, 500

    @staticmethod
    @transaction.atomic
    def desactivar_gasto(gasto_id: int) -> dict[str, Any]:
        """Desactiva un gasto (Soft Delete)."""
        qs = DocumentoSoporte.objects.filter(id=gasto_id)

        documento = qs.first()
        if not documento:
            raise ValidationError("Documento no encontrado.")

        DocumentoCRUDService.desactivar_documento(documento)

        # GASTOS_PROYECTOS_01: un gasto desactivado sale del costo del proyecto
        _recalcular_proyecto(documento.proyecto_uuid)

        return {"message": "Gasto desactivado correctamente."}

    @staticmethod
    @transaction.atomic
    def eliminar_gasto(gasto_id: int) -> tuple[bool, dict[str, Any], int]:
        """
        Elimina un gasto (Sigue el estandar de Clientes: Bloqueo si activo, Fisico si inactivo).
        En Gastos, 'Inactivo' para borrado significa anulado=True.
        """
        try:
            qs = DocumentoSoporte.objects.filter(id=gasto_id)

            documento = qs.first()
            if not documento:
                return False, {"detail": "Documento no encontrado."}, 404

            # [STANDARDIZATION] Bloquear si no esta anulado
            if not documento.anulado:
                return (
                    False,
                    {
                        "detail": "No se puede eliminar un gasto activo. Debe anularlo primero para poder borrar el registro permanentemente."
                    },
                    400,
                )

            # Un gasto que Contabilidad ya contabilizo es evidencia del asiento: eliminarlo lo
            # dejaria huerfano (mismo criterio que facturas y notas credito).
            from apps.contabilidad.models import AsientoContable, Retencion

            if AsientoContable.objects.filter(
                documento_origen_app="gastos",
                documento_origen_modelo="DocumentoSoporte",
                documento_origen_id=documento.id,
            ).exists():
                return (
                    False,
                    {
                        "detail": "El gasto ya fue contabilizado: no se puede eliminar. "
                        "Reverse el asiento en Contabilidad."
                    },
                    400,
                )

            # [STANDARDIZATION] Borrado fisico de registros inactivos (con sus retenciones
            # ya reversadas: no quedan filas huerfanas apuntando a un id inexistente)
            Retencion.objects.filter(
                documento_origen_app="gastos",
                documento_origen_modelo="DocumentoSoporte",
                documento_origen_id=documento.id,
            ).delete()
            DocumentoCRUDService.eliminar_documento(documento)
            return True, {"message": "Gasto eliminado permanentemente."}, 204

        except Exception as e:
            logger.error(f"Error en eliminar_gasto: {e}", exc_info=True)
            return False, {"detail": f"Error al procesar borrado: {str(e)}"}, 500

    # [REMOVED v3.7.1] calcular_y_validar_totales deprecated. Retentions are Pull Model.

    @staticmethod
    @transaction.atomic
    def procesar_gasto(data: dict[str, Any]) -> tuple[bool, Any, int]:
        """
        Orquesta la creacion de un DocumentoSoporte (Gasto v3.7.1).
        Realiza Double Semantic Verification (DSV) e integra con Contabilidad (Pull Model).
        """
        logger.info("[GastoBusinessService:procesar_gasto] Iniciando proceso")
        try:
            # Normalizacion de datos
            ds_data = data.get("documento_soporte", data) if "documento_soporte" in data else data

            # SINTEL v3.7.1 - Asegurar que descripcion se capture (si viene afuera o adentro)
            if "descripcion" in data and "descripcion" not in ds_data:
                ds_data["descripcion"] = data["descripcion"]

            # Limpieza de campos obsoletos (v3.7.1)
            for legacy_field in [
                "retefuente_porcentaje",
                "reteica_porcentaje",
                "retefuente",
                "reteica",
            ]:
                ds_data.pop(legacy_field, None)

            # Handle both field names for backward compatibility
            resolucion_id = ds_data.pop("resolucion_dian", None) or ds_data.pop("resolucion", None)
            if not resolucion_id:
                return (
                    False,
                    {
                        "error": "resolucion_requerida",
                        "message": "Debe especificar una resolucion DIAN.",
                    },
                    400,
                )

            # DSV: Resolucion
            resolucion = ResolucionDIAN.objects.filter(id=resolucion_id).first()
            if not resolucion:
                return (
                    False,
                    {"error": "resolucion_invalida", "message": "La resolucion no es valida."},
                    404,
                )

            # G-11: solo se emite con una resolucion vigente y dentro de sus fechas de aplicacion
            # (la fecha del documento del proveedor no se restringe, la de emision si).
            hoy = timezone.localdate()
            # (`vigente` solo marca la resolucion por defecto: pueden coexistir varias en fecha)
            if (resolucion.fecha_inicio and hoy < resolucion.fecha_inicio) or (
                resolucion.fecha_fin and hoy > resolucion.fecha_fin
            ):
                return (
                    False,
                    {
                        "error": "resolucion_no_vigente",
                        "message": (
                            f"La resolucion {resolucion.numero_resolucion} no esta vigente "
                            "para emitir hoy (fuera de sus fechas de aplicacion)."
                        ),
                    },
                    400,
                )

            # DSV: Proveedor (SINTEL v3.7.1 - Resiliencia ID/UUID)
            proveedor_id = ds_data.get("proveedor")
            import uuid as uuid_lib

            from apps.proveedores.models import Proveedor

            proveedor = None
            if proveedor_id:
                # 1. Intentar como UUID
                is_uuid = False
                try:
                    if isinstance(proveedor_id, str) and len(proveedor_id) >= 32:
                        uuid_lib.UUID(str(proveedor_id))
                        is_uuid = True
                except ValueError, TypeError:
                    pass

                if is_uuid:
                    proveedor = Proveedor.objects.filter(uuid=proveedor_id).first()
                else:
                    # 2. Fallback a ID numerico
                    with contextlib.suppress(ValueError, TypeError):
                        proveedor = Proveedor.objects.filter(id=int(proveedor_id)).first()

            if not proveedor:
                return (
                    False,
                    {
                        "error": "proveedor_invalido",
                        "message": f"El proveedor '{proveedor_id}' no es valido.",
                    },
                    404,
                )

            ds_data["proveedor"] = proveedor

            # DSV: Vinculacion transaccional al Kardex de Inventario (Pull Model)
            movimiento_uuid = ds_data.pop("movimiento_inventario_uuid", None)
            if movimiento_uuid:
                try:
                    uuid_lib.UUID(str(movimiento_uuid))
                except ValueError, TypeError:
                    raise ValidationError(
                        {
                            "movimiento_inventario_uuid": "El formato del UUID de movimiento de inventario no es valido."
                        }
                    ) from None

                from apps.inventario.models import MovimientoInventario
                from apps.inventario.services.selectors import MovimientoInventarioSelector

                try:
                    mov = MovimientoInventarioSelector.get_detail(movimiento_uuid=movimiento_uuid)
                except MovimientoInventario.DoesNotExist:
                    # el selector hace .get(): un uuid inexistente lanza, no devuelve None
                    mov = None
                if not mov:
                    raise ValidationError(
                        {
                            "movimiento_inventario_uuid": f"El movimiento de inventario especificado '{movimiento_uuid}' no es valido."
                        }
                    )
                ds_data["movimiento_inventario_uuid"] = movimiento_uuid

            # DSV: Proyecto (opcional -- GASTOS_PROYECTOS_01, Pull Model via UUID)
            proyecto_uuid = ds_data.get("proyecto_uuid")
            if proyecto_uuid:
                from apps.proyectos.models import Proyecto

                if not Proyecto.objects.filter(uuid=proyecto_uuid).exists():
                    raise ValidationError(
                        {"proyecto_uuid": f"El proyecto '{proyecto_uuid}' no es valido."}
                    )
                ds_data["proyecto_uuid"] = proyecto_uuid
            else:
                ds_data["proyecto_uuid"] = None

            # Periodo contable cerrado: editar y anular ya lo bloqueaban, crear no (se podia
            # emitir un documento nuevo dentro de un periodo ya cerrado y reportado).
            if ds_data.get("fecha"):
                from apps.contabilidad.services.selectors import verificar_periodo_cerrado

                cerrado, periodo_nombre = verificar_periodo_cerrado(ds_data["fecha"])
                if cerrado:
                    raise ValidationError(
                        {
                            "fecha": (
                                f"No se puede crear el documento: la fecha {ds_data['fecha']} "
                                f"pertenece al periodo contable '{periodo_nombre}', que ya esta CERRADO."
                            )
                        }
                    )

            # 1. Preparar Totales (v3.7.1 Pull Model)
            # NOTA: La fecha del documento (fecha_doc) corresponde a la fecha de la factura
            # del proveedor y NO debe ser restringida por el rango de vigencia de la resolucion
            # DIAN. La resolucion solo controla la numeracion consecutiva del documento soporte.
            subtotal = Decimal(str(ds_data.get("subtotal", 0)))
            ds_data["subtotal"] = subtotal
            try:
                iva = Decimal(str(ds_data.get("iva") or 0))
            except ArithmeticError:
                iva = Decimal("-1")
            if iva < 0:
                return (
                    False,
                    {"error": "iva_invalido", "message": "El IVA no puede ser negativo."},
                    400,
                )
            ds_data["iva"] = iva

            # Gobernanza: la plantilla vigente del tipo de gasto define que debe traer el
            # documento y que retenciones se practican; el gasto guarda una copia de sus reglas.
            from apps.gastos.services.plantilla_service import GobernanzaGasto, resolver, snapshot

            plantilla, reglas = resolver(ds_data.get("categoria_contable"))
            GobernanzaGasto.validar(
                reglas,
                {
                    **ds_data,
                    "proyecto": ds_data.get("proyecto_uuid"),
                    "movimiento_inventario": movimiento_uuid,
                },
            )
            ds_data["plantilla"] = plantilla
            ds_data["plantilla_snapshot"] = snapshot(plantilla, reglas)

            # [SSoT] Obtener retenciones configuradas para el proveedor
            from apps.contabilidad.services.retenciones_service import RetencionesService

            config_ret = RetencionesService.obtener_retenciones_desde_tercero(
                nit=proveedor.numero_documento,
                tipo_tercero="PROVEEDOR",
                naturaleza="COMPRA",
            )
            config_ret = GobernanzaGasto.ajustar_retenciones(reglas, config_ret, subtotal)

            # Calcular retenciones iniciales para determinar el TOTAL neto
            monto_retefuente = RetencionesService.calcular_monto_retencion(
                "RETEFUENTE", config_ret["retefuente_porcentaje"], subtotal
            )
            monto_reteica = RetencionesService.calcular_monto_retencion(
                "RETEICA", config_ret["reteica_porcentaje"], subtotal
            )
            # La ReteIVA se calcula sobre el IVA del documento (sin IVA no hay ReteIVA)
            monto_reteiva = RetencionesService.calcular_monto_retencion(
                "RETEIVA", config_ret["reteiva_porcentaje"], iva
            )

            total_neto = (
                subtotal + iva - monto_retefuente - monto_reteica - monto_reteiva
            ).quantize(Decimal("0.01"))
            ds_data["total"] = total_neto

            # 3. Persistencia via CRUD
            documento = DocumentoCRUDService.crear_documento(ds_data, resolucion)

            # 3.1 Recalcular indicadores del proyecto si el gasto quedo asociado
            _recalcular_proyecto(documento.proyecto_uuid)

            # 4. Registrar Retenciones en Contabilidad (v3.7.1)
            for tipo in ["RETEFUENTE", "RETEICA", "RETEIVA"]:
                pct = config_ret.get(f"{tipo.lower()}_porcentaje", Decimal("0.00"))
                base = iva if tipo == "RETEIVA" else subtotal
                if pct > 0 and base > 0:
                    RetencionesService.crear_retencion(
                        tipo=tipo,
                        porcentaje=pct,
                        base=base,
                        documento_origen_app="gastos",
                        documento_origen_modelo="DocumentoSoporte",
                        documento_origen_id=documento.id,
                        notas=f"Auto-generada desde Gasto #{documento.consecutivo}",
                        # Retencion practicada AL proveedor. Sin esto quedaba con el
                        # default "VENTA" (bug heredado del CRM) y tax.retenciones la
                        # reportaba como retencion de cliente.
                        naturaleza="COMPRA",
                    )

            logger.info(
                f"[GastoBusinessService:procesar_gasto] Exito! ID={documento.id}, Total Neto={total_neto}"
            )
            return True, documento, 201

        except ValidationError as e:
            # Error de DRF
            transaction.set_rollback(True)
            logger.warning(
                f"[GastoBusinessService:procesar_gasto] Error de validacion API: {e.detail}"
            )
            return False, {"error": "validacion_api", "message": e.detail}, 400

        except DjangoValidationError as e:
            # Error de Modelo (full_clean)
            transaction.set_rollback(True)
            error_dict = (
                e.message_dict if hasattr(e, "message_dict") else {"non_field_errors": str(e)}
            )
            logger.warning(
                f"[GastoBusinessService:procesar_gasto] Error de validacion Django: {error_dict}"
            )
            logger.warning(
                f"[GastoBusinessService:procesar_gasto] Documento data al fallar: {ds_data}"
            )
            return False, {"error": "validacion", "message": error_dict}, 400

        except Exception as e:
            transaction.set_rollback(True)
            logger.error(
                f"[GastoBusinessService:procesar_gasto] Error critico: {str(e)}", exc_info=True
            )
            return (
                False,
                {"error": "error_interno", "message": "Error interno al procesar el gasto."},
                500,
            )


class ResolucionBusinessService:
    """Logica de negocio para ResolucionDIAN."""

    @staticmethod
    def validar_fechas_y_rangos(data: dict[str, Any]):
        """Valida coherencia de fechas y rangos de la resolucion."""
        rango_desde = data.get("rango_desde")
        rango_hasta = data.get("rango_hasta")
        fecha_inicio = data.get("fecha_inicio")
        fecha_fin = data.get("fecha_fin")
        fecha_resolucion = data.get("fecha_resolucion")

        if rango_desde and rango_hasta and rango_hasta <= rango_desde:
            raise ValidationError({"rango_hasta": "El numero final debe ser mayor al inicial."})

        if fecha_inicio and fecha_fin and fecha_fin <= fecha_inicio:
            raise ValidationError(
                {"fecha_fin": "La fecha de fin debe ser posterior a la de inicio."}
            )

        if fecha_inicio and fecha_resolucion and fecha_inicio < fecha_resolucion:
            raise ValidationError(
                {
                    "fecha_inicio": "La aplicacion no puede iniciar antes de la emision de la resolucion."
                }
            )

    @staticmethod
    @transaction.atomic
    def crear_resolucion(data: dict[str, Any]) -> ResolucionDIAN:
        """Crea una nueva resolucion DIAN orchestrando validaciones."""
        data = data.copy()
        if "fecha_resolucion" in data and "fecha_inicio" not in data:
            data["fecha_inicio"] = data["fecha_resolucion"]

        ResolucionBusinessService.validar_fechas_y_rangos(data)

        vigente = data.get("vigente", True)
        if vigente:
            ResolucionDIAN.objects.filter(vigente=True).update(vigente=False)

        return ResolucionCRUDService.crear_resolucion(data)

    CAMPOS_EDITABLES = (
        "numero_resolucion",
        "prefijo",
        "rango_desde",
        "rango_hasta",
        "fecha_resolucion",
        "fecha_inicio",
        "fecha_fin",
        "clave_tecnica",
        "vigente",
    )
    # Con documentos emitidos estos campos son parte de la numeracion ya usada
    CAMPOS_BLOQUEADOS_CON_DOCUMENTOS = ("numero_resolucion", "prefijo", "rango_desde")

    @staticmethod
    @transaction.atomic
    def actualizar_resolucion(resolucion_id: int, data: dict[str, Any]) -> ResolucionDIAN:
        """Edita una resolucion DIAN (PUT/PATCH).

        Misma coherencia de fechas y rangos que al crear. Si ya emitio documentos soporte no se
        cambia su numeracion (numero, prefijo, rango_desde) ni se recorta el rango por debajo del
        ultimo consecutivo usado. Marcarla vigente desmarca a las demas (una sola vigente).
        """
        from django.db.models import Max

        resolucion = ResolucionDIAN.objects.select_for_update().get(id=resolucion_id)
        data = {k: v for k, v in data.items() if k in ResolucionBusinessService.CAMPOS_EDITABLES}
        if "fecha_inicio" in data and data["fecha_inicio"] is None:
            data.pop("fecha_inicio")  # el formulario manda null cuando se deja vacio

        efectivos = {
            campo: data.get(campo, getattr(resolucion, campo))
            for campo in (
                "rango_desde",
                "rango_hasta",
                "fecha_inicio",
                "fecha_fin",
                "fecha_resolucion",
            )
        }
        ResolucionBusinessService.validar_fechas_y_rangos(efectivos)

        documentos = DocumentoSoporte.objects.filter(resolucion_dian=resolucion)
        if documentos.exists():
            for campo in ResolucionBusinessService.CAMPOS_BLOQUEADOS_CON_DOCUMENTOS:
                if campo in data and data[campo] != getattr(resolucion, campo):
                    raise ValidationError(
                        {campo: "No se puede cambiar: la resolucion ya tiene documentos emitidos."}
                    )
            ultimo = documentos.aggregate(m=Max("consecutivo"))["m"] or 0
            if efectivos["rango_hasta"] < ultimo:
                raise ValidationError(
                    {"rango_hasta": f"No puede ser menor al ultimo consecutivo usado ({ultimo})."}
                )

        numero = data.get("numero_resolucion")
        if (
            numero
            and numero != resolucion.numero_resolucion
            and ResolucionDIAN.objects.filter(numero_resolucion=numero)
            .exclude(id=resolucion.id)
            .exists()
        ):
            raise ValidationError(
                {"numero_resolucion": f"Ya existe una resolucion con numero {numero}."}
            )

        if data.get("vigente") and not resolucion.vigente:
            ResolucionDIAN.objects.filter(vigente=True).exclude(id=resolucion.id).update(
                vigente=False
            )

        return ResolucionCRUDService.actualizar_resolucion(resolucion, data)

    @staticmethod
    @transaction.atomic
    def desactivar_resolucion(resolucion_id: int) -> ResolucionDIAN:
        """Desactiva una resolucion DIAN."""
        try:
            resolucion = ResolucionDIAN.objects.get(id=resolucion_id)
            return ResolucionCRUDService.desactivar_resolucion(resolucion)
        except ResolucionDIAN.DoesNotExist:
            raise ValidationError("Resolucion no encontrada.") from None

    @staticmethod
    def puede_eliminar(resolucion_id: int) -> tuple[bool, str]:
        """Verifica si una resolucion puede ser eliminada."""
        try:
            resolucion = ResolucionDIAN.objects.get(id=resolucion_id)
            if resolucion.vigente:
                return False, "No se puede eliminar una resolucion vigente."

            if not ResolucionCRUDService.puede_eliminar(resolucion):
                return False, "La resolucion tiene documentos asociados."

            return True, "La resolucion puede ser eliminada."
        except ResolucionDIAN.DoesNotExist:
            return False, "Resolucion no encontrada."


@transaction.atomic
def materializar_gasto_desde_dto(dto: dict) -> tuple[dict, int]:
    """
    Materializa un gasto (DocumentoSoporte) a partir de un DTO canonico.
    Cumple con:
    - Idempotencia por numero (para el mismo proveedor)
    - Transaccionalidad atomica
    """
    from decimal import Decimal, InvalidOperation

    from django.core.exceptions import ValidationError
    from django.utils.dateparse import parse_datetime

    # 1. Validaciones del DTO
    if not dto or not isinstance(dto, dict):
        raise ValidationError("El DTO no es un diccionario valido.")

    numero = dto.get("numero")
    if not numero:
        raise ValidationError("El campo 'numero' es obligatorio.")

    fecha_emision_str = dto.get("fecha_emision")
    if not fecha_emision_str:
        raise ValidationError("El campo 'fecha_emision' es obligatorio.")

    emisor = dto.get("emisor")
    if not emisor or not isinstance(emisor, dict):
        raise ValidationError("El campo 'emisor' es obligatorio y debe ser un diccionario.")

    emisor_nit = emisor.get("nit")
    if not emisor_nit:
        raise ValidationError("El NIT del emisor es obligatorio.")

    totales = dto.get("totales")
    if not totales or not isinstance(totales, dict) or "total" not in totales:
        raise ValidationError("El campo 'totales' con subcampo 'total' es obligatorio.")

    # 2. Parseo de datos
    try:
        dt = parse_datetime(fecha_emision_str)
        if not dt:
            from django.utils.dateparse import parse_date

            fecha_doc = parse_date(fecha_emision_str)
            if not fecha_doc:
                raise ValidationError("La fecha de emision no tiene un formato valido.")
        else:
            fecha_doc = dt.date()
    except Exception:
        raise ValidationError("La fecha de emision no tiene un formato valido.") from None

    try:
        total_val = Decimal(str(totales["total"]))
    except ValueError, TypeError, KeyError, InvalidOperation:
        raise ValidationError("El total no es un valor decimal valido.") from None

    # 4. Obtener/Crear Proveedor (NIT es numero_documento en Proveedor)
    #
    # PLAN_INTER_APP_ESTABILIZACION_SSoT_RELACIONES_LOOP, Hallazgo H1 (Fase
    # 4): antes hacia Proveedor.objects.create() directo, saltandose por
    # completo el Service Layer propietario de `proveedores` (sin pasar por
    # ProveedorBusinessService.crear_proveedor(), sin el chequeo de
    # duplicados "defensa-en-profundidad" que ese metodo ya aplica, sin
    # ningun hook futuro de ese dominio). Ahora resuelve/crea via el
    # Service Layer real, igual que ya hace `facturas` para sus XML de
    # compra (resolver_o_crear_desde_factura_compra) -- MISMA convencion
    # de almacenamiento de NIT que ya usaba este archivo (numero_documento/
    # digito_verificacion separados), no se reutiliza literalmente ese
    # metodo de facturas porque el normaliza el NIT fusionando el digito
    # de verificacion en numero_documento (convencion distinta) y cambiar
    # eso aqui arriesgaria duplicar Proveedores ya existentes creados con
    # la convencion separada.
    from apps.proveedores.services.business_service import ProveedorBusinessService
    from apps.proveedores.services.selectors import ProveedorSelector

    # Clean / parse NIT
    def parse_nit(nit_str: str):
        if "-" in nit_str:
            num, dv = nit_str.rsplit("-", 1)
            return num.strip(), dv.strip()
        return nit_str.strip(), None

    doc_num, dv = parse_nit(emisor_nit)

    proveedor = ProveedorSelector.get_by_documento(tipo_documento="NIT", numero_documento=doc_num)

    if not proveedor:
        razon_social = emisor.get("razon_social") or f"Proveedor {doc_num}"
        proveedor = ProveedorBusinessService().crear_proveedor(
            data={
                "numero_documento": doc_num,
                "digito_verificacion": dv,
                "razon_social": razon_social,
                "tipo_persona": "JURIDICA",
                "tipo_documento": "NIT",
                "regimen_tributario": "ORDINARIO",
                "activo": True,
                "observaciones": "Creado automaticamente desde ingesta de gasto (documento soporte).",
            },
            exigir_representante=False,
        )

    # 5. Idempotencia: Verificar si el gasto ya fue materializado
    from apps.gastos.models import DocumentoSoporte, ResolucionDIAN

    existing = DocumentoSoporte.objects.filter(
        proveedor=proveedor, numero_documento_proveedor=numero, anulado=False
    ).first()

    if existing:
        return {"id": existing.id, "numero": numero, "created": False}, 200

    # 6. Obtener Resolucion DIAN vigente (GASTOS-01: ya no se fabrica una
    # falsa -- una resolucion DIAN es un rango numerico real registrado
    # ante la autoridad tributaria, no un dato que el sistema pueda inventar).
    resolucion = ResolucionDIAN.objects.filter(vigente=True).first()
    if not resolucion:
        raise ValidationError(
            "No se puede materializar el gasto: no hay una Resolucion DIAN vigente configurada."
        )

    # 7. Persistir DocumentoSoporte usando CRUDService
    categoria = dto.get("categoria") or "OTROS_GASTOS"

    ds_data = {
        "proveedor": proveedor,
        "numero_documento_proveedor": numero,
        "fecha": fecha_doc,
        "subtotal": total_val,
        "total": total_val,
        "descripcion": f"Materializado desde DTO - {categoria}",
        "categoria_contable": None,
    }

    documento = DocumentoCRUDService.crear_documento(ds_data, resolucion)

    return {"id": documento.id, "numero": numero, "created": True}, 201
