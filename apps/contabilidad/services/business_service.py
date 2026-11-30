"""
Business Service para la app contabilidad (v3.5).

[ARCHITECTURE v3.5]
- Orquestación de lógica de negocio y validaciones semánticas.
- SSoT para reglas de dominio (Partida Doble, Periodos Cerrados, Inmutabilidad).
- Fachada para operaciones complejas y materialización.
"""

import calendar
import contextlib
import logging
import uuid as uuid_lib
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.contabilidad.cierre import es_cierre
from apps.contabilidad.guarda import periodo_cerrado_autorizado
from apps.contabilidad.models import (
    AsientoContable,
    CatalogoMaestroNIIF,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
    Retencion,
    TipoComprobante,
)
from apps.contabilidad.services import periodo_service
from apps.contabilidad.services.cierre_anual_service import CierreAnualService
from apps.contabilidad.services.crud_service import ContabilidadCRUDService
from apps.contabilidad.services.selectors import verificar_periodo_cerrado

logger = logging.getLogger(__name__)

CODIGO_COMPROBANTE_DIARIO = "CD"  # consecutivo de los asientos sin tipo de comprobante declarado
MOTIVO_ELIMINADO = "eliminado por un usuario"


def _motivos_del_ultimo_intento(extractor: str, pendientes: list) -> list[dict[str, str]]:
    """Por que fallo cada pendiente la ultima vez que se intento contabilizar (los no intentados no salen)."""
    from apps.contabilidad.models import ErrorIntegracion

    origenes = {
        (d.documento_origen.app_label, d.documento_origen.modelo, d.documento_origen.id)
        for d in pendientes
    }
    filas = ErrorIntegracion.objects.filter(
        extractor=extractor, documento_origen_id__in=[o[2] for o in origenes]
    )
    return [
        {"documento": f.numero, "motivo": f.motivo.rstrip(".")}
        for f in filas
        if (f.documento_origen_app, f.documento_origen_modelo, f.documento_origen_id) in origenes
    ]


