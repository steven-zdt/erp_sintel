"""
RetencionesService - Lógica de negocio para retenciones (v3.7.1).

Responsabilidades:
- Obtener configuración de retenciones por tercero (CLIENTE, PROVEEDOR)
- Calcular montos de retención
- Crear registros de retención
- Listar retenciones por documento
- Reversar retenciones (notas de crédito)

Pull Model:
- Cada retención está vinculada a un documento en otra app (Factura, Gasto, etc.)
- Las retenciones se consultan vía HTTP API, no con imports directos
- Contabilidad es el SSoT para cálculos y configuración
"""

from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Sum

from apps.contabilidad.models import (
    ConfiguracionRetenciones,
    Retencion,
)


class RetencionesService:
    """
    Servicio centralizado para gestión de retenciones en Contabilidad.
    """

    @staticmethod
    def obtener_retenciones_desde_tercero(
        nit: str | None,
        tipo_tercero: str,
        naturaleza: str = "VENTA",
    ) -> dict[str, Any]:
        """
        Obtiene configuración de retenciones para un tercero específico.

        Lógica:
        1. Busca configuración específica por (tipo_tercero, nit, naturaleza)
        2. Si no existe, busca default (tipo_tercero, nit=None, naturaleza)
        3. Si no existe default, retorna dict con todos los ceros

        Args:
            nit: NIT del tercero (normalizado: sin puntos ni guiones)
            tipo_tercero: 'CLIENTE', 'PROVEEDOR', 'EMPLEADO'
            naturaleza: 'VENTA', 'COMPRA'

        Returns:
            Dict con estructura:
            {
                'aplica_retefuente': bool,
                'retefuente_porcentaje': Decimal,
                'aplica_reteica': bool,
                'reteica_porcentaje': Decimal,
                'aplica_reteiva': bool,
                'reteiva_porcentaje': Decimal,
            }
        """
        if not nit or not tipo_tercero:
            return {
                "aplica_retefuente": False,
                "retefuente_porcentaje": Decimal("0.00"),
                "aplica_reteica": False,
                "reteica_porcentaje": Decimal("0.00"),
                "aplica_reteiva": False,
                "reteiva_porcentaje": Decimal("0.00"),
            }

        # Normalizar NIT (remover puntos, guiones, espacios)
        nit_normalizado = str(nit).strip().replace(".", "").replace("-", "")

        resultado = {
            "aplica_retefuente": False,
            "retefuente_porcentaje": Decimal("0.00"),
            "aplica_reteica": False,
            "reteica_porcentaje": Decimal("0.00"),
            "aplica_reteiva": False,
            "reteiva_porcentaje": Decimal("0.00"),
        }

        # Buscar retenciones específicas por NIT
        for tipo_ret in ["RETEFUENTE", "RETEICA", "RETEIVA"]:
            config = ConfiguracionRetenciones.objects.filter(
                tipo_tercero=tipo_tercero,
                naturaleza=naturaleza,
                tipo_retencion=tipo_ret,
                activa=True,
                nit_tercero=nit_normalizado,
            ).first()

            if not config:
                # Buscar default (nit_tercero=None)
                config = ConfiguracionRetenciones.objects.filter(
                    tipo_tercero=tipo_tercero,
                    naturaleza=naturaleza,
                    tipo_retencion=tipo_ret,
                    activa=True,
                    nit_tercero__isnull=True,
                ).first()

            if config and config.porcentaje_por_defecto > 0:
                key_aplica = f"aplica_{tipo_ret.lower()}"
                key_porcentaje = f"{tipo_ret.lower()}_porcentaje"
                resultado[key_aplica] = True
                resultado[key_porcentaje] = config.porcentaje_por_defecto

        return resultado

    # ------------------------------------------------------------------
    # Retenciones configuradas EN el tercero (cliente / proveedor)
    # ------------------------------------------------------------------

    TIPOS_RETENCION = ("retefuente", "reteica", "reteiva")
    CAMPOS_RETENCION_TERCERO = ("es_retenedor",) + tuple(
        campo for t in TIPOS_RETENCION for campo in (f"aplica_{t}", f"{t}_porcentaje")
    )

    @staticmethod
    def depurar_retenciones_tercero(payload: dict, instancia=None) -> dict:
        """
        Deja coherentes los datos de retencion que se capturan al crear/editar un cliente o
        proveedor (el RUT dice si es retenedor y a que tarifas):

        - Un PATCH que no toca ninguno de estos campos no los reinicia.
        - Los que no llegan se toman de la instancia (no de un default).
        - Si no es retenedor, todo queda en no/0; si una retencion no aplica, su porcentaje es 0.
        - Una retencion que aplica exige un porcentaje mayor a 0 y hasta 100.
        """
        from rest_framework.exceptions import ValidationError

        campos = RetencionesService.CAMPOS_RETENCION_TERCERO
        if not any(c in payload for c in campos):
            return payload

        def actual(campo, defecto):
            if campo in payload:
                return payload[campo]
            return getattr(instancia, campo, defecto) if instancia is not None else defecto

        es_retenedor = bool(actual("es_retenedor", False))
        payload["es_retenedor"] = es_retenedor
        for tipo in RetencionesService.TIPOS_RETENCION:
            aplica = es_retenedor and bool(actual(f"aplica_{tipo}", False))
            try:
                porcentaje = Decimal(str(actual(f"{tipo}_porcentaje", 0) or 0))
            except ArithmeticError:
                raise ValidationError({f"{tipo}_porcentaje": "Porcentaje no numerico."}) from None
            if aplica and not (Decimal("0") < porcentaje <= Decimal("100")):
                raise ValidationError(
                    {
                        f"{tipo}_porcentaje": (
                            "Indique el porcentaje de retencion (mayor a 0 y hasta 100)."
                        )
                    }
                )
            payload[f"aplica_{tipo}"] = aplica
            payload[f"{tipo}_porcentaje"] = porcentaje if aplica else Decimal("0")
        return payload

    @staticmethod
    @transaction.atomic
    def sincronizar_configuracion_tercero(
        *, tercero, tipo_tercero: str, naturaleza: str
    ) -> list[ConfiguracionRetenciones]:
        """
        Refleja en `ConfiguracionRetenciones` lo capturado en el tercero (cliente/proveedor):
        una fila por tipo de retencion y NIT. Es la tabla que consumen Ventas, Gastos y demas
        modulos via `obtener_retenciones_desde_tercero`, asi el dato se captura una sola vez.
        Una retencion que no aplica queda en 0 (y asi tampoco hereda el default del tipo).
        """
        nit = str(tercero.numero_documento or "").strip().replace(".", "").replace("-", "")
        if not nit:
            return []
        filas = []
        for tipo in RetencionesService.TIPOS_RETENCION:
            aplica = bool(tercero.es_retenedor and getattr(tercero, f"aplica_{tipo}"))
            porcentaje = getattr(tercero, f"{tipo}_porcentaje") if aplica else Decimal("0")
            config = ConfiguracionRetenciones.objects.filter(
                tipo_tercero=tipo_tercero,
                nit_tercero=nit,
                tipo_retencion=tipo.upper(),
                naturaleza=naturaleza,
                activa=True,
            ).first()
            if config is None:
                config = ConfiguracionRetenciones(
                    tipo_tercero=tipo_tercero,
                    nit_tercero=nit,
                    tipo_retencion=tipo.upper(),
                    naturaleza=naturaleza,
                )
            config.porcentaje_por_defecto = Decimal(str(porcentaje))
            config.save()
            filas.append(config)
        return filas

    @staticmethod
    def calcular_monto_retencion(
        tipo: str,
        porcentaje: Decimal,
        base: Decimal,
    ) -> Decimal:
        """
        Calcula el monto de una retención.

        Formula: monto = (base * porcentaje) / 100

        Args:
            tipo: RETEFUENTE, RETEICA, RETEIVA (solo informativo)
            porcentaje: Tasa de retención (ej: 3.5)
            base: Monto base para calcular (ej: subtotal)

        Returns:
            Monto retenido (Decimal)
        """
        if not porcentaje or porcentaje == 0 or not base:
            return Decimal("0.00")

        monto = (Decimal(str(base)) * Decimal(str(porcentaje))) / Decimal("100")
        return monto

    @staticmethod
    def crear_retencion(
        tipo: str,
        porcentaje: Decimal = Decimal("0.00"),
        base: Decimal = Decimal("0.00"),
        documento_origen_app: str = "",
        documento_origen_modelo: str = "",
        documento_origen_id: int = 0,
        configuracion: ConfiguracionRetenciones | None = None,
        naturaleza: str = "VENTA",
        notas: str = "",
        concepto: str = "",
        **kwargs,
    ) -> Retencion:
        """
        Crea un nuevo registro de retención.

        Args:
            tipo: RETEFUENTE, RETEICA, RETEIVA
            porcentaje: Tasa aplicada (ej: 3.5)
            base: Monto base
            documento_origen_app: ej: 'facturas'
            documento_origen_modelo: ej: 'Factura', 'ItemFactura', 'DocumentoSoporte'
            documento_origen_id: ej: 123
            configuracion: ConfiguracionRetenciones usada (opcional)
            naturaleza: 'VENTA' (cliente retiene) o 'COMPRA' (empresa retiene al proveedor)
            notas: Notas de auditoría
            concepto: concepto de la retención en la fuente (solo RETEFUENTE); vacío = sin clasificar

        Returns:
            Retencion creada (sin guardar si quieres hacer cambios)
        """
        monto = kwargs.get("monto")
        if monto is None:
            monto = RetencionesService.calcular_monto_retencion(tipo, porcentaje, base)
        else:
            monto = Decimal(str(monto))

        retencion = Retencion(
            tipo=tipo,
            porcentaje=Decimal(str(porcentaje)),
            base=Decimal(str(base)),
            monto=monto,
            documento_origen_app=documento_origen_app,
            documento_origen_modelo=documento_origen_modelo,
            documento_origen_id=documento_origen_id,
            configuracion=configuracion,
            naturaleza=naturaleza,
            notas=notas,
            concepto=concepto if tipo == "RETEFUENTE" else "",
        )

        # REM P0-03 (docs/remediation/REM-P0-03.md): idempotencia real --
        # mismo patron que KardexService.registrar_movimiento() (inventario):
        # un retry/doble-click que intente crear la misma retencion activa
        # (mismo documento_origen+tipo, no reversada) devuelve la fila ya
        # existente en vez de fallar o duplicar el monto. El UniqueConstraint
        # de BD (uniq_retencion_documento_origen_tipo_activa) es el respaldo
        # real ante condicion de carrera concurrente; este try/except cubre
        # el caso normal de reintento secuencial con un mensaje de error mas
        # claro que un IntegrityError crudo.
        try:
            with transaction.atomic():
                retencion.save()
        except IntegrityError as exc:
            if "uniq_retencion_documento_origen_tipo_activa" in str(exc) and documento_origen_id:
                existente = Retencion.objects.filter(
                    documento_origen_app=documento_origen_app,
                    documento_origen_modelo=documento_origen_modelo,
                    documento_origen_id=documento_origen_id,
                    tipo=tipo,
                    reversada=False,
                ).first()
                if existente is not None:
                    return existente
            raise
        return retencion

    @staticmethod
    def crear_retenciones_desde_dict(
        retenciones_dict: dict[str, Any] = None,
        documento_origen_app: str = None,
        documento_origen_modelo: str = None,
        documento_origen_id: int = None,
        base: Decimal = None,
        **kwargs,
    ) -> list[Retencion]:
        """
        Crea múltiples retenciones desde un diccionario.

        Dict esperado (ej: desde ItemFactura o Factura):
        {
            'retefuente': 10.50,  # monto o porcentaje
            'retefuente_porcentaje': 3.5,  # si existe, usar este
            'reteica': 5.25,
            'reteica_porcentaje': 1.5,
            'reteiva': 0.00,
            'reteiva_porcentaje': 0.00,
        }

        Args:
            retenciones_dict: Dict con montos/porcentajes
            documento_origen_app: ej: 'facturas'
            documento_origen_modelo: ej: 'Factura'
            documento_origen_id: ID del documento
            base: Monto base (si hay porcentajes pero no montos)

        Returns:
            Lista de Retencion creadas
        """
        retenciones = []
        r_dict = retenciones_dict if retenciones_dict is not None else kwargs.get("ret_dict", {})
        doc_app = documento_origen_app or kwargs.get("documento_origen_app")
        doc_modelo = documento_origen_modelo or kwargs.get("documento_origen_modelo")
        doc_id = documento_origen_id or kwargs.get("documento_origen_id")

        # Validar claves permitidas para evitar diccionarios inválidos silenciosos
        claves_permitidas = {
            "aplica_retefuente",
            "retefuente_porcentaje",
            "retefuente",
            "aplica_reteica",
            "reteica_porcentaje",
            "reteica",
            "aplica_reteiva",
            "reteiva_porcentaje",
            "reteiva",
        }
        for k in r_dict:
            if k not in claves_permitidas:
                raise ValueError(f"Clave de retención no válida: {k}")

        # Buscar un fallback general para el base de entre las bases específicas pasadas en kwargs
        general_base = (
            base
            or kwargs.get("base_retefuente")
            or kwargs.get("base_reteica")
            or kwargs.get("base_reteiva")
        )

        for tipo in ["RETEFUENTE", "RETEICA", "RETEIVA"]:
            tipo_lower = tipo.lower()
            key_monto = tipo_lower
            key_porcentaje = f"{tipo_lower}_porcentaje"

            # Extraer valores
            monto = r_dict.get(key_monto, Decimal("0.00"))
            porcentaje = r_dict.get(key_porcentaje, Decimal("0.00")) or kwargs.get(
                f"porcentaje_{tipo_lower}", Decimal("0.00")
            )
            tipo_base = base or kwargs.get(f"base_{tipo_lower}") or general_base

            # Convertir a Decimal
            monto = Decimal(str(monto or 0))
            porcentaje = Decimal(str(porcentaje or 0))

            # Si hay porcentaje pero no monto, calcular
            if porcentaje and not monto and tipo_base:
                monto = RetencionesService.calcular_monto_retencion(tipo, porcentaje, tipo_base)

            if monto > 0:
                retencion = RetencionesService.crear_retencion(
                    tipo=tipo,
                    porcentaje=porcentaje,
                    base=tipo_base or base or monto,  # Si no hay base, usar el monto como base
                    documento_origen_app=doc_app,
                    documento_origen_modelo=doc_modelo,
                    documento_origen_id=doc_id,
                )
                retenciones.append(retencion)

        return retenciones

    @staticmethod
    @transaction.atomic
    def clasificar_retenciones(
        concepto: str,
        *,
        uuids: list[str] | None = None,
        porcentaje: Decimal | None = None,
        naturaleza: str = "COMPRA",
        fecha_inicio=None,
        fecha_fin=None,
        solo_sin_clasificar: bool = True,
    ) -> int:
        """
        Asigna el concepto de la retención en la fuente a un lote de retenciones (solo RETEFUENTE) y devuelve
        cuántas cambió. El lote se elige por `uuids` o por tarifa (`porcentaje`) con rango opcional de fecha del
        asiento. Solo toca `concepto`: montos, bases y asientos no se modifican. Concepto vacío = desclasificar.
        """
        validos = {c for c, _etiqueta in Retencion.CONCEPTO_RETENCION_CHOICES}
        if concepto and concepto not in validos:
            raise ValueError(f"Concepto no válido: {concepto}")
        if not uuids and porcentaje is None:
            raise ValueError("Indique `uuids` o `porcentaje` para elegir las retenciones.")
        qs = Retencion.objects.filter(tipo="RETEFUENTE", reversada=False)
        if uuids:
            qs = qs.filter(uuid__in=uuids)
        else:
            qs = qs.filter(naturaleza=naturaleza, porcentaje=porcentaje)
            if fecha_inicio and fecha_fin:
                from apps.contabilidad.services.selectors import retenciones_con_asiento_aprobado

                en_rango = retenciones_con_asiento_aprobado(fecha_inicio, fecha_fin, estado=None)
                qs = qs.filter(pk__in=en_rango.values("pk"))
        if solo_sin_clasificar and concepto:
            qs = qs.filter(concepto="")
        return qs.update(concepto=concepto)

    @staticmethod
    def listar_retenciones_por_documento(
        documento_origen_app: str,
        documento_origen_modelo: str,
        documento_origen_id: int,
        incluir_reversadas: bool = False,
    ) -> list[Retencion]:
        """
        Lista todas las retenciones de un documento específico.

        Args:
            documento_origen_app: ej: 'facturas'
            documento_origen_modelo: ej: 'Factura'
            documento_origen_id: ID del documento
            incluir_reversadas: Si False, excluye reversadas

        Returns:
            Lista de Retencion
        """
        qs = Retencion.objects.filter(
            documento_origen_app=documento_origen_app,
            documento_origen_modelo=documento_origen_modelo,
            documento_origen_id=documento_origen_id,
        )

        if not incluir_reversadas:
            qs = qs.filter(reversada=False)

        return list(qs.order_by("tipo"))

    @staticmethod
    def total_retenciones_por_documento(
        documento_origen_app: str,
        documento_origen_modelo: str,
        documento_origen_id: int,
        tipo: str | None = None,
    ) -> Decimal:
        """
        Suma todos los montos de retención de un documento.

        Args:
            documento_origen_app: ej: 'facturas'
            documento_origen_modelo: ej: 'Factura'
            documento_origen_id: ID del documento
            tipo: Si se especifica, solo suma ese tipo (RETEFUENTE, RETEICA, RETEIVA)

        Returns:
            Total retenido (Decimal)
        """
        qs = Retencion.objects.filter(
            documento_origen_app=documento_origen_app,
            documento_origen_modelo=documento_origen_modelo,
            documento_origen_id=documento_origen_id,
            reversada=False,
        )

        if tipo:
            qs = qs.filter(tipo=tipo)

        result = qs.aggregate(total=Sum("monto"))
        return result["total"] or Decimal("0.00")

    @staticmethod
    def totales_retenciones_por_documentos(
        documento_origen_app: str,
        documento_origen_modelo: str,
        documento_origen_ids: list[int],
    ) -> dict[int, dict[str, Decimal]]:
        """
        [PERF-N1] Version bulk de total_retenciones_por_documento(): una sola query
        agrupada para N documentos en vez de N queries (una por documento/tipo).
        Pensada para listados (Tabulator) que muestran retefuente/reteica/reteiva
        por fila -- ver FacturaViewSet._build_retenciones_map().

        Args:
            documento_origen_app: ej: 'facturas'
            documento_origen_modelo: ej: 'Factura'
            documento_origen_ids: IDs de los documentos de la pagina actual

        Returns:
            {documento_origen_id: {'RETEFUENTE': Decimal, 'RETEICA': Decimal, 'RETEIVA': Decimal}}
            Los tipos sin retencion para un documento no aparecen en su dict interno
            (tratar como Decimal('0.00') al leer, igual que el metodo no-bulk).
        """
        resultado: dict[int, dict[str, Decimal]] = {}
        if not documento_origen_ids:
            return resultado

        filas = (
            Retencion.objects.filter(
                documento_origen_app=documento_origen_app,
                documento_origen_modelo=documento_origen_modelo,
                documento_origen_id__in=documento_origen_ids,
                reversada=False,
            )
            .values("documento_origen_id", "tipo")
            .annotate(total=Sum("monto"))
        )
        for fila in filas:
            resultado.setdefault(fila["documento_origen_id"], {})[fila["tipo"]] = fila[
                "total"
            ] or Decimal("0.00")
        return resultado

    @staticmethod
    @transaction.atomic
    def reversar_retencion(
        retencion: Retencion,
        documento_reversada_app: str = None,
        documento_reversada_modelo: str = None,
        documento_reversada_id: int = None,
        **kwargs,
    ) -> Retencion:
        """
        Reversa una retención (típicamente desde una nota de crédito).

        Args:
            retencion: Retencion a reversar
            documento_reversada_app: App del documento que reversa (ej: 'facturas')
            documento_reversada_modelo: Modelo que reversa (ej: 'NotaCredito')
            documento_reversada_id: ID del documento que reversa

        Returns:
            Nueva Retencion de reversal
        """
        if retencion.reversada:
            raise ValueError("Retencion ya está reversada")

        # REM P0-03: marcar el original como reversada=True ANTES de crear la
        # fila de reversal (antes se hacia en el orden opuesto). El nuevo
        # UniqueConstraint (uniq_retencion_documento_origen_tipo_activa) solo
        # permite UNA fila activa (reversada=False) por documento_origen+tipo
        # -- si el original todavia no esta marcado reversada=True al insertar
        # la fila de reversal con el mismo documento_origen+tipo (caso "in
        # place", sin documento_reversada_id distinto), la insercion violaria
        # el constraint. El efecto neto committeado es identico; solo cambia
        # el orden dentro de la misma transaccion atomica.
        retencion.reversada = True
        retencion.save(update_fields=["reversada"])

        # Crear retención de reversal (monto negativo)
        retencion_reversal = Retencion(
            tipo=retencion.tipo,
            porcentaje=-retencion.porcentaje,  # Negativo para reversal
            base=retencion.base,
            monto=-retencion.monto,  # Negativo
            documento_origen_app=documento_reversada_app or retencion.documento_origen_app,
            documento_origen_modelo=documento_reversada_modelo or retencion.documento_origen_modelo,
            documento_origen_id=documento_reversada_id or retencion.documento_origen_id,
            configuracion=retencion.configuracion,
            naturaleza=retencion.naturaleza,
            notas=kwargs.get("notas", f"Reversal de Retencion#{retencion.uuid}"),
            retencion_reversada_por=retencion,  # Enlazar al original para cumplir con la aserción del test
        )
        retencion_reversal.save()

        retencion.retencion_reversada_por = retencion_reversal
        retencion.save(update_fields=["retencion_reversada_por"])

        return retencion_reversal

    @staticmethod
    def obtener_retencion_por_uuid(uuid: str) -> Retencion | None:
        """
        Obtiene una retención por su UUID.

        Args:
            uuid: UUID de la retención

        Returns:
            Retencion o None
        """
        try:
            return Retencion.objects.get(uuid=uuid)
        except Retencion.DoesNotExist:
            return None
