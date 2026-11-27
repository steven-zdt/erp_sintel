"""
Main orchestrator for materializing economic transactions into journal entries.

The Contabilizador is the single entry point for all accounting integration.
It takes a TransaccionEconomica DTO, resolves accounts and tax rates,
validates the entry, and persists it atomically.

Usage:
    from apps.contabilidad.integracion.dtos import TransaccionEconomica, TipoTransaccion
    from apps.contabilidad.integracion.contabilizador import Contabilizador

    # Source app builds DTO
    dto = TransaccionEconomica(...)

    # Contabilizador materializes it
    asiento = Contabilizador().contabilizar(dto)
"""

import uuid
from dataclasses import replace
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils.timezone import now as tz_now

from ..models import (
    AsientoContable,
    ImpuestoDocumento,
    MovimientoContable,
    PagoConFondos,
    PeriodoContable,
    Retencion,
)
from .dtos import LineaTransaccion, TerceroSnapshot, TipoTercero, TransaccionEconomica
from .excepciones import (
    AsientoYaExisteError,
    ConfiguracionContableIncompleteError,
    DocumentoAnteriorAlCorteError,
    DocumentoAnuladoError,
)
from .plantilla_builder import construir_movimientos_desde_plantilla, plantilla_motor_para_factura
from .resolver import ResolverCuentas
from .validadores import (
    validar_cuadratura,
    validar_no_vacio,
    validar_periodo_abierto,
)

# Mapa origen_valor (impuesto.tipo) -> columna estructurada de MovimientoContable.
# Hace que la tabla de movimientos del editor registre los valores reales de impuestos
# (no solo debe/haber). base_iva se setea ademas con la base del impuesto de IVA.
_IMPUESTO_A_COLUMNA = {
    "IVA_GENERADO": "iva_generado",
    "IVA_DESCONTABLE": "iva_descontable",
    "RETEFUENTE": "retefuente",
    "RETEICA": "reteica",
}


def _campos_estructurados(tipo: str, valor, base=None) -> dict:
    """Columnas estructuradas del movimiento segun el concepto/tipo (valores reales).

    Los extractores emiten el IVA y las retenciones como lineas propias
    (concepto=IVA_DESCONTABLE, RETEFUENTE, ...) y, en algunos casos, como impuestos de
    una linea (impuesto.tipo + base). Ambos caminos usan este mapeo. base_iva solo se
    setea cuando se conoce la base (camino de impuesto).
    """
    columna = _IMPUESTO_A_COLUMNA.get(tipo)
    if not columna:
        return {}
    campos = {columna: valor}
    if base is not None and tipo in ("IVA_GENERADO", "IVA_DESCONTABLE"):
        campos["base_iva"] = base
    return campos