class ContabilidadBusinessService:
    """Servicio de orquestación y reglas de negocio contable."""

    # Campos de un periodo que la API puede escribir (fecha_cierre/cerrado_por los fija el cierre)
    CAMPOS_PERIODO_EDITABLES = frozenset(
        {"periodo", "fecha_inicio", "fecha_fin", "estado", "observaciones"}
    )

    def __init__(self):
        self.crud = ContabilidadCRUDService()

    # ============================================================================
    # HELPERS DE RESOLUCIÓN DE CUENTAS
    # ============================================================================

    def _obtener_cuenta_por_codigo(self, codigo: str) -> CuentaContable | None:
        """Busca una cuenta por su código exacto."""
        return (
            CuentaContable.objects.filter(
                codigo=codigo,
                activa=True,
            )
            .only("id", "codigo", "nombre", "nivel")
            .first()
        )

    _DIGITO_TIPO = {
        "1": "ACTIVO",
        "2": "PASIVO",
        "3": "PATRIMONIO",
        "4": "INGRESO",
        "5": "GASTO",
        "6": "GASTO",
    }

    def _obtener_o_crear_cuenta(self, codigo: str) -> CuentaContable:
        """
        Obtiene CuentaContable por codigo; si no existe la crea automaticamente:
        1. Desde CatalogoMaestroNIIF si esta disponible (nombre y nivel correctos)
        2. Infiriendo propiedades desde la estructura del codigo PUC Colombia
        Esto permite usar cualquier codigo PUC valido sin requerir carga previa del plan.
        """
        cuenta = (
            CuentaContable.objects.filter(
                codigo=codigo,
                activa=True,
            )
            .only("id", "codigo", "nivel")
            .first()
        )
        if cuenta:
            return cuenta

        catalogo = (
            CatalogoMaestroNIIF.objects.filter(codigo=codigo)
            .only("id", "codigo", "nombre", "nivel", "naturaleza")
            .first()
        )
        if catalogo:
            nombre = catalogo.nombre
            nivel = catalogo.nivel
        else:
            nombre = f"Cuenta {codigo}"
            nivel = len(codigo)

        tipo = self._DIGITO_TIPO.get(codigo[0] if codigo else "", "GASTO")

        cuenta, _ = CuentaContable.objects.get_or_create(
            codigo=codigo,
            defaults={
                "nombre": nombre,
                "tipo": tipo,
                "nivel": nivel,
                "activa": True,
            },
        )
        return cuenta

    def _normalizar_movimientos(self, movimientos: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """
        Normaliza movimientos de UI/API a cuenta_id + cuenta_codigo y aplica DSV.
        Acepta cuenta_id, cuenta o cuenta_codigo como entrada.
        """
        normalizados = []
        for idx, mov in enumerate(movimientos, start=1):
            cuenta_id = mov.get("cuenta_id") or mov.get("cuenta")
            cuenta_codigo = str(mov.get("cuenta_codigo") or "").strip()

            qs = CuentaContable.objects.filter(activa=True)
            if cuenta_id:
                cuenta = qs.filter(id=cuenta_id).only("id", "codigo", "nombre", "nivel").first()
            elif cuenta_codigo:
                cuenta = (
                    qs.filter(codigo=cuenta_codigo).only("id", "codigo", "nombre", "nivel").first()
                )
            else:
                raise ValidationError(
                    {"movimientos": f"La linea {idx} no tiene cuenta contable asignada."}
                )

            if not cuenta:
                raise ValidationError({"movimientos": f"La cuenta de la linea {idx} no existe."})
            if cuenta.nivel != 6:
                raise ValidationError(
                    {"movimientos": f"La cuenta {cuenta.codigo} no es auxiliar nivel 6."}
                )

            try:
                debe = Decimal(str(mov.get("debe", 0) or 0))
                haber = Decimal(str(mov.get("haber", 0) or 0))
            except InvalidOperation:
                raise ValidationError(
                    {"movimientos": f"La linea {idx} tiene un debito o credito no numerico."}
                ) from None
            if not (debe.is_finite() and haber.is_finite()) or debe < 0 or haber < 0:
                raise ValidationError(
                    {"movimientos": f"La linea {idx} no admite montos negativos ni no numericos."}
                )
            if debe == Decimal("0") and haber == Decimal("0"):
                raise ValidationError(
                    {"movimientos": f"La linea {idx} debe tener debito o credito mayor a cero."}
                )
            if debe > Decimal("0") and haber > Decimal("0"):
                raise ValidationError(
                    {
                        "movimientos": f"La linea {idx} no puede tener debito y credito simultaneamente."
                    }
                )

            normalizados.append(
                {
                    **mov,
                    "cuenta_id": cuenta.id,
                    "cuenta_codigo": cuenta.codigo,
                    "debe": debe,
                    "haber": haber,
                }
            )
        return normalizados

    def _generar_numero_asiento(self, prefijo: str = "ASI") -> str:
        """Genera un número canónico para asientos manuales/API."""
        import uuid as _uuid

        return f"{prefijo}-{timezone.now().strftime('%Y%m%d')}-{str(_uuid.uuid4())[:8].upper()}"

    # ============================================================================
    # VALIDACIONES DE DOMINIO
    # ============================================================================

    def _validar_cuadratura(self, movimientos: list[dict[str, Any]], estado: str) -> None:
        """Valida que los movimientos cumplan la partida doble si es necesario."""
        if not movimientos:
            if estado != "BORRADOR":
                raise ValidationError(
                    {
                        "movimientos": "El asiento debe tener al menos un movimiento para este estado."
                    }
                )
            return

        total_debe = Decimal(str(sum(Decimal(str(m.get("debe", 0))) for m in movimientos)))
        total_haber = Decimal(str(sum(Decimal(str(m.get("haber", 0))) for m in movimientos)))

        if estado in ["APROBADO", "CERRADO"]:
            diferencia = abs(total_debe - total_haber)
            if diferencia >= Decimal("0.01"):
                raise ValidationError(
                    {
                        "error": "asiento_no_cuadrado",
                        "message": f"Desbalance detectado. Debe: {total_debe}, Haber: {total_haber}",
                        "detalles": {
                            "diferencia": str(abs(total_debe - total_haber)),
                            "sugerencia": "Ajuste los movimientos para que la suma de débitos sea igual a la de créditos.",
                        },
                    }
                )

    @staticmethod
    def _validar_estado(estado: Any) -> None:
        validos = {valor for valor, _ in AsientoContable.ESTADO_CHOICES}
        if not isinstance(estado, str) or estado not in validos:
            raise ValidationError({"estado": f"Estado invalido. Opciones: {sorted(validos)}."})

    def _validar_periodo(self, fecha: Any) -> None:
        """Valida que la fecha no corresponda a un periodo cerrado."""
        esta_cerrado, periodo = verificar_periodo_cerrado(fecha)
        if esta_cerrado:
            raise ValidationError(
                {"fecha": f"No se pueden realizar movimientos en un periodo cerrado ({periodo})."}
            )

    def _periodo_de(self, fecha: Any) -> PeriodoContable:
        """Periodo ABIERTO que contiene la fecha: un asiento sin periodo queda fuera del cierre."""
        if not fecha:
            raise ValidationError({"fecha": "La fecha es obligatoria."})
        self._validar_periodo(fecha)
        periodo = (
            PeriodoContable.objects.filter(fecha_inicio__lte=fecha, fecha_fin__gte=fecha)
            .order_by("periodo")
            .first()
        )
        if periodo is None:
            raise ValidationError(
                {
                    "fecha": f"No existe un periodo contable para la fecha {fecha}: "
                    "creelo antes de registrar el asiento."
                }
            )
        return periodo

    def _validar_cuentas_auxiliares(self, movimientos: list[dict[str, Any]]) -> None:
        """Valida que todas las cuentas sean de nivel 6 (auxiliares)."""
        cuenta_ids = [m["cuenta_id"] for m in movimientos if "cuenta_id" in m]
        if not cuenta_ids:
            return

        cuentas_no_auxiliares = (
            CuentaContable.objects.filter(id__in=cuenta_ids).exclude(nivel=6).only("codigo")
        )
        if cuentas_no_auxiliares.exists():
            codigos = ", ".join([c.codigo for c in cuentas_no_auxiliares])
            raise ValidationError(
                {
                    "movimientos": f"Las siguientes cuentas no son auxiliares (nivel 6): {codigos}. "
                    "Solo se permiten registros en cuentas de nivel 6."
                }
            )

    # ============================================================================
    # ACCIONES DE NEGOCIO
    # ============================================================================

    @transaction.atomic
    def crear_asiento(self, payload: dict[str, Any], creado_por: Any = None) -> dict[str, Any]:
        """Orquesta la creación de un asiento con validaciones de negocio."""
        payload = payload.copy()  # request.data de un formulario llega inmutable
        if payload.get("numero_comprobante"):
            raise ValidationError(
                {"numero_comprobante": "Lo asigna el sistema al aprobar el asiento."}
            )
        payload["creado_por_id"] = getattr(creado_por, "id", None)  # no lo decide el cliente
        movimientos = payload.get("movimientos", [])
        estado = payload.get("estado", "BORRADOR")
        self._validar_estado(estado)
        fecha = payload.get("fecha")
        if not payload.get("numero"):
            payload["numero"] = self._generar_numero_asiento()

        # 1. Validaciones semánticas
        movimientos = self._normalizar_movimientos(movimientos)
        # El periodo lo fija la fecha: lo que mande el cliente no cuenta.
        payload["periodo_contable_id"] = self._periodo_de(fecha).id
        self._validar_cuadratura(movimientos, estado)

        # 2. Persistencia vía CRUD
        asiento = self.crud.crear_asiento(payload, movimientos)
        if asiento.estado == "APROBADO":
            self._registrar_aprobacion(asiento)

        return {"id": asiento.id, "uuid": str(asiento.uuid), "status": "success"}

    @transaction.atomic
    def actualizar_asiento(self, asiento_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Orquesta la actualización con validaciones de inmutabilidad."""
        payload = payload.copy()  # request.data de un formulario llega inmutable
        asiento = AsientoContable.objects.select_for_update().get(id=asiento_id)

        # 1. Inmutabilidad
        if asiento.estado in ["APROBADO", "CERRADO"]:
            raise ValidationError(
                {"estado": f"No se puede editar un asiento en estado {asiento.estado}."}
            )

        if "estado" in payload:
            self._validar_estado(payload["estado"])

        # Numero y documento de origen los fija quien genera el asiento: un cambio se rechaza
        # (reenviar el mismo valor, como hace el formulario, es inocuo).
        for campo in (
            "numero",
            "documento_origen_app",
            "documento_origen_modelo",
            "documento_origen_id",
            "documento_origen_numero",
            "numero_comprobante",
        ):
            if campo in payload and str(payload[campo] or "") != str(getattr(asiento, campo) or ""):
                raise ValidationError(
                    {campo: "No se puede modificar: lo fija el sistema o el origen del asiento."}
                )

        # 2. Periodo abierto para la fecha que quedaria (la nueva o la guardada)
        payload["periodo_contable_id"] = self._periodo_de(payload.get("fecha", asiento.fecha)).id

        if "movimientos" in payload:
            payload["movimientos"] = self._normalizar_movimientos(payload["movimientos"])

        # 3. Una transicion a APROBADO/CERRADO por PATCH exige lo mismo que `aprobar/`: partida
        # doble sobre los movimientos que quedarian (los nuevos o, si no vienen, los guardados)
        # y periodo abierto. Antes solo se validaba cuando el payload traia movimientos.
        estado_final = payload.get("estado", asiento.estado)
        if estado_final != asiento.estado or "movimientos" in payload:
            movimientos_finales = payload.get("movimientos")
            if movimientos_finales is None:
                movimientos_finales = self._movimientos_guardados(asiento)
            self._validar_cuadratura(movimientos_finales, estado_final)

        # 4. Persistencia vía CRUD
        asiento = self.crud.actualizar_asiento(asiento_id, payload, payload.get("movimientos"))
        if asiento.estado == "APROBADO":
            self._registrar_aprobacion(asiento)

        return {"id": asiento.id, "uuid": str(asiento.uuid), "status": "updated"}

    @staticmethod
    def _movimientos_guardados(asiento: AsientoContable) -> list[dict[str, Any]]:
        return [
            {"cuenta_id": m.cuenta_id, "debe": m.debe, "haber": m.haber}
            for m in asiento.movimientos.all()
        ]

    @staticmethod
    def _recalcular_totales(asiento: AsientoContable) -> AsientoContable:
        """Totales del asiento = suma real de sus movimientos (SSoT: los movimientos)."""
        sumas = asiento.movimientos.aggregate(debe=Sum("debe"), haber=Sum("haber"))
        asiento.debe_total = sumas["debe"] or Decimal("0.00")
        asiento.haber_total = sumas["haber"] or Decimal("0.00")
        asiento.save(update_fields=["debe_total", "haber_total", "total_debe", "total_haber"])
        return asiento

    def _exigir_asiento_borrador(self, asiento: AsientoContable, accion: str) -> None:
        """Un asiento aprobado/cerrado no se edita (sus movimientos tampoco): se genera de nuevo."""
        if asiento.estado != "BORRADOR":
            raise ValidationError(
                {
                    "estado": f"No se puede {accion} un asiento en estado {asiento.estado}: "
                    "solo los asientos en BORRADOR admiten cambios (elimínelo o genérelo de nuevo)."
                }
            )
        self._validar_periodo(asiento.fecha)

    @transaction.atomic
    def eliminar_asiento(self, asiento_id: int, usuario: Any = None) -> dict[str, Any]:
        """
        Elimina un asiento en cualquier estado: con el ERP en desarrollo se corrige borrando y generando de
        nuevo, sin reversos (decision del usuario 2026-11-27). Si viene de un documento se van tambien los que
        dependen de el; en un periodo cerrado queda anotado en el periodo.
        """
        asiento = AsientoContable.objects.select_for_update().get(id=asiento_id)
        if asiento.documento_origen_id:
            self.eliminar_asientos_de_origen(
                asiento.documento_origen_app,
                asiento.documento_origen_modelo,
                asiento.documento_origen_id,
                MOTIVO_ELIMINADO,
                usuario,
            )
        else:
            self._actualizar_cierres(self._borrar_asientos([asiento], MOTIVO_ELIMINADO))
        return {"status": "deleted"}

    @staticmethod
    def tiene_asiento_de_origen(app: str, modelo: str, pk: int) -> bool:
        return AsientoContable.objects.filter(
            documento_origen_app=app,
            documento_origen_modelo=modelo,
            documento_origen_id=pk,
            documento_origen_reversado=False,
        ).exists()

    @transaction.atomic
    def recrear_asiento_de_origen(
        self, app: str, modelo: str, pk: int, usuario: Any = None
    ) -> dict[str, Any] | None:
        """Cascada cuando un documento ya contabilizado cambia: genera de nuevo su asiento (None si no
        tiene). Si no se puede generar lanza y no se borra nada."""
        asiento_id = (
            AsientoContable.objects.filter(
                documento_origen_app=app,
                documento_origen_modelo=modelo,
                documento_origen_id=pk,
                documento_origen_reversado=False,
            )
            .values_list("id", flat=True)
            .first()
        )
        if asiento_id is None:
            return None
        return self.recrear_asiento(asiento_id, usuario=usuario)

    @transaction.atomic
    def recrear_asiento(self, asiento_id: int, usuario: Any = None) -> dict[str, Any]:
        """
        Borra el asiento de un documento (y los que dependen de el) y lo genera de nuevo desde cero con los
        datos y las reglas de hoy. Conserva el consecutivo y el estado, tambien en un periodo cerrado (queda
        anotado). Si no se puede generar, no se borra nada.
        """
        from apps.contabilidad.integracion.contabilizador import Contabilizador
        from apps.contabilidad.integracion.excepciones import ContabilidadError

        anterior = AsientoContable.objects.select_for_update().get(id=asiento_id)
        if not anterior.documento_origen_id:
            raise ValidationError(
                {"asiento": "No viene de un documento: elimínelo y regístrelo de nuevo."}
            )
        if es_cierre(anterior):
            nuevo = CierreAnualService.regenerar(anterior, usuario)
            return {"id": nuevo.id, "uuid": str(nuevo.uuid), "numero": nuevo.numero}
        origen = (
            anterior.documento_origen_app,
            anterior.documento_origen_modelo,
            anterior.documento_origen_id,
        )
        if origen[:2] == periodo_service.ORIGEN_MOVIMIENTO_BANCARIO:
            raise ValidationError(
                {
                    "asiento": "No se genera a partir del movimiento bancario: elimínelo y regístrelo de nuevo. "
                    "No se eliminó nada."
                }
            )
        estado_anterior, fecha_anterior = anterior.estado, anterior.fecha
        tipo_id, consecutivo = anterior.tipo_comprobante_ref_id, anterior.numero_comprobante

        # Tambien en un periodo cerrado (queda anotado). Si algo falla, la transaccion lo deshace todo.
        with periodo_cerrado_autorizado():
            borrados = self._eliminar_de_origen(*origen, "se genera de nuevo")
            dto = self._transaccion_del_documento(*origen, fecha_previa=fecha_anterior)
            if dto is None:
                raise ValidationError(
                    {
                        "asiento": "Hoy no se genera ningún asiento para este documento (anulado, anterior al "
                        "corte, marcado para no contabilizar o pendiente de revisión). No se eliminó nada."
                    }
                )
            try:
                nuevo = Contabilizador().contabilizar(dto, permitir_periodo_cerrado=True)
            except (ContabilidadError, ValueError) as exc:
                raise ValidationError(
                    {"asiento": f"No se pudo generar de nuevo: {exc}. No se eliminó nada."}
                ) from exc

            if origen[:2] == ("contabilidad", "Retencion"):
                Retencion.objects.filter(id=origen[2], asiento_contable__isnull=True).update(
                    asiento_contable=nuevo
                )
            nuevo.creado_por = usuario
            if consecutivo:
                nuevo.tipo_comprobante_ref_id, nuevo.numero_comprobante = tipo_id, consecutivo
            nuevo.save(update_fields=["creado_por", "tipo_comprobante_ref", "numero_comprobante"])
            if estado_anterior != "BORRADOR":
                self._validar_cuadratura(self._movimientos_guardados(nuevo), "APROBADO")
                self._marcar_aprobado(nuevo, nuevo.periodo_contable, usuario)
                if estado_anterior == "CERRADO":
                    AsientoContable.objects.filter(id=nuevo.id).update(estado=estado_anterior)
        self._actualizar_cierres([*borrados, nuevo])
        return {"id": nuevo.id, "uuid": str(nuevo.uuid), "numero": nuevo.numero}

    @staticmethod
    def _transaccion_del_documento(app: str, modelo: str, pk: int, fecha_previa=None):
        """Lo que el extractor correspondiente emite hoy para ese documento (None si no emite nada)."""
        from apps.contabilidad.integracion.extractores import extractores_disponibles

        for clase in extractores_disponibles().values():
            extractor = clase()
            extractor.fecha_previa = fecha_previa
            for dto in extractor.extraer_pendientes_contabilizables():
                origen = dto.documento_origen
                if (origen.app_label, origen.modelo, origen.id) == (app, modelo, pk):
                    return dto
        return None

    def marcar_aprobador(self, asiento_id: int, perfil: Any) -> None:
        """Deja quien aprobo un asiento que quedo APROBADO sin pasar por `aprobar/` (creado o editado ya
        aprobado, o contabilizado a mano). No pisa un aprobador que ya exista."""
        AsientoContable.objects.filter(
            id=asiento_id, estado="APROBADO", aprobado_por__isnull=True
        ).update(aprobado_por=perfil)

    @transaction.atomic
    def aprobar_asiento(self, asiento_id: int, aprobado_por: Any = None) -> dict[str, Any]:
        """Cambia el estado de un asiento a APROBADO validando cuadratura y deja quien lo aprobo."""
        asiento = AsientoContable.objects.select_for_update().get(id=asiento_id)
        if asiento.estado == "APROBADO":
            return {"id": asiento.id, "estado": "APROBADO"}  # idempotente (doble clic)
        if asiento.estado != "BORRADOR":
            raise ValidationError(
                {"estado": f"No se puede aprobar un asiento en estado {asiento.estado}."}
            )

        self._validar_cuadratura(self._movimientos_guardados(asiento), "APROBADO")
        periodo = self._periodo_de(asiento.fecha)
        self._validar_pertenece_a_su_periodo(asiento)

        self._marcar_aprobado(asiento, periodo, aprobado_por)

        return {"id": asiento.id, "estado": "APROBADO"}

    def _marcar_aprobado(self, asiento: AsientoContable, periodo: Any, aprobado_por: Any) -> None:
        asiento.estado = "APROBADO"
        asiento.aprobado_por = aprobado_por
        if asiento.periodo_contable_id is None:
            asiento.periodo_contable = periodo
        # save() agrega fecha_aprobacion
        asiento.save(update_fields=["estado", "aprobado_por", "periodo_contable"])
        self._recalcular_totales(asiento)
        self._registrar_aprobacion(asiento)

    # ------------------------------------------------------------------
    # Reglas que se aplican a todo asiento que queda APROBADO
    # ------------------------------------------------------------------

    def _registrar_aprobacion(self, asiento: AsientoContable) -> None:
        """Exige tercero donde la cuenta lo pide y asigna el consecutivo. Quien la llama esta dentro de una
        transaccion: si falla, el asiento no queda aprobado ni se consume el numero."""
        self._validar_terceros(asiento)
        self._numerar_comprobante(asiento)

    @staticmethod
    def _validar_terceros(asiento: AsientoContable) -> None:
        exigen = set(
            CuentaContable.objects.filter(exige_tercero=True).values_list("codigo", flat=True)
        )
        if not exigen:
            return
        sin_tercero = set()
        for m in asiento.movimientos.select_related("cuenta"):
            codigo = m.cuenta_codigo or (m.cuenta.codigo if m.cuenta else "")
            if codigo in exigen and not (m.tercero_nit or "").strip():
                sin_tercero.add(codigo)
        if sin_tercero:
            raise ValidationError(
                {
                    "tercero_nit": "Falta el NIT del tercero en las lineas de las cuentas "
                    f"{', '.join(sorted(sin_tercero))}."
                }
            )

    @staticmethod
    def _numerar_comprobante(asiento: AsientoContable) -> None:
        """Consecutivo del comprobante, una sola vez. Sin tipo declarado va como Comprobante de Diario."""
        if asiento.numero_comprobante:
            return
        tipo = asiento.tipo_comprobante_ref
        if tipo is None:
            tipo, _ = TipoComprobante.objects.get_or_create(
                codigo=CODIGO_COMPROBANTE_DIARIO,
                defaults={"nombre": "Comprobante de Diario", "prefijo": "CD-"},
            )
            asiento.tipo_comprobante_ref = tipo
        asiento.numero_comprobante = tipo.obtener_siguiente_numero()
        asiento.save(update_fields=["tipo_comprobante_ref", "numero_comprobante"])

    @staticmethod
    def _validar_pertenece_a_su_periodo(asiento: AsientoContable) -> None:
        """
        Invariante de ejercicio (PLAN_ACCION_PARSEO Fase 5): un asiento solo se aprueba dentro del periodo
        (y por tanto del ano) que contiene su fecha; nunca se aprueba cruzado con otro mes/ejercicio.
        """
        periodo = asiento.periodo_contable
        if periodo is not None and not (periodo.fecha_inicio <= asiento.fecha <= periodo.fecha_fin):
            raise ValidationError(
                {
                    "periodo": (
                        f"El asiento {asiento.numero} es del {asiento.fecha:%d/%m/%Y} pero esta en el "
                        f"periodo {periodo.periodo} ({periodo.fecha_inicio:%d/%m/%Y} a "
                        f"{periodo.fecha_fin:%d/%m/%Y}): no se aprueba cruzado entre periodos o ejercicios."
                    )
                }
            )

    @staticmethod
    def _cuadra(asiento: AsientoContable) -> bool:
        """True si tiene movimientos y sus debitos igualan sus creditos (la regla de `aprobar_asiento`)."""
        sumas = asiento.movimientos.aggregate(debe=Sum("debe"), haber=Sum("haber"))
        debe, haber = sumas["debe"], sumas["haber"]
        return debe is not None and abs(debe - (haber or Decimal("0"))) < Decimal("0.01")

    @classmethod
    def _motivo_legible(cls, detalle: Any) -> str:
        """Texto para mostrar de un ValidationError de DRF (dict con `message`, lista o texto)."""
        if isinstance(detalle, dict):
            if detalle.get("message"):
                return str(detalle["message"])
            return " ".join(cls._motivo_legible(v) for v in detalle.values())
        if isinstance(detalle, (list, tuple)):
            return " ".join(cls._motivo_legible(v) for v in detalle)
        return str(detalle)

    @staticmethod
    def _rango_del_mes(periodo: str) -> tuple[date, date]:
        """'AAAA-MM' -> (primer dia, ultimo dia) del mes."""
        try:
            anio, mes = (int(p) for p in str(periodo).split("-"))
            return date(anio, mes, 1), date(anio, mes, calendar.monthrange(anio, mes)[1])
        except ValueError, TypeError:
            raise ValidationError({"periodo": "Use el formato AAAA-MM (p. ej. 2026-03)."}) from None

    def aprobar_asientos_del_mes(
        self, periodo: str, aprobado_por: Any = None, confirmar: bool = False
    ) -> dict[str, Any]:
        """
        Aprobacion masiva de los asientos en BORRADOR de un mes ('AAAA-MM').

        Sin `confirmar` solo informa que se aprobaria (cantidad, total y los que no cuadran) y no cambia nada.
        Con `confirmar` aprueba cada asiento en su propia transaccion con las mismas reglas que `aprobar_asiento`
        (cuadre y periodo abierto): el que falle se informa con su motivo y no impide aprobar los demas.
        """
        desde, hasta = self._rango_del_mes(periodo)
        borradores = list(
            AsientoContable.objects.filter(
                estado="BORRADOR", fecha__gte=desde, fecha__lte=hasta
            ).order_by("fecha", "id")
        )
        cerrado, _ = verificar_periodo_cerrado(desde)
        no_cuadran = [a.numero for a in borradores if not self._cuadra(a)]
        resumen: dict[str, Any] = {
            "periodo": f"{desde:%Y-%m}",
            "desde": desde,
            "hasta": hasta,
            "periodo_cerrado": cerrado,
            "borradores": len(borradores),
            "total": MovimientoContable.objects.filter(
                asiento_id__in=[a.id for a in borradores]
            ).aggregate(t=Sum("debe"))["t"]
            or Decimal("0.00"),
            "no_cuadran": no_cuadran,
            "confirmado": bool(confirmar),
            "aprobados": 0,
            "fallidos": [],
        }
        if not confirmar:
            return resumen
        if cerrado:
            raise ValidationError({"periodo": f"El periodo {desde:%Y-%m} esta cerrado."})
        for asiento in borradores:
            try:
                with transaction.atomic():
                    self.aprobar_asiento(asiento.id, aprobado_por=aprobado_por)
                resumen["aprobados"] += 1
            except ValidationError as exc:
                resumen["fallidos"].append(
                    {"numero": asiento.numero, "motivo": self._motivo_legible(exc.detail)}
                )
        return resumen

    # ------------------------------------------------------------------
    # Movimientos individuales (API /movimientos-contables/)
    # ------------------------------------------------------------------

    def _validar_linea(self, debe: Any, haber: Any) -> None:
        debe = Decimal(str(debe or 0))
        haber = Decimal(str(haber or 0))
        if debe < 0 or haber < 0:
            raise ValidationError({"movimientos": "Debito y credito no pueden ser negativos."})
        if debe == 0 and haber == 0:
            raise ValidationError({"movimientos": "La linea debe tener debito o credito."})
        if debe > 0 and haber > 0:
            raise ValidationError(
                {"movimientos": "La linea no puede tener debito y credito simultaneamente."}
            )

    @transaction.atomic
    def crear_movimiento(self, payload: dict[str, Any]) -> MovimientoContable:
        """Agrega una linea a un asiento en BORRADOR y recalcula sus totales."""
        asiento_id = payload.get("asiento") or payload.get("asiento_id")
        asiento = AsientoContable.objects.select_for_update().filter(id=asiento_id).first()
        if asiento is None:
            raise ValidationError({"asiento": "El asiento no existe."})
        self._exigir_asiento_borrador(asiento, "agregar movimientos a")
        self._validar_linea(payload.get("debe"), payload.get("haber"))

        movimiento = self.crud.crear_movimiento(dict(payload))
        self._recalcular_totales(asiento)
        return movimiento

    @transaction.atomic
    def actualizar_movimiento(
        self, movimiento_id: int, payload: dict[str, Any]
    ) -> MovimientoContable:
        """Edita una linea de un asiento en BORRADOR (el asiento no cambia) y recalcula."""
        movimiento = MovimientoContable.objects.select_related("asiento").get(id=movimiento_id)
        asiento = AsientoContable.objects.select_for_update().get(id=movimiento.asiento_id)
        self._exigir_asiento_borrador(asiento, "editar movimientos de")

        datos = {k: v for k, v in payload.items() if k not in ("asiento", "asiento_id")}
        self._validar_linea(
            datos.get("debe", movimiento.debe), datos.get("haber", movimiento.haber)
        )
        movimiento = self.crud.actualizar_movimiento(movimiento_id, datos)
        self._recalcular_totales(asiento)
        return movimiento

    @transaction.atomic
    def eliminar_movimiento(self, movimiento_id: int) -> None:
        """Quita una linea de un asiento en BORRADOR y recalcula sus totales."""
        movimiento = MovimientoContable.objects.get(id=movimiento_id)
        asiento = AsientoContable.objects.select_for_update().get(id=movimiento.asiento_id)
        self._exigir_asiento_borrador(asiento, "eliminar movimientos de")
        self.crud.eliminar_movimiento(movimiento_id)
        self._recalcular_totales(asiento)

    # ============================================================================
    # CRUD CUENTAS (ORQUESTACIÓN)
    # ============================================================================

    @transaction.atomic
    def crear_cuenta(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Crea una cuenta validando unicidad y normativa."""
        codigo = payload.get("codigo", "").strip()
        if CuentaContable.objects.filter(codigo=codigo).exists():
            raise ValidationError({"codigo": f"Ya existe una cuenta con el código {codigo}."})

        padre = payload.get("cuenta_padre")
        if padre is not None and payload.get("nivel", 1) <= padre.nivel:
            raise ValidationError(
                {"nivel": f"El nivel debe ser mayor al de la cuenta padre ({padre.nivel})."}
            )

        cuenta = self.crud.crear_cuenta(payload)
        return {"id": cuenta.id, "uuid": str(cuenta.uuid), "status": "success"}

    @transaction.atomic
    def actualizar_cuenta(self, cuenta_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Actualiza una cuenta validando integridad."""
        cuenta = CuentaContable.objects.get(id=cuenta_id)

        # Con movimientos, lo que da identidad contable a la cuenta no cambia.
        if MovimientoContable.objects.filter(cuenta=cuenta).exists():
            for campo in ("codigo", "tipo"):
                if campo in payload and payload[campo] != getattr(cuenta, campo):
                    raise ValidationError(
                        {campo: "No se puede cambiar: la cuenta ya tiene movimientos contables."}
                    )

        padre = payload.get("cuenta_padre", cuenta.cuenta_padre)
        if padre is not None:
            ancestro = padre
            while ancestro is not None:
                if ancestro.id == cuenta.id:
                    raise ValidationError(
                        {"cuenta_padre": "Una cuenta no puede ser su propia ancestra."}
                    )
                ancestro = ancestro.cuenta_padre
            if payload.get("nivel", cuenta.nivel) <= padre.nivel:
                raise ValidationError(
                    {"nivel": f"El nivel debe ser mayor al de la cuenta padre ({padre.nivel})."}
                )

        if "codigo" in payload:
            if (
                CuentaContable.objects.filter(codigo=payload["codigo"])
                .exclude(id=cuenta_id)
                .exists()
            ):
                raise ValidationError({"codigo": "El código ya está en uso por otra cuenta."})

        cuenta = self.crud.actualizar_cuenta(cuenta_id, payload)
        return {"id": cuenta.id, "uuid": str(cuenta.uuid), "status": "updated"}

    @transaction.atomic
    def eliminar_cuenta(self, cuenta_id: int) -> dict[str, Any]:
        """Elimina una cuenta si no tiene movimientos ni hijos."""
        cuenta = CuentaContable.objects.get(id=cuenta_id)

        if cuenta.cuentas_hijas.exists():
            raise ValidationError({"detail": "No se puede eliminar una cuenta con subcuentas."})

        if MovimientoContable.objects.filter(cuenta=cuenta).exists():
            raise ValidationError(
                {"detail": "No se puede eliminar una cuenta con movimientos contables."}
            )

        cuenta.delete()
        return {"status": "deleted"}

    # ============================================================================
    # CRUD PERIODOS (ORQUESTACIÓN)
    # ============================================================================

    @transaction.atomic
    def crear_periodo(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Crea un periodo ABIERTO validando solapamientos.

        Cerrar solo se hace con `cerrar_periodo` (checklist previo y bitacora): un periodo no nace cerrado,
        y los campos del cierre no se escriben al crearlo.
        """
        payload = {k: v for k, v in payload.items() if k in self.CAMPOS_PERIODO_EDITABLES}
        periodo_val = payload.get("periodo")
        from apps.contabilidad.models import PeriodoContable

        if payload.get("estado") == "CERRADO":
            raise ValidationError(
                {
                    "estado": "Un periodo se crea abierto: se cierra despues, con los controles de cierre."
                }
            )

        if PeriodoContable.objects.filter(periodo=periodo_val).exists():
            raise ValidationError({"periodo": f"El periodo {periodo_val} ya existe."})

        # Validar periodo inmediatamente anterior abierto
        periodo_anterior = (
            PeriodoContable.objects.filter(periodo__lt=periodo_val).order_by("-periodo").first()
        )

        if periodo_anterior and periodo_anterior.estado == "ABIERTO":
            raise ValidationError(
                {
                    "periodo": f"No se puede crear el periodo {periodo_val} porque el periodo inmediatamente anterior ({periodo_anterior.periodo}) esta abierto. Debe cerrarlo primero."
                }
            )

        periodo = self.crud.crear_periodo(payload)
        return {"id": periodo.id, "uuid": str(periodo.uuid), "status": "success"}

    @transaction.atomic
    def actualizar_periodo(
        self, periodo_id: int, payload: dict[str, Any], cerrado_por: Any = None
    ) -> dict[str, Any]:
        """Actualiza un periodo.

        Cerrar por esta via (`estado=CERRADO`, como hace el formulario de edicion) pasa por
        `cerrar_periodo`: mismo checklist previo (REM P1-05), fecha de cierre y `cerrado_por`.
        Un periodo CERRADO solo admite cambiar `observaciones`.
        """
        from apps.contabilidad.models import PeriodoContable

        periodo = PeriodoContable.objects.select_for_update().get(id=periodo_id)

        payload = {k: v for k, v in payload.items() if k in self.CAMPOS_PERIODO_EDITABLES}
        nuevo_estado = payload.get("estado")
        nuevo_periodo_val = payload.get("periodo", periodo.periodo)

        if periodo.estado == "CERRADO":
            if nuevo_estado == "ABIERTO":
                raise ValidationError(
                    {"estado": "Un periodo cerrado se reabre con «Reabrir», indicando el motivo."}
                )
            cambia = [
                campo
                for campo in ("periodo", "fecha_inicio", "fecha_fin")
                if campo in payload and str(payload[campo]) != str(getattr(periodo, campo))
            ]
            if cambia:
                raise ValidationError(
                    {
                        "estado": "El periodo esta CERRADO: solo se pueden editar las "
                        f"observaciones (no {', '.join(cambia)})."
                    }
                )

        if nuevo_estado == "CERRADO" and periodo.estado != "CERRADO":
            otros = {k: v for k, v in payload.items() if k != "estado"}
            if otros:
                self.crud.actualizar_periodo(periodo_id, otros)
            return self.cerrar_periodo(periodo_id, payload, cerrado_por=cerrado_por)

        if periodo.estado == "ABIERTO" and str(nuevo_periodo_val) != periodo.periodo:
            periodo_anterior = (
                PeriodoContable.objects.filter(periodo__lt=nuevo_periodo_val)
                .exclude(id=periodo.id)
                .order_by("-periodo")
                .first()
            )

            if periodo_anterior and periodo_anterior.estado == "ABIERTO":
                raise ValidationError(
                    {
                        "periodo": f"No se puede abrir el periodo {nuevo_periodo_val} porque el periodo inmediatamente anterior ({periodo_anterior.periodo}) esta abierto. Debe cerrarlo primero."
                    }
                )

        periodo = self.crud.actualizar_periodo(periodo_id, payload)
        return {"id": periodo.id, "uuid": str(periodo.uuid), "status": "updated"}

    @transaction.atomic
    def eliminar_periodo(self, periodo_id: int) -> dict[str, Any]:
        """Elimina un periodo si no está cerrado."""
        from apps.contabilidad.models import PeriodoContable

        periodo = PeriodoContable.objects.get(id=periodo_id)
        if periodo.estado == "CERRADO":
            raise ValidationError({"detail": "No se puede eliminar un periodo cerrado."})
        if periodo.bitacora.exists():
            raise ValidationError(
                {"detail": "El periodo tiene historial de cierres: no se elimina."}
            )

        periodo.delete()
        return {"status": "deleted"}

    @transaction.atomic
    def pre_close_validation(self, periodo) -> dict[str, Any]:
        """
        REM P1-05 (docs/remediation/REM-P1-05.md): checklist real antes de
        cerrar un periodo -- antes, cerrar_periodo() solo verificaba que el
        periodo no estuviera ya CERRADO, sin comprobar pendientes ni
        descuadres. Retorna {puede_cerrar, bloqueos: [...]}, cada bloqueo
        con que falta, donde, y la accion recomendada (no solo "no se puede
        cerrar").
        """
        bloqueos = []

        # 0. Un periodo no se cierra antes de que termine (decision del usuario 2026-11-12): solo desde
        # el dia 1 del periodo siguiente.
        hoy = timezone.localdate()
        if hoy <= periodo.fecha_fin:
            bloqueos.append(
                {
                    "tipo": "periodo_no_ha_terminado",
                    "app": "contabilidad",
                    "cantidad": 1,
                    "detalle": (
                        f"El periodo {periodo.periodo} termina el {periodo.fecha_fin:%d/%m/%Y}: "
                        "solo se puede cerrar desde el dia 1 del periodo siguiente."
                    ),
                    "accion_recomendada": "Esperar a que termine el periodo para cerrarlo.",
                }
            )

        # 1. Asientos descuadrados dentro del periodo (defensivo -- por
        # diseño, Contabilizador._validar_cuadratura() ya impide crear un
        # asiento descuadrado, pero se verifica igual antes de cerrar).
        descuadrados = (
            AsientoContable.objects.filter(
                periodo_contable=periodo,
            )
            .exclude(debe_total=F("haber_total"))
            .count()
        )
        if descuadrados:
            bloqueos.append(
                {
                    "tipo": "asientos_descuadrados",
                    "app": "contabilidad",
                    "cantidad": descuadrados,
                    "detalle": f"{descuadrados} asiento(s) del periodo {periodo.periodo} tienen debe != haber.",
                    "accion_recomendada": "Revisar y corregir los asientos descuadrados antes de cerrar.",
                }
            )

        # 1b. Asientos en BORRADOR: no entran a los reportes (solo cuentan los APROBADO), asi
        # que cerrar el periodo con borradores dejaria cifras que luego no se pueden corregir.
        borradores = AsientoContable.objects.filter(
            periodo_contable=periodo, estado="BORRADOR"
        ).count()
        if borradores:
            bloqueos.append(
                {
                    "tipo": "asientos_en_borrador",
                    "app": "contabilidad",
                    "cantidad": borradores,
                    "detalle": f"{borradores} asiento(s) del periodo {periodo.periodo} siguen en BORRADOR.",
                    "accion_recomendada": "Aprobar o eliminar los asientos en borrador antes de cerrar.",
                }
            )

        # 2. Documentos pendientes de contabilizar cuya fecha cae dentro del periodo.
        bloqueos.extend(self.documentos_sin_contabilizar(periodo))

        # 3. Conciliacion bancaria del mes (admite excepcion con motivo).
        bloqueos.extend(periodo_service.bloqueos_conciliacion(periodo))

        return {"puede_cerrar": len(bloqueos) == 0, "bloqueos": bloqueos}

    @staticmethod
    def documentos_sin_contabilizar(periodo) -> list[dict[str, Any]]:
        """Documentos con fecha dentro del periodo sin asiento. Cada extractor es la fuente de que falta
        en su app: no se reimplementa aqui, solo se filtra por fecha."""
        from apps.contabilidad.integracion.extractores import extractores_disponibles

        bloqueos: list[dict[str, Any]] = []
        extractores = extractores_disponibles(
            "facturas",
            "gastos",
            "inventario",
            "nomina",
            "pagos_proveedor",
            "cobros_cliente",
            "retenciones_cliente",
            "pagos_nomina",
            "liquidaciones",
            "prestamos_recibidos",
        )
        for nombre_app, ExtractorClass in extractores.items():
            try:
                extractor = ExtractorClass()
                pendientes = extractor.extraer_pendientes()
            except Exception as exc:
                bloqueos.append(
                    {
                        "tipo": "error_integracion",
                        "app": nombre_app,
                        "cantidad": None,
                        "detalle": f"Error al consultar pendientes de {nombre_app}: {exc}",
                        "accion_recomendada": f"Revisar el extractor de {nombre_app} antes de cerrar.",
                    }
                )
                continue

            en_periodo = [
                dto
                for dto in pendientes
                if dto.fecha is not None and periodo.fecha_inicio <= dto.fecha <= periodo.fecha_fin
            ]
            if en_periodo:
                detalle = (
                    f"{len(en_periodo)} documento(s) de {nombre_app} con fecha dentro "
                    f"del periodo {periodo.periodo} aun no se han contabilizado."
                )
                motivos = _motivos_del_ultimo_intento(type(extractor).__name__, en_periodo)
                if motivos:
                    textos = "; ".join(f"{m['documento']}: {m['motivo']}" for m in motivos[:3])
                    resto = f" y {len(motivos) - 3} más" if len(motivos) > 3 else ""
                    detalle += f" Último intento: {textos}{resto}."
                bloqueos.append(
                    {
                        "tipo": "documentos_sin_contabilizar",
                        "app": nombre_app,
                        "cantidad": len(en_periodo),
                        "detalle": detalle,
                        "motivos": motivos,
                        "accion_recomendada": f"Ejecutar la contabilizacion pendiente de {nombre_app} antes de cerrar.",
                    }
                )
        return bloqueos

    @transaction.atomic
    def cerrar_periodo(
        self, periodo_id: int, payload: dict[str, Any], cerrado_por: Any = None
    ) -> dict[str, Any]:
        """Cierra un periodo ABIERTO. Solo se vuelve a abrir con la reapertura formal.

        `excepcion_conciliacion` (motivo) permite cerrar con la conciliacion bancaria sin cuadrar; los demas
        bloqueos no admiten excepcion. Todo queda en la bitacora del periodo.
        """
        from apps.contabilidad.models import PeriodoContable

        periodo = PeriodoContable.objects.select_for_update().get(id=periodo_id)
        if periodo.estado == "CERRADO":
            raise ValidationError({"detail": "El periodo ya esta cerrado."})

        excepcion = str(payload.get("excepcion_conciliacion") or "").strip()
        if excepcion:
            excepcion = periodo_service.exigir_motivo("excepcion_conciliacion", excepcion)

        # REM P1-05: gate real antes de cerrar.
        validacion = self.pre_close_validation(periodo)
        excepciones = [b for b in validacion["bloqueos"] if excepcion and b.get("autorizable")]
        pendientes = [b for b in validacion["bloqueos"] if b not in excepciones]
        if pendientes:
            raise ValidationError(
                {
                    "detail": "No se puede cerrar el periodo: existen pendientes o inconsistencias.",
                    "bloqueos": pendientes,
                }
            )

        data = {"estado": "CERRADO"}
        if cerrado_por is not None:
            data["cerrado_por"] = cerrado_por
        observaciones = str(payload.get("observaciones") or "").strip()
        if observaciones and observaciones != (periodo.observaciones or ""):
            # Se agregan: ahi quedan tambien las anotaciones de lo eliminado en el periodo.
            data["observaciones"] = f"{periodo.observaciones or ''} | {observaciones}".strip(" |")
        periodo = self.crud.actualizar_periodo(periodo_id, data)
        periodo_service.registrar(
            periodo,
            "CIERRE",
            usuario=cerrado_por,
            motivo=excepcion or observaciones,
            detalle={"excepciones": excepciones},
        )
        return {"id": periodo.id, "uuid": str(periodo.uuid), "status": "cerrado"}

    # ============================================================================
    # FLUJO MANUAL ON-DEMAND (contabilizacion desde la UI)
    # ============================================================================

    @classmethod
    @transaction.atomic
    def eliminar_asientos_de_origen(
        cls, app: str, modelo: str, pk: int, motivo: str, usuario: Any = None
    ) -> list:
        """Elimina los asientos de un documento, y los que dependen de ellos, sin crear reversos.

        Decision del usuario 2026-11-23 (nomina), extendida a todo el libro el 2026-11-27: el asiento se
        elimina y se crea de nuevo si hace falta. Tambien en un periodo cerrado: queda anotado en el
        periodo. Devuelve los objetos eliminados para que quien llama guarde su copia.
        """
        eliminados = cls._eliminar_de_origen(app, modelo, pk, motivo, usuario)
        cls._actualizar_cierres(eliminados)
        return eliminados

    @classmethod
    def _eliminar_de_origen(
        cls, app: str, modelo: str, pk: int, motivo: str, usuario: Any = None
    ) -> list:
        propios = Q(
            documento_origen_app=app, documento_origen_modelo=modelo, documento_origen_id=pk
        )
        if (app, modelo) == ("facturas", "Factura"):
            # Los ajustes por retenciones registradas despues de causar la venta cuelgan de este asiento:
            # al generarlo de nuevo ya las trae, asi que dejarlos las contaria dos veces.
            propios |= Q(
                documento_origen_app="contabilidad",
                documento_origen_modelo="Retencion",
                documento_origen_id__in=Retencion.objects.filter(
                    documento_origen_app=app,
                    documento_origen_modelo=modelo,
                    documento_origen_id=pk,
                ).values("pk"),
            )
        return cls._borrar_asientos(
            list(AsientoContable.objects.select_for_update().filter(propios)), motivo, usuario
        )

    @staticmethod
    def _borrar_asientos(asientos: list, motivo: str, usuario: Any = None) -> list:
        """Borra los asientos con sus movimientos e impuestos (las retenciones quedan sin enlace), tambien en
        un periodo cerrado, donde queda anotado."""
        with periodo_cerrado_autorizado():
            return ContabilidadBusinessService._borrar_autorizado(asientos, motivo, usuario)

    @staticmethod
    def _actualizar_cierres(asientos: list) -> None:
        """Cascada al cierre anual de los años cuyo libro cambio (sin contar el propio asiento de cierre)."""
        CierreAnualService.actualizar(
            a.fecha.year for a in asientos if isinstance(a, AsientoContable) and not es_cierre(a)
        )

    @staticmethod
    def _borrar_autorizado(asientos: list, motivo: str, usuario: Any) -> list:
        eliminados: list = []
        for asiento in asientos:
            eliminados += [asiento, *asiento.movimientos.all(), *asiento.impuestos_documento.all()]
        for asiento in asientos:
            periodo = PeriodoContable.objects.filter(
                fecha_inicio__lte=asiento.fecha, fecha_fin__gte=asiento.fecha
            ).first()
            if periodo is not None and periodo.estado == "CERRADO":
                nota = f"Eliminado {asiento.numero}: {motivo}"
                periodo.observaciones = f"{periodo.observaciones or ''} | {nota}".strip(" |")
                periodo.save(update_fields=["observaciones"])
            asiento.impuestos_documento.all().delete()
            asiento.movimientos.all().delete()
            if es_cierre(asiento):
                CierreAnualService.al_eliminar(asiento, usuario)
        # Los que apuntan a otro (reversos antiguos) primero.
        ids = [a.pk for a in asientos]
        AsientoContable.objects.filter(pk__in=ids, asiento_reversado__isnull=False).delete()
        AsientoContable.objects.filter(pk__in=ids).delete()
        return eliminados

    @classmethod
    def depurar_asientos_sin_documento(cls) -> int:
        """Elimina los asientos cuyo documento ya no existe o esta anulado (sin reversos)."""
        from django.apps import apps as django_apps

        from apps.empleados.models import Devengo
        from apps.facturas.models import Factura

        con_origen = AsientoContable.objects.exclude(documento_origen_id=None)
        borrados = 0
        pares = set(con_origen.values_list("documento_origen_app", "documento_origen_modelo"))
        for app, modelo in pares:
            if (app, modelo) == periodo_service.ORIGEN_MOVIMIENTO_BANCARIO:
                continue  # no se generan de nuevo: el informe avisa los que queden sin movimiento
            try:
                clase = django_apps.get_model(app, modelo)
            except LookupError:
                continue
            validos = clase.objects.all()
            if clase is Factura:
                validos = validos.exclude(estado="ANULADA")
            elif clase is Devengo:
                validos = validos.filter(anulado=False)
            sobran = set(
                con_origen.filter(documento_origen_app=app, documento_origen_modelo=modelo)
                .exclude(documento_origen_id__in=validos.values("pk"))
                .values_list("documento_origen_id", flat=True)
            )
            for pk in sobran:
                cls.eliminar_asientos_de_origen(
                    app, modelo, pk, "el documento fue anulado o eliminado"
                )
                borrados += 1
        return borrados

    @transaction.atomic
    def contabilizar_documento_manual(self, dto, creado_por: Any = None) -> dict[str, Any]:
        """
        Genera un AsientoContable APROBADO a partir de un documento pendiente
        con las cuentas PUC asignadas manualmente por el usuario.

        No pasa por ReglaContable: cada LineaManual trae cuenta_codigo explicita.
        """

        # 1. Idempotencia: el documento no puede tener asiento previo
        if AsientoContable.objects.filter(
            documento_origen_app=dto.app_label,
            documento_origen_modelo=dto.modelo,
            documento_origen_id=dto.documento_id,
        ).exists():
            raise ValidationError(
                {"documento": f"El documento {dto.documento_numero} ya fue contabilizado."}
            )

        # 1b. El documento origen debe existir
        from django.apps import apps as django_apps

        try:
            modelo_origen = django_apps.get_model(dto.app_label, dto.modelo)
        except LookupError:
            modelo_origen = None
        if modelo_origen is None or not modelo_origen.objects.filter(pk=dto.documento_id).exists():
            raise ValidationError(
                {"documento": f"No existe el documento {dto.modelo} con id {dto.documento_id}."}
            )

        # 1c. Factura con la modalidad del IVA (AIU o normal) por confirmar: ni a mano se
        # contabiliza (regla "sin certeza = revision manual"); primero se confirma en Facturas.
        if (dto.app_label, dto.modelo) == ("facturas", "Factura"):
            from apps.contabilidad.integracion.extractores.facturas import (
                motivo_bloqueo_modalidad_iva,
            )

            motivo = motivo_bloqueo_modalidad_iva(
                modelo_origen.objects.only("numero", "modalidad_iva").get(pk=dto.documento_id)
            )
            if motivo:
                raise ValidationError({"documento": motivo})

        # 2. Periodo abierto y correspondencia de fecha
        periodo = PeriodoContable.objects.filter(uuid=dto.periodo_uuid).first()

        if not periodo:
            raise ValidationError({"periodo": "El periodo contable seleccionado no existe."})

        if periodo.estado != "ABIERTO":
            raise ValidationError(
                {"periodo": f"El periodo contable {periodo.periodo} no esta abierto."}
            )

        if not (periodo.fecha_inicio <= dto.fecha <= periodo.fecha_fin):
            raise ValidationError(
                {
                    "fecha": f"La fecha del documento ({dto.fecha}) no corresponde al periodo contable seleccionado {periodo.periodo} ({periodo.fecha_inicio} a {periodo.fecha_fin})."
                }
            )

        self._validar_periodo(dto.fecha)

        # 2b. Corte de saldos iniciales: lo anterior ya esta resumido en el asiento de apertura
        from apps.core.corte_saldos import (
            es_anterior_o_igual_al_corte,
            fecha_corte_saldos_iniciales,
        )

        if es_anterior_o_igual_al_corte(dto.fecha):
            raise ValidationError(
                {
                    "fecha": f"La fecha del documento ({dto.fecha}) es anterior o igual al corte de "
                    f"saldos iniciales ({fecha_corte_saldos_iniciales()}): ya esta cubierta por el "
                    "asiento de apertura y no se contabiliza de nuevo."
                }
            )

        # 3. Resolver cuenta_codigo -> cuenta_id (auto-crea desde catalogo si no existe)
        movimientos = []
        for linea in dto.lineas:
            codigo = (linea.cuenta_codigo or "").strip()
            if not codigo.isdigit():
                raise ValidationError(
                    {"lineas": f"El codigo de cuenta '{codigo}' no es un codigo PUC numerico."}
                )
            cuenta = self._obtener_o_crear_cuenta(codigo)
            if cuenta.nivel != 6:
                raise ValidationError(
                    {"lineas": f"La cuenta {cuenta.codigo} no es auxiliar nivel 6."}
                )
            movimientos.append(
                {
                    "cuenta_id": cuenta.id,
                    "cuenta_codigo": cuenta.codigo,
                    "debe": linea.debe,
                    "haber": linea.haber,
                    "descripcion": linea.descripcion,
                    "tercero_nit": linea.tercero_nit,
                    "tercero_razon_social": linea.tercero_razon_social,
                    "centro_costo_id": linea.centro_costo_id,
                }
            )

        # 4. Cuadratura obligatoria (partida doble)
        self._validar_cuadratura(movimientos, "APROBADO")

        # 5. Obtener TipoComprobante y generar numero dinámico
        tipo_comprobante = TipoComprobante.objects.filter(
            id=dto.tipo_comprobante_id, activa=True
        ).first()

        if not tipo_comprobante:
            raise ValidationError(
                {"tipo_comprobante": "El tipo de comprobante no existe o esta inactivo."}
            )

        numero = tipo_comprobante.obtener_siguiente_numero()

        # 6. Persistencia via CRUD
        asiento = self.crud.crear_asiento_manual(
            data={
                "numero": numero,
                "numero_comprobante": numero,
                "creado_por_id": getattr(creado_por, "id", None),
                "tipo_comprobante_id": tipo_comprobante.id,
                "periodo_contable_id": periodo.id,
                "fecha": dto.fecha,
                "descripcion": dto.descripcion,
                "estado": "APROBADO",
                "documento_origen_app": dto.app_label,
                "documento_origen_modelo": dto.modelo,
                "documento_origen_id": dto.documento_id,
                "documento_origen_numero": dto.documento_numero,
            },
            movimientos=movimientos,
        )
        self._registrar_aprobacion(asiento)
        return {"id": asiento.id, "uuid": str(asiento.uuid), "numero": asiento.numero}

    # ============================================================================
    # MOTOR DE PLANTILLAS CONTABLES (Fase 3) — Partida Doble Completa
    # ============================================================================

    # Mapeo TipoTransaccion enum value -> tipo motor (VENTA/COMPRA/GASTO/NOMINA)
    _TIPO_TRANSACCION_A_MOTOR: dict[str, str] = {
        "VENTA_FACTURA": "VENTA",
        "VENTA_NOTA_CREDITO": "VENTA",
        "VENTA_NOTA_DEBITO": "VENTA",
        "SALIDA_INVENTARIO_VENTA": "VENTA",
        "RECAUDO_CLIENTE": "VENTA",
        "COMPRA_GASTO": "COMPRA",
        "COMPRA_NOTA_CREDITO": "COMPRA",
        "COMPRA_INVENTARIO": "COMPRA",
        "ACTIVO_FIJO_COMPRA": "COMPRA",
        "PAGO_PROVEEDOR": "COMPRA",
        "INVENTARIO_COSTO_VENTA": "GASTO",
        "BAJA_INVENTARIO": "GASTO",
        "AJUSTE_INVENTARIO": "GASTO",
        "NOMINA_LIQUIDACION": "NOMINA",
        "NOMINA_PROVISION": "NOMINA",
        "NOMINA_PAGO": "NOMINA",
        "NOMINA_RETIRO": "NOMINA",
    }

    # Mapeo ORIGEN_VALOR -> tipo_impuesto en ImpuestoDTO
    _ORIGEN_A_IMPUESTO_TIPOS: dict[str, tuple] = {
        "IVA_GENERADO": ("IVA", "IVA_GENERADO"),
        "IVA_DESCONTABLE": ("IVA_DESCONTABLE",),
        "RETEFUENTE": ("RETEFUENTE",),
        "RETEICA": ("RETEICA",),
        "RETEIVA": ("RETEIVA",),
    }

    def _resolver_tipo_motor(self, tipo_transaccion_value: str) -> str | None:
        """Convierte un TipoTransaccion.value a tipo motor (VENTA/COMPRA/GASTO/NOMINA)."""
        return self._TIPO_TRANSACCION_A_MOTOR.get(tipo_transaccion_value or "")

    def _resolver_valor_origen(self, origen_valor: str, dto) -> Decimal:
        """Resuelve el monto del DTO correspondiente a un ORIGEN_VALOR."""
        if origen_valor == "SALDO_BASE":
            return Decimal(str(dto.subtotal or "0"))
        if origen_valor == "TOTAL_DOCUMENTO":
            return Decimal(str(dto.total or "0"))
        tipos_buscados = self._ORIGEN_A_IMPUESTO_TIPOS.get(origen_valor)
        if not tipos_buscados or not getattr(dto, "impuestos", None):
            return Decimal("0.00")
        return sum(
            Decimal(str(imp.valor)) for imp in dto.impuestos if imp.tipo_impuesto in tipos_buscados
        ) or Decimal("0.00")

    def _generar_movimientos_desde_plantilla(self, dto, lineas: list) -> list[dict[str, Any]]:
        """Genera movimientos a partir de LineaPlantilla + DTO. Omite lineas con valor cero."""
        movimientos = []
        for idx, linea in enumerate(lineas, start=1):
            valor_bruto = self._resolver_valor_origen(linea.origen_valor, dto)
            if valor_bruto <= Decimal("0.00"):
                continue
            valor = (valor_bruto * linea.porcentaje_aplicar / Decimal("100")).quantize(
                Decimal("0.01")
            )
            if valor <= Decimal("0.00"):
                continue

            cuenta = linea.cuenta_contable
            if not cuenta:
                raise ValidationError(
                    {
                        "plantilla": f"La linea {idx} ({linea.origen_valor}) no tiene cuenta contable asignada."
                    }
                )

            descripcion_linea = (
                linea.descripcion or f"{linea.get_origen_valor_display()} - {dto.descripcion}"
            )
            movimientos.append(
                {
                    "cuenta_id": cuenta.id,
                    "cuenta_codigo": cuenta.codigo,
                    "debe": valor if linea.naturaleza == "DEBE" else Decimal("0.00"),
                    "haber": valor if linea.naturaleza == "HABER" else Decimal("0.00"),
                    "descripcion": descripcion_linea,
                    "orden": idx,
                }
            )
        return movimientos

    def _persistir_impuestos_documento(self, asiento, dto) -> None:
        """Bulk-inserta ImpuestoDocumento para cada impuesto del DTO con valor > 0."""
        from apps.contabilidad.models import ImpuestoDocumento

        impuestos = getattr(dto, "impuestos", None)
        if not impuestos:
            return

        doc_origen = getattr(dto, "documento_origen", None)
        app_label = getattr(doc_origen, "app_label", "") if doc_origen else ""
        modelo = getattr(doc_origen, "modelo", "") if doc_origen else ""
        doc_id = getattr(doc_origen, "id", 0) if doc_origen else 0

        registros = [
            ImpuestoDocumento(
                asiento=asiento,
                tipo=imp.tipo_impuesto,
                base=Decimal(str(imp.base_imponible)),
                porcentaje=Decimal(str(imp.porcentaje)),
                valor=Decimal(str(imp.valor)),
                cuenta_codigo=imp.cuenta_codigo or None,
                documento_origen_app=app_label,
                documento_origen_modelo=modelo,
                documento_origen_id=doc_id or 0,
            )
            for imp in impuestos
            if Decimal(str(imp.valor)) > Decimal("0.00")
        ]
        if registros:
            ImpuestoDocumento.objects.bulk_create(registros, ignore_conflicts=True)

    @transaction.atomic
    def contabilizar_con_plantilla(
        self,
        dto,
        tipo_transaccion_override: str | None = None,
        tipo_comprobante_id: int | None = None,
        periodo_uuid: str | None = None,
        creado_por: Any = None,
    ) -> dict[str, Any]:
        """
        Motor de Plantillas Contables (Fase 3).

        Genera un AsientoContable con partida doble completa usando LineaPlantilla.
        Flujo: validar periodo -> resolver plantilla -> generar movimientos -> cuadratura -> persistir.

        Args:
            dto: TransaccionEconomica DTO con subtotal, impuestos, total y documento_origen.
            tipo_transaccion_override: Si se provee, sobreescribe la deteccion automatica
                del tipo motor desde dto.tipo.
            tipo_comprobante_id: ID de TipoComprobante para numeracion dinamica (opcional).
            periodo_uuid: UUID del PeriodoContable (opcional; si None no se vincula).

        Returns:
            {'id': int, 'uuid': str, 'numero': str}
        """
        from apps.contabilidad.services.selectors import PlantillaContableSelector

        # 1. Validar periodo
        periodo_del_asiento = self._periodo_de(dto.fecha)

        # 2. Resolver tipo motor
        tipo_raw = tipo_transaccion_override or (
            dto.tipo.value if hasattr(dto.tipo, "value") else str(dto.tipo)
        )
        tipo_motor = self._resolver_tipo_motor(tipo_raw)
        if not tipo_motor:
            raise ValidationError(
                {
                    "tipo_transaccion": (
                        f'No se puede determinar el tipo motor para "{tipo_raw}". '
                        "Use tipo_transaccion_override con uno de: VENTA, COMPRA, GASTO, NOMINA."
                    )
                }
            )

        # 3. Resolver plantilla activa
        plantilla = PlantillaContableSelector.obtener_motor_plantilla(tipo_motor)
        if not plantilla:
            raise ValidationError(
                {
                    "plantilla": (
                        f'No existe PlantillaContable activa para tipo_transaccion="{tipo_motor}". '
                        "Cree una PlantillaContable con sus LineaPlantilla en la configuracion contable."
                    )
                }
            )

        # 4. Generar movimientos desde lineas
        lineas = list(plantilla.lineas.select_related("cuenta_contable").order_by("orden"))
        if not lineas:
            raise ValidationError(
                {
                    "plantilla": (
                        f'La PlantillaContable "{plantilla.nombre or tipo_motor}" no tiene '
                        "LineaPlantilla configuradas."
                    )
                }
            )

        movimientos = self._generar_movimientos_desde_plantilla(dto, lineas)

        # 5. Cuadratura obligatoria — partida doble estricta (NIIF PYMES)
        self._validar_cuadratura(movimientos, "APROBADO")

        # 6. Numero de asiento (con TipoComprobante si se provee)
        numero = self._generar_numero_asiento("MOTOR")
        tipo_comp_id_resolved = None
        if tipo_comprobante_id:
            tipo_comp = TipoComprobante.objects.filter(id=tipo_comprobante_id, activa=True).first()
            if tipo_comp:
                numero = tipo_comp.obtener_siguiente_numero()
                tipo_comp_id_resolved = tipo_comp.id

        # 7. El periodo lo fija la fecha; si se indico otro, se rechaza
        if periodo_uuid and str(periodo_uuid) != str(periodo_del_asiento.uuid):
            raise ValidationError(
                {"periodo": "El periodo indicado no corresponde a la fecha del documento."}
            )

        # 8. Persistir via crud_service.crear_asiento_manual (soporta periodo_contable_id)
        doc_origen = getattr(dto, "documento_origen", None)
        asiento = self.crud.crear_asiento_manual(
            data={
                "numero": numero,
                "numero_comprobante": numero if tipo_comp_id_resolved else None,
                "creado_por_id": getattr(creado_por, "id", None),
                "fecha": dto.fecha,
                "descripcion": dto.descripcion,
                "estado": "APROBADO",
                "tipo_comprobante_id": tipo_comp_id_resolved,
                "periodo_contable_id": periodo_del_asiento.id,
                "documento_origen_app": getattr(doc_origen, "app_label", "") if doc_origen else "",
                "documento_origen_modelo": getattr(doc_origen, "modelo", "") if doc_origen else "",
                "documento_origen_id": getattr(doc_origen, "id", None) if doc_origen else None,
                "documento_origen_numero": getattr(doc_origen, "numero", "") if doc_origen else "",
            },
            movimientos=movimientos,
        )

        self._registrar_aprobacion(asiento)

        # 9. Persistir ImpuestoDocumento (trazabilidad fiscal)
        self._persistir_impuestos_documento(asiento, dto)

        logger.info(
            "[MotorPlantillas] Asiento %s creado tipo=%s plantilla=%s",
            asiento.numero,
            tipo_motor,
            plantilla.id,
        )
        return {"id": asiento.id, "uuid": str(asiento.uuid), "numero": asiento.numero}

    @transaction.atomic
    def sincronizar_cuentas_plan(self) -> dict[str, Any]:
        """
        Crea en CuentaContable todas las entradas del CatalogoMaestroNIIF
        que aun no existen. Idempotente — no duplica registros.
        Usado por la accion POST /cuentas-contables/sincronizar/.
        """

        codigos_existentes = set(CuentaContable.objects.all().values_list("codigo", flat=True))

        catalogo = list(
            CatalogoMaestroNIIF.objects.filter(activa=True)
            .values("codigo", "nombre", "nivel")
            .order_by("codigo")
        )

        a_crear = []
        for entry in catalogo:
            if entry["codigo"] in codigos_existentes:
                continue
            tipo = self._DIGITO_TIPO.get(entry["codigo"][0] if entry["codigo"] else "", "GASTO")
            a_crear.append(
                CuentaContable(
                    codigo=entry["codigo"],
                    nombre=entry["nombre"],
                    tipo=tipo,
                    nivel=entry["nivel"],
                    activa=True,
                )
            )

        if a_crear:
            CuentaContable.objects.bulk_create(a_crear, ignore_conflicts=True)

        return {
            "creadas": len(a_crear),
            "total_catalogo": len(catalogo),
            "total_plan": CuentaContable.objects.all().count(),
        }

    # ============================================================================
    # CATÁLOGO MAESTRO NIIF
    # ============================================================================

    _TIPO_PREFIJO_MAP = {
        "ACTIVO": "1",
        "PASIVO": "2",
        "PATRIMONIO": "3",
        "INGRESO": "4",
        "GASTO": "5",
        "COSTO": "6",
    }

    def buscar_catalogo_niif_por_tipo(
        self, tipo: str, search: str = "", nivel: str | None = None
    ) -> list[dict[str, Any]]:
        prefijo = self._TIPO_PREFIJO_MAP.get((tipo or "").upper())
        if not prefijo:
            raise ValidationError(
                {"tipo": f'Tipo "{tipo}" no valido. Opciones: {list(self._TIPO_PREFIJO_MAP)}'}
            )

        qs = CatalogoMaestroNIIF.objects.filter(
            codigo__startswith=prefijo,
            activa=True,
        ).only("id", "codigo", "nombre", "nivel", "naturaleza")

        if search:
            qs = qs.filter(Q(codigo__icontains=search) | Q(nombre__icontains=search))

        if nivel:
            with contextlib.suppress(ValueError, TypeError):
                qs = qs.filter(nivel=int(nivel))

        return list(
            qs.values("id", "codigo", "nombre", "nivel", "naturaleza").order_by("codigo")[:50]
        )

    def materializar_catalogo_niif(self, codigo: str) -> CatalogoMaestroNIIF:
        from apps.contabilidad.choices.choices import CATALOGO_NIIF_COLOMBIA

        catalogo_map = {c[0]: c for c in CATALOGO_NIIF_COLOMBIA}
        if codigo not in catalogo_map:
            raise ValidationError(
                {"codigo": f'Codigo "{codigo}" no encontrado en el catalogo NIIF Colombia'}
            )

        codigo_niif, nombre, nivel, naturaleza = catalogo_map[codigo]

        cuenta, _ = CatalogoMaestroNIIF.objects.update_or_create(
            codigo=codigo_niif,
            defaults={
                "nombre": nombre,
                "nivel": nivel,
                "naturaleza": naturaleza,
                "activa": True,
            },
        )
        return cuenta

    # ============================================================================
    # MOTOR DE PLANTILLAS — AUTO-INFERENCIA DESDE EXTRACTORES (Fase 3 v3.17.0)
    # ============================================================================

    # Mapeo concepto de LineaTransaccion -> origen_valor de LineaPlantilla
    _CONCEPTO_A_ORIGEN: dict[str, str] = {
        "INGRESO_PRINCIPAL": "SALDO_BASE",
        "GASTO_GENERAL": "SALDO_BASE",
        "DEVOLUCION_VENTA": "SALDO_BASE",
        "DEVOLUCION_COMPRA": "SALDO_BASE",
        "SALARIO_BASICO": "SALDO_BASE",
        "AUXILIO_TRANSPORTE": "SALDO_BASE",
        "HORAS_EXTRAS": "SALDO_BASE",
        "PROVISION_CESANTIAS": "SALDO_BASE",
        "PROVISION_VACACIONES": "SALDO_BASE",
        "IVA_GENERADO": "IVA_GENERADO",
        "IVA_DESCONTABLE": "IVA_DESCONTABLE",
        "RETEFUENTE": "RETEFUENTE",
        "RETEICA": "RETEICA",
        "RETEIVA": "RETEIVA",
        "CXC_CLIENTES": "TOTAL_DOCUMENTO",
        "PASIVO_COMPRA_GASTO": "TOTAL_DOCUMENTO",
        "NOMINA_POR_PAGAR": "TOTAL_DOCUMENTO",
        "PROVEEDOR_POR_PAGAR": "TOTAL_DOCUMENTO",
    }

    @transaction.atomic
    def duplicar_plantilla(self, plantilla_uuid):
        """Copia una plantilla (y sus lineas) como borrador inactivo para personalizarla."""
        from apps.contabilidad.models import PlantillaContable

        origen = PlantillaContable.objects.get(uuid=plantilla_uuid)
        copia = PlantillaContable.objects.create(
            nombre=f"Copia de {origen.nombre or origen.tipo_transaccion or 'plantilla'}"[:100],
            tipo_transaccion=origen.tipo_transaccion,
            clase=origen.clase,
            activo=False,
        )
        for linea in origen.lineas.all().order_by("orden"):
            linea.pk = None
            linea.id = None
            linea.uuid = uuid_lib.uuid4()
            linea.plantilla = copia
            linea.save(force_insert=True)
        return copia

    @transaction.atomic
    def inferir_y_crear_plantilla_desde_documento(
        self,
        app_label: str,
        modelo: str,
        documento_id: int,
    ) -> Any:
        """
        Infiere y crea una PlantillaContable borrador (activo=False) a partir
        del extractor correspondiente al app_label indicado.

        Pull Model: instancia el extractor del app_label, extrae el DTO del
        documento especifico, infiere tipo_motor y lineas desde ReglaContable,
        y persiste la plantilla. No introduce dependencias circulares — la
        plantilla pertenece a Contabilidad, los extractores leen de los apps origen.

        Lineas con cuenta_hint o ReglaContable disponible son pre-pobladas.
        Lineas sin cuenta resolvible son omitidas; el usuario las agrega en el editor.

        Args:
            app_label: App de origen ('facturas', 'gastos', 'empleados').
            modelo: Modelo del documento ('Factura', 'DocumentoSoporte', etc.).
            documento_id: PK del documento en el app origen.

        Returns:
            PlantillaContable recien creada (activo=False).

        Raises:
            ValidationError si el extractor no existe o el DTO no se puede obtener.
        """
        from apps.contabilidad.integracion.extractores import extractores_disponibles
        from apps.contabilidad.models import LineaPlantilla, PlantillaContable, ReglaContable

        _disponibles = extractores_disponibles("facturas", "gastos", "nomina")
        _EXTRACTORES = {
            ("empleados" if nombre == "nomina" else nombre): cls
            for nombre, cls in _disponibles.items()
        }

        extractor_cls = _EXTRACTORES.get(app_label)
        if not extractor_cls:
            raise ValidationError(
                {
                    "app_label": (
                        f'No hay extractor configurado para app_label="{app_label}". '
                        "Tipos soportados: facturas, gastos, empleados."
                    )
                }
            )

        # 1. Obtener DTO via extractor (Pull Model — sin importar de apps origen)
        dto = None
        try:
            extractor = extractor_cls()
            for candidate in extractor.extraer_pendientes():
                origen = candidate.documento_origen
                if (
                    origen.app_label == app_label
                    and origen.modelo == modelo
                    and origen.id == documento_id
                ):
                    dto = candidate
                    break
        except Exception as exc_ext:
            logger.warning(
                "[inferir_plantilla] Error en extractor %s para %s/%s/%s: %s",
                extractor_cls.__name__,
                app_label,
                modelo,
                documento_id,
                exc_ext,
            )

        if not dto:
            raise ValidationError(
                {
                    "documento": (
                        f"No se pudo obtener el DTO de transaccion para "
                        f"{app_label}.{modelo} id={documento_id}. "
                        "El documento puede no estar en estado pendiente o puede no existir."
                    )
                }
            )

        # 2. Resolver tipo motor (VENTA / COMPRA / GASTO / NOMINA)
        tipo_raw = dto.tipo.value if hasattr(dto.tipo, "value") else str(dto.tipo)
        tipo_motor = self._resolver_tipo_motor(tipo_raw)
        if not tipo_motor:
            raise ValidationError(
                {
                    "tipo_transaccion": (
                        f'No se puede inferir tipo motor para "{tipo_raw}". '
                        "Asegure que TipoTransaccion esta mapeado en _TIPO_TRANSACCION_A_MOTOR."
                    )
                }
            )

        # 3. Crear cabecera de PlantillaContable como borrador (o reutilizar el que ya quedo sugerido:
        # pedirla varias veces no debe apilar borradores iguales).
        nombre_sugerida = f"Plantilla Sugerida - {tipo_motor} ({app_label})"
        existente = PlantillaContable.objects.filter(nombre=nombre_sugerida, activo=False).first()
        if existente is not None:
            return existente
        plantilla = PlantillaContable.objects.create(
            nombre=nombre_sugerida,
            tipo_transaccion=tipo_motor,
            activo=False,
        )

        # 4. Cargar ReglaContable como mapa concepto -> cuenta_codigo
        reglas_map: dict[str, str] = dict(
            ReglaContable.objects.filter(
                tipo_transaccion=tipo_raw,
                activo=True,
            ).values_list("concepto", "cuenta_codigo")
        )

        orden = 1
        lineas_creadas = 0
        origenes_procesados: set = set()

        # 5. Construir LineaPlantilla por cada LineaTransaccion del DTO
        for linea in dto.lineas:
            origen_valor = self._CONCEPTO_A_ORIGEN.get(linea.concepto, "SALDO_BASE")
            naturaleza = "DEBE" if (linea.lado or "DEBE") == "DEBE" else "HABER"

            codigo_candidato = (
                str(linea.cuenta_hint).strip()
                if getattr(linea, "cuenta_hint", None)
                else reglas_map.get(linea.concepto)
            )
            if not codigo_candidato:
                continue

            try:
                cuenta = self._obtener_o_crear_cuenta(codigo_candidato)
            except Exception as exc_c:
                logger.warning(
                    "[inferir_plantilla] No se pudo resolver cuenta %s para %s: %s",
                    codigo_candidato,
                    linea.concepto,
                    exc_c,
                )
                continue

            LineaPlantilla.objects.create(
                plantilla=plantilla,
                cuenta_contable=cuenta,
                naturaleza=naturaleza,
                origen_valor=origen_valor,
                porcentaje_aplicar=Decimal("100.00"),
                orden=orden,
                descripcion=f"{linea.concepto} (sugerido)",
            )
            origenes_procesados.add(origen_valor)
            orden += 1
            lineas_creadas += 1

        # 6. Lineas adicionales desde ImpuestoDTO (evita duplicar origenes ya procesados)
        _ORIGEN_IMPUESTO = {
            "IVA_GENERADO": "IVA_GENERADO",
            "IVA_DESCONTABLE": "IVA_DESCONTABLE",
            "RETEFUENTE": "RETEFUENTE",
            "RETEICA": "RETEICA",
            "RETEIVA": "RETEIVA",
        }
        for imp in getattr(dto, "impuestos", []):
            origen_imp = _ORIGEN_IMPUESTO.get(imp.tipo_impuesto)
            if not origen_imp or origen_imp in origenes_procesados:
                continue
            if Decimal(str(imp.valor)) <= Decimal("0.00"):
                continue

            codigo_imp = (
                str(imp.cuenta_codigo).strip()
                if getattr(imp, "cuenta_codigo", None)
                else reglas_map.get(imp.tipo_impuesto)
            )
            if not codigo_imp:
                continue

            try:
                cuenta_imp = self._obtener_o_crear_cuenta(codigo_imp)
            except Exception as exc_i:
                logger.warning(
                    "[inferir_plantilla] No se pudo resolver cuenta impuesto %s: %s",
                    imp.tipo_impuesto,
                    exc_i,
                )
                continue

            # Naturaleza segun tipo de motor y tipo de impuesto
            if imp.tipo_impuesto == "IVA_GENERADO":
                nat_imp = "HABER" if tipo_motor == "VENTA" else "DEBE"
            elif imp.tipo_impuesto == "IVA_DESCONTABLE":
                nat_imp = "DEBE"
            else:
                # Retenciones: DEBE para ventas (reducen CxC), HABER para compras
                nat_imp = "DEBE" if tipo_motor == "VENTA" else "HABER"

            LineaPlantilla.objects.create(
                plantilla=plantilla,
                cuenta_contable=cuenta_imp,
                naturaleza=nat_imp,
                origen_valor=origen_imp,
                porcentaje_aplicar=Decimal("100.00"),
                orden=orden,
                descripcion=f"{imp.tipo_impuesto} (sugerido)",
            )
            origenes_procesados.add(origen_imp)
            orden += 1
            lineas_creadas += 1

        logger.info(
            "[inferir_plantilla] PlantillaContable uuid=%s creada — "
            "tipo=%s app=%s modelo=%s id=%s lineas=%s",
            plantilla.uuid,
            tipo_motor,
            app_label,
            modelo,
            documento_id,
            lineas_creadas,
        )
        return plantilla

    # ============================================================================
    # ORQUESTACIÓN DE INTEGRACIÓN (ETL PULL MODEL)
    # ============================================================================

    def ejecutar_integracion_completa(self) -> dict[str, Any]:
        """
        Ejecuta todos los extractores registrados para sincronizar datos
        de aplicaciones externas hacia contabilidad.

        [ARCHITECTURE v3.5] - Pull Model
        Este método es el punto de entrada para las tareas programadas (Celery)
        o activaciones manuales de sincronización contable.
        """
        from apps.contabilidad.integracion.extractores import extractores_disponibles

        extractores = [cls() for cls in extractores_disponibles().values()]

        resumen = {"extractores": {}}
        ultimo = AsientoContable.objects.order_by("-id").values_list("id", flat=True).first() or 0

        for ext in extractores:
            nombre = ext.__class__.__name__
            try:
                # AbstractExtractor.contabilizar_pendientes handles the loop and Contabilizador
                stats = ext.contabilizar_pendientes()
                resumen["extractores"][nombre] = stats
                logger.info(f"[INTEGRACION] {nombre} completado: {stats}")
            except Exception as e:
                logger.exception(f"[INTEGRACION] Fallo crítico en extractor {nombre}")
                resumen["extractores"][nombre] = {"error": str(e)}

        if settings.CONTABILIDAD_APROBACION_AUTOMATICA:
            # Solo lo que acaba de crear esta integracion; lo manual lo aprueba una persona.
            resumen["aprobados"], resumen["sin_aprobar"] = 0, []
            for asiento in AsientoContable.objects.filter(
                id__gt=ultimo, estado="BORRADOR", documento_origen_id__isnull=False
            ):
                try:
                    self.aprobar_asiento(asiento.id)
                    resumen["aprobados"] += 1
                except Exception as e:
                    resumen["sin_aprobar"].append(f"{asiento.numero}: {e}")
        return resumen