class Contabilizador:
    """
    Materializes TransaccionEconomica DTOs into journal entries.

    Responsibilities:
    1. Validate transaction data and source document
    2. Infer accounting period from transaction date
    3. Resolve PUC accounts for each line (via ReglaContable + ResolverCuentas)
    4. Build balanced journal entry (must have debit lines and credit lines)
    5. Check idempotence (no duplicate entries for same source document)
    6. Persist atomically with all MovimientoContable records
    7. Handle errors with proper logging and alerting

    Non-responsibilities (handled by caller):
    - Approval/workflow (entries created in BORRADOR state)
    - Blocking business operations (should alert, not prevent)
    - Async processing (caller should handle background vs. sync)
    """

    def __init__(self):
        self.resolver = ResolverCuentas()

    def contabilizar(
        self, transaccion: TransaccionEconomica, permitir_periodo_cerrado: bool = False
    ) -> AsientoContable:
        """
        Materialize economic transaction into journal entry.

        Atomic operation: either succeeds completely or rolls back entirely.

        Args:
            transaccion: Economic transaction DTO
            permitir_periodo_cerrado: only to regenerate an entry that already existed in that period

        Returns:
            Created AsientoContable instance

        Raises:
            Various ContabilidadError subclasses on validation failure
        """
        try:
            with transaction.atomic():
                # 0. Un documento anulado (o su nota/pago) nunca se contabiliza.
                self._validar_no_anulado(transaccion.documento_origen)

                # 0b. Lo anterior o igual al corte de saldos iniciales ya esta en el asiento de apertura.
                self._validar_posterior_al_corte(transaccion)

                # 1. Resolve period from transaction date
                periodo = self._resolver_periodo(transaccion.fecha)
                if not permitir_periodo_cerrado:
                    validar_periodo_abierto(periodo)

                # 3. Check idempotence: no entry exists for this source document
                self._validar_no_existe(transaccion.documento_origen)

                # 4. Build balanced entry with resolved accounts
                asiento = self._construir_asiento(transaccion, periodo)

                # 5. Validate balanced and non-empty
                validar_no_vacio(asiento.debe_total, asiento.haber_total)
                validar_cuadratura(asiento.debe_total, asiento.haber_total)

                # 6. Persist
                asiento.save()

                # 7. Persist movements
                # WARNING: [PERF-A2] bulk_create en vez de .save() por linea -- un
                # extractor procesando un backlog de cientos de documentos pendientes
                # llama contabilizar() una vez por documento; cada linea individual
                # guardada con .save() multiplica los INSERTs (ver
                # extractores/base.py:contabilizar_pendientes). Ninguno de los 2
                # modelos tiene save() propio, asi que bulk_create es seguro aqui). Sigue habiendo una escritura a BD por asiento (no se agrupan
                # movimientos de distintos documentos), preservando el aislamiento de
                # fallos por documento que ya tenia el codigo original.
                movimientos = asiento.movimientos_por_guardar
                for movimiento in movimientos:
                    movimiento.asiento = asiento
                if movimientos:
                    MovimientoContable.objects.bulk_create(movimientos)

                # 8. Persist taxes (ImpuestoDocumento)
                impuestos_doc = getattr(asiento, "impuestos_documento_por_guardar", [])
                for imp_doc in impuestos_doc:
                    imp_doc.asiento = asiento
                if impuestos_doc:
                    ImpuestoDocumento.objects.bulk_create(impuestos_doc)

                # 9. Link the source document's withholdings (the F-350 report reads them via the asiento)
                Retencion.objects.filter(
                    documento_origen_app=asiento.documento_origen_app,
                    documento_origen_modelo=asiento.documento_origen_modelo,
                    documento_origen_id=asiento.documento_origen_id,
                    asiento_contable__isnull=True,
                ).update(asiento_contable=asiento)

                return asiento
        except IntegrityError as exc:
            # WARNING: [PERF-C1] Respaldo del UniqueConstraint
            # uniq_asiento_documento_origen_no_reversado (AsientoContable.Meta).
            # El .exists() de _validar_no_existe() no es atomico frente a otra
            # transaccion concurrente contabilizando el mismo documento_origen; si
            # ambas lo pasan antes de hacer commit, la constraint de base de datos
            # rechaza el segundo INSERT. Se traduce a AsientoYaExisteError para que
            # el llamador (p. ej. BaseExtractor.contabilizar_pendientes) lo trate
            # igual que la ruta normal de idempotencia (conteo en "omitidos").
            if "uniq_asiento_documento_origen_no_reversado" in str(exc):
                raise AsientoYaExisteError(
                    f"Asiento contable ya existe para {transaccion.documento_origen.app_label}."
                    f"{transaccion.documento_origen.modelo}[{transaccion.documento_origen.id}] "
                    f"(detectado por constraint de base de datos ante condicion de carrera)"
                ) from exc
            raise

    def existe_asiento_para(self, app_label: str, modelo: str, id: int) -> bool:
        """
        Check if entry already exists for source document (idempotence check).

        Args:
            app_label: Origin app
            modelo: Model name
            id: Document PK

        Returns:
            True if entry exists, False otherwise
        """
        return AsientoContable.objects.filter(
            documento_origen_app=app_label,
            documento_origen_modelo=modelo,
            documento_origen_id=id,
            documento_origen_reversado=False,  # Count only original, not reverses
        ).exists()

    def reversar_asiento(self, asiento_original: AsientoContable) -> AsientoContable:
        """
        Create reversal entry (opposite signs) for existing journal entry.

        Used for document cancellations, corrections, etc.
        Reversal is linked to original via documento_origen_reversado.

        Args:
            asiento_original: Entry to reverse

        Returns:
            New reversed AsientoContable

        Raises:
            PeriodoCerradoError: If current period is closed (but original can be in past period)
        """
        with transaction.atomic():
            periodo = self._resolver_periodo(tz_now().date())
            validar_periodo_abierto(periodo)

            # Create reversed entry with opposite signs
            fecha_reversal = tz_now().date()
            asiento_reversal = AsientoContable.objects.create(
                fecha=fecha_reversal,
                numero=f"RVER-{fecha_reversal.strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}",
                descripcion=f"REVERSAL: {asiento_original.descripcion}",
                periodo_contable=periodo,
                estado="BORRADOR",
                documento_origen_app=asiento_original.documento_origen_app,
                documento_origen_modelo=asiento_original.documento_origen_modelo,
                documento_origen_id=asiento_original.documento_origen_id,
                documento_origen_reversado=True,
                asiento_reversado_id=asiento_original.id,
            )

            # Mirror movements with inverted signs
            for movimiento_orig in asiento_original.movimientos.all():
                movimiento_orig.id = None  # Reset PK for insert
                movimiento_orig.asiento = asiento_reversal
                movimiento_orig.debe, movimiento_orig.haber = (
                    movimiento_orig.haber,
                    movimiento_orig.debe,
                )
                movimiento_orig.save()

            # Mirror taxes with inverted signs if present
            for imp_orig in asiento_original.impuestos_documento.all():
                from ..models import ImpuestoDocumento

                ImpuestoDocumento.objects.create(
                    asiento=asiento_reversal,
                    tipo=imp_orig.tipo,
                    base=imp_orig.base,
                    porcentaje=imp_orig.porcentaje,
                    valor=-imp_orig.valor,
                    cuenta_codigo=imp_orig.cuenta_codigo,
                    documento_origen_app=imp_orig.documento_origen_app,
                    documento_origen_modelo=imp_orig.documento_origen_modelo,
                    documento_origen_id=imp_orig.documento_origen_id,
                )

            return asiento_reversal

    # ========== Private methods ==========

    def _resolver_periodo(self, fecha) -> PeriodoContable:
        """
        Infer accounting period from transaction date.

        Periods are expected to be monthly, year-aligned.
        Raises PeriodoCerradoError if period closed or not found.

        Args:
            fecha: Transaction date

        Returns:
            Matching PeriodoContable instance
        """
        # Regla general (sin certeza no se asume): sin fecha valida no se busca periodo ni se usa el vigente.
        if fecha is None or not hasattr(fecha, "year"):
            raise ValueError("Documento sin fecha valida: no se contabiliza (revision manual).")
        periodo = PeriodoContable.objects.filter(
            fecha_inicio__lte=fecha,
            fecha_fin__gte=fecha,
        ).first()

        if not periodo:
            raise ValueError(f"No existe periodo contable para {fecha}")

        return periodo

    @staticmethod
    def _validar_posterior_al_corte(transaccion) -> None:
        """Respaldo del corte para cualquier via (extractor, script, API): no se contabiliza dos veces.

        Sin fecha no se decide aqui: `_resolver_periodo` la rechaza (revision manual).
        """
        from apps.core.corte_saldos import (
            es_anterior_o_igual_al_corte,
            fecha_corte_saldos_iniciales,
        )

        if es_anterior_o_igual_al_corte(transaccion.fecha):
            raise DocumentoAnteriorAlCorteError(
                f"{transaccion.documento_origen.numero}: la fecha {transaccion.fecha} es anterior o igual al corte "
                f"de saldos iniciales ({fecha_corte_saldos_iniciales()}); ya esta en el asiento de apertura."
            )

    @staticmethod
    def _validar_no_anulado(documento_origen) -> None:
        """Rechaza contabilizar una Factura ANULADA, la nota o el pago/cobro ligados a ella.

        Regla del usuario (2026-11-13): las facturas en estado ANULADA NUNCA se procesan
        contablemente, sin importar la via (Pull, contabilizar-manual, scripts).
        """
        from apps.facturas.models import Factura, NotaCredito

        app, modelo, pk = documento_origen.app_label, documento_origen.modelo, documento_origen.id
        factura_estado = None
        if (app, modelo) == ("facturas", "Factura"):
            factura_estado = Factura.objects.filter(id=pk).values_list("estado", flat=True).first()
        elif (app, modelo) == ("facturas", "NotaCredito"):
            factura_estado = (
                NotaCredito.objects.filter(id=pk).values_list("factura__estado", flat=True).first()
            )
        elif (app, modelo) == ("proveedores", "PagoProveedor"):
            from apps.proveedores.models import PagoProveedor

            fu = (
                PagoProveedor.objects.filter(id=pk)
                .values_list("cuenta_pagar__factura_uuid", flat=True)
                .first()
            )
            if fu:
                factura_estado = (
                    Factura.objects.filter(uuid=fu).values_list("estado", flat=True).first()
                )
        elif (app, modelo) == ("clientes", "PagoCliente"):
            from apps.clientes.models import PagoCliente

            fu = (
                PagoCliente.objects.filter(id=pk)
                .values_list("cartera__factura_uuid", flat=True)
                .first()
            )
            if fu:
                factura_estado = (
                    Factura.objects.filter(uuid=fu).values_list("estado", flat=True).first()
                )
        if factura_estado == "ANULADA":
            raise DocumentoAnuladoError(
                f"{app}.{modelo}[{pk}] ({documento_origen.numero}) pertenece a una factura ANULADA: no se contabiliza."
            )

    def _validar_no_existe(self, documento_origen) -> None:
        """
        Verify no entry already exists for this source document.

        Idempotence check: prevents duplicate materialization.

        Raises:
            AsientoYaExisteError: If entry exists
        """
        if self.existe_asiento_para(
            documento_origen.app_label,
            documento_origen.modelo,
            documento_origen.id,
        ):
            raise AsientoYaExisteError(
                f"Asiento contable ya existe para {documento_origen.app_label}."
                f"{documento_origen.modelo}[{documento_origen.id}]"
            )

    def _construir_asiento(
        self,
        transaccion: TransaccionEconomica,
        periodo: PeriodoContable,
    ) -> AsientoContable:
        """
        Build journal entry object with resolved accounts and movements.

        Does NOT persist; returns unsaved instance with movements queued.

        Args:
            transaccion: Economic transaction DTO
            periodo: Target accounting period

        Returns:
            Unsaved AsientoContable with movimientos_por_guardar queued
        """
        transaccion = self._separar_fondos_entregados(transaccion)
        asiento = AsientoContable(
            fecha=transaccion.fecha,
            numero=f"ASI-{transaccion.fecha.strftime('%Y%m%d')}-{uuid.uuid4().hex[:8].upper()}",
            descripcion=transaccion.descripcion,
            periodo_contable=periodo,
            estado="BORRADOR",
            documento_origen_app=transaccion.documento_origen.app_label,
            documento_origen_modelo=transaccion.documento_origen.modelo,
            documento_origen_id=transaccion.documento_origen.id,
            documento_origen_numero=transaccion.documento_origen.numero,
            documento_origen_reversado=False,
        )

        # Gate Fase 3 (acotado a facturas VENTA/COMPRA): si hay una PlantillaContable activa para el
        # tipo motor de la factura, la estructura del asiento (lineas, cuentas, naturaleza) la define
        # la plantilla; si no, se usa el camino clasico de `transaccion.lineas` del extractor. Todo lo
        # demas (BORRADOR, idempotencia, guards, Retencion, ImpuestoDocumento, cuadratura) es identico.
        plantilla = self._plantilla_motor_activa(transaccion)
        if plantilla is not None:
            movimientos, debe_total, haber_total = construir_movimientos_desde_plantilla(
                transaccion, plantilla, self.resolver
            )
        else:
            movimientos, debe_total, haber_total = self._movimientos_desde_lineas(transaccion)

        asiento.debe_total = debe_total
        asiento.haber_total = haber_total
        asiento.movimientos_por_guardar = movimientos

        # Build ImpuestoDocumento instances from transaction level taxes
        impuestos_documento = []
        for imp_dto in transaccion.impuestos:
            cuenta_codigo = imp_dto.cuenta_codigo
            if not cuenta_codigo:
                try:
                    cuenta_codigo = self.resolver.resolver_cuenta(
                        imp_dto.tipo_impuesto, transaccion.tipo.value, lado="HABER"
                    )
                except Exception:
                    cuenta_codigo = None

            imp_doc = ImpuestoDocumento(
                tipo=imp_dto.tipo_impuesto,
                base=imp_dto.base_imponible,
                porcentaje=imp_dto.porcentaje,
                valor=imp_dto.valor,
                cuenta_codigo=cuenta_codigo,
                documento_origen_app=transaccion.documento_origen.app_label,
                documento_origen_modelo=transaccion.documento_origen.modelo,
                documento_origen_id=transaccion.documento_origen.id,
            )
            impuestos_documento.append(imp_doc)
        asiento.impuestos_documento_por_guardar = impuestos_documento

        return asiento

    @staticmethod
    def _separar_fondos_entregados(transaccion: TransaccionEconomica) -> TransaccionEconomica:
        """Si el documento se pago (todo o en parte) con fondos entregados a una persona (`PagoConFondos`),
        esa parte de la salida va contra la cuenta de fondos y solo el resto contra bancos."""
        origen = transaccion.documento_origen
        pago = PagoConFondos.objects.filter(
            documento_app=origen.app_label, documento_modelo=origen.modelo, documento_id=origen.id
        ).first()
        if pago is None:
            return transaccion
        salidas = [
            li
            for li in transaccion.lineas
            if li.concepto.startswith("BANCOS_PAGO_") and li.lado == "HABER"
        ]
        if len(salidas) != 1 or pago.monto > salidas[0].monto:
            raise ConfiguracionContableIncompleteError(
                f"{origen.numero}: tiene {pago.monto} registrados como pagados con fondos entregados y el "
                "asiento no tiene una salida de banco que los cubra. Revise ese registro."
            )
        banco = salidas[0]
        fondos = LineaTransaccion(
            concepto="FONDOS_ENTREGADOS",
            monto=pago.monto,
            lado="HABER",
            tercero=TerceroSnapshot(
                tipo=TipoTercero.OTRO,
                id_origen=0,
                nit=pago.tercero_nit,
                razon_social=pago.tercero_razon_social,
            ),
        )
        lineas = []
        for li in transaccion.lineas:
            if li is not banco:
                lineas.append(li)
                continue
            if banco.monto > pago.monto:
                lineas.append(replace(banco, monto=banco.monto - pago.monto))
            lineas.append(fondos)
        return replace(transaccion, lineas=lineas)

    def _plantilla_motor_activa(self, transaccion):
        """PlantillaContable activa para una FACTURA de venta/compra con lineas, o None.

        Fuera de las facturas VENTA/COMPRA (gastos, notas, pagos, cobros, nomina, inventario)
        devuelve None y el asiento se arma por el camino clasico de `transaccion.lineas`.
        """
        motor = plantilla_motor_para_factura(transaccion)
        if not motor:
            return None
        # Import perezoso (evita ciclo integracion -> services): architecture_audit R1 solo
        # lo trata como no-ciclo dentro de un def.
        from apps.contabilidad.services.selectors import PlantillaContableSelector

        plantilla = PlantillaContableSelector.obtener_motor_plantilla(motor)
        if plantilla is None or not list(plantilla.lineas.all()):
            return None
        return plantilla

    def _movimientos_desde_lineas(self, transaccion: TransaccionEconomica):
        """Camino clasico: arma los movimientos desde `transaccion.lineas` (extractor).

        El `asiento` se asigna a cada movimiento mas adelante, en `contabilizar()` (paso 7).
        Returns: (movimientos, debe_total, haber_total).
        """
        movimientos = []
        debe_total = Decimal("0")
        haber_total = Decimal("0")

        for linea in transaccion.lineas:
            # Resolve PUC account
            cuenta_codigo = self.resolver.resolver_cuenta(
                linea.concepto, transaccion.tipo.value, linea.cuenta_hint, lado=linea.lado
            )

            tercero = linea.tercero or transaccion.tercero

            # Build movement for principal line using lado to determine DEBE/HABER
            debe_principal = linea.monto if linea.lado == "DEBE" else Decimal("0")
            haber_principal = linea.monto if linea.lado == "HABER" else Decimal("0")

            movimiento_principal = MovimientoContable(
                cuenta_codigo=cuenta_codigo,
                descripcion=linea.concepto,
                debe=debe_principal,
                haber=haber_principal,
                tercero_nit=tercero.nit if tercero else None,
                tercero_razon_social=tercero.razon_social if tercero else None,
                centro_costo_id=linea.centro_costo_id,
                # La base del IVA viaja en linea.subtotal cuando el extractor la conoce (factura AIU).
                **_campos_estructurados(
                    linea.concepto, linea.monto, getattr(linea, "subtotal", None) or None
                ),
            )
            movimientos.append(movimiento_principal)
            debe_total += movimiento_principal.debe
            haber_total += movimiento_principal.haber

            # Build movements for each tax/deduction line using lado to determine DEBE/HABER
            for impuesto in linea.impuestos:
                cuenta_impuesto = self.resolver.resolver_cuenta(
                    impuesto.tipo, transaccion.tipo.value, lado=impuesto.lado
                )

                debe_impuesto = impuesto.valor if impuesto.lado == "DEBE" else Decimal("0")
                haber_impuesto = impuesto.valor if impuesto.lado == "HABER" else Decimal("0")

                movimiento_impuesto = MovimientoContable(
                    cuenta_codigo=cuenta_impuesto,
                    descripcion=f"{impuesto.tipo} ({impuesto.porcentaje}%)",
                    debe=debe_impuesto,
                    haber=haber_impuesto,
                    tercero_nit=tercero.nit if tercero else None,
                    tercero_razon_social=tercero.razon_social if tercero else None,
                    centro_costo_id=linea.centro_costo_id,
                    **_campos_estructurados(impuesto.tipo, impuesto.valor, impuesto.base),
                )
                movimientos.append(movimiento_impuesto)
                debe_total += movimiento_impuesto.debe
                haber_total += movimiento_impuesto.haber

        return movimientos, debe_total, haber_total
