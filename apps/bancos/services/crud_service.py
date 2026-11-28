import logging
from decimal import Decimal

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.bancos.models import (
    CuentaBancaria,
    ExtractoBancario,
    MovimientoBancarioAplicacion,
    TransaccionBancaria,
)

logger = logging.getLogger(__name__)

TOLERANCIA_APLICACION = Decimal("0.01")


class CuentaBancariaCRUDService:
    """Pure CRUD operations for CuentaBancaria."""

    @staticmethod
    @transaction.atomic
    def crear_cuenta(data: dict) -> CuentaBancaria:
        """Create a new bank account."""
        numero = data.get("numero")
        if CuentaBancaria.objects.filter(numero=numero).exists():
            raise ValidationError(f"Ya existe una cuenta bancaria con el numero {numero}.")
        cuenta = CuentaBancaria(**data)
        cuenta.full_clean()
        cuenta.save()
        logger.info(f"[CuentaBancariaCRUD] Creada cuenta ID={cuenta.id}")
        return cuenta

    @staticmethod
    @transaction.atomic
    def editar_cuenta(cuenta: CuentaBancaria, data: dict) -> CuentaBancaria:
        """Edit an existing bank account."""
        numero = data.get("numero")
        if (
            numero is not None
            and CuentaBancaria.objects.filter(numero=numero).exclude(pk=cuenta.pk).exists()
        ):
            raise ValidationError(f"Ya existe una cuenta bancaria con el numero {numero}.")
        for field, value in data.items():
            setattr(cuenta, field, value)
        cuenta.full_clean()
        cuenta.save()
        logger.info(f"[CuentaBancariaCRUD] Editada cuenta ID={cuenta.id}")
        return cuenta

    @staticmethod
    @transaction.atomic
    def desactivar_cuenta(cuenta: CuentaBancaria) -> CuentaBancaria:
        """B-4: soft delete -- oculta la cuenta sin perder su historial."""
        cuenta.activo = False
        cuenta.save(update_fields=["activo", "updated_at"])
        logger.info(f"[CuentaBancariaCRUD] Desactivada cuenta ID={cuenta.id}")
        return cuenta

    @staticmethod
    @transaction.atomic
    def activar_cuenta(cuenta: CuentaBancaria) -> CuentaBancaria:
        """B-4: reactiva una cuenta previamente desactivada."""
        cuenta.activo = True
        cuenta.save(update_fields=["activo", "updated_at"])
        logger.info(f"[CuentaBancariaCRUD] Reactivada cuenta ID={cuenta.id}")
        return cuenta

    @staticmethod
    @transaction.atomic
    def eliminar_cuenta(cuenta: CuentaBancaria) -> None:
        """Delete a bank account if no statements are linked.

        B-4: mismo estandar que Proveedor/Cliente (bloqueo si activa, fisico
        si inactiva) -- eliminar_cuenta() ya no es el unico camino para
        ocultar una cuenta, ver desactivar_cuenta().
        """
        if cuenta.activo:
            raise ValidationError(
                "No se puede eliminar una cuenta bancaria activa. Desactivela primero."
            )
        if cuenta.extractos.exists():
            raise ValidationError(
                "No se puede eliminar la cuenta bancaria porque tiene extractos asociados."
            )
        cuenta_id = cuenta.id
        cuenta.delete()
        logger.info(f"[CuentaBancariaCRUD] Eliminada cuenta ID={cuenta_id}")


class ExtractoBancarioCRUDService:
    """Pure CRUD operations for ExtractoBancario."""

    @staticmethod
    @transaction.atomic
    def crear_extracto(data: dict) -> ExtractoBancario:
        """Create a bank statement record."""
        cuenta = data.get("cuenta")
        mes = data.get("mes")
        anio = data.get("anio")

        if cuenta is not None and not cuenta.activo:
            raise ValidationError("No se puede cargar un extracto en una cuenta bancaria inactiva.")
        if ExtractoBancario.objects.filter(cuenta=cuenta, mes=mes, anio=anio).exists():
            raise ValidationError(
                f"Ya existe un extracto registrado para el periodo {anio}/{mes:02d} en esta cuenta."
            )

        archivo = data.get("archivo_s3")
        if archivo and cuenta is not None:
            # El archivo manda: si dice de si mismo que es de otra cuenta o de otro mes, no se carga.
            from apps.bancos.services.analisis_extracto import discrepancias

            problemas = discrepancias(archivo, getattr(archivo, "name", ""), cuenta, mes, anio)
            if problemas:
                raise ValidationError(" ".join(problemas))

        extracto = ExtractoBancario(**data)
        extracto.full_clean()
        extracto.save()
        logger.info(f"[ExtractoBancarioCRUD] Creado extracto ID={extracto.id}")
        return extracto

    @staticmethod
    @transaction.atomic
    def editar_extracto(extracto: ExtractoBancario, data: dict) -> ExtractoBancario:
        """Edit a bank statement record."""
        for field, value in data.items():
            setattr(extracto, field, value)
        extracto.full_clean()
        extracto.save()
        logger.info(f"[ExtractoBancarioCRUD] Editado extracto ID={extracto.id}")
        return extracto

    @staticmethod
    def resumen_dependencias(extracto: ExtractoBancario) -> dict:
        """Lo que cuelga de los movimientos del extracto: lo que se deshace al eliminarlo y los asientos
        contables que quedarian sin su movimiento."""
        from apps.bancos.models import CorrelacionPropuesta, SoportePagoCorreo

        txs = extracto.transacciones.all()
        aplicaciones = MovimientoBancarioAplicacion.objects.filter(transaccion__extracto=extracto)
        return {
            "movimientos": txs.count(),
            "conciliados": txs.filter(conciliado=True).count(),
            "aplicaciones": aplicaciones.count(),
            "monto_aplicado": sum((a.monto_aplicado for a in aplicaciones), Decimal("0.00")),
            "soportes_vinculados": SoportePagoCorreo.objects.filter(
                transaccion__extracto=extracto
            ).count(),
            "propuestas": CorrelacionPropuesta.objects.filter(
                transaccion__extracto=extracto
            ).count(),
            "asientos": ExtractoBancarioCRUDService.asientos_enlazados(extracto),
        }

    @staticmethod
    def asientos_enlazados(extracto: ExtractoBancario) -> int:
        """Asientos contables cuyo origen es un movimiento de este extracto: no se borran con el."""
        from apps.contabilidad.services.periodo_service import contar_asientos_de_movimientos

        return contar_asientos_de_movimientos(extracto.transacciones.values("pk"))

    @staticmethod
    @transaction.atomic
    def eliminar_extracto(extracto: ExtractoBancario, forzar: bool = False) -> dict:
        """Elimina un extracto y sus movimientos, deshaciendo lo que dependia de ellos.

        Sin conciliaciones, aplicaciones, soportes vinculados ni propuestas se borra directo. Si
        las tiene exige `forzar=true` (el mensaje dice que se deshace) y, al forzar, todo en una
        transaccion:
        - cada aplicacion se elimina por `eliminar_aplicacion` (reversa su abono en Cartera/CxP);
        - un movimiento conciliado por el vinculo antiguo (factura en la transaccion) se
          des-concilia por `conciliar_transaccion` (reversa su abono);
        - los soportes del correo vinculados vuelven a PENDIENTE (sin movimiento);
        - las propuestas de correlacion de esos movimientos (y su historial) se eliminan: el
          movimiento que explicaban deja de existir.
        """
        from apps.bancos.models import (
            CorrelacionEvento,
            CorrelacionPropuesta,
            SoportePagoCorreo,
        )

        extracto = ExtractoBancario.objects.select_for_update().get(pk=extracto.pk)
        dep = ExtractoBancarioCRUDService.resumen_dependencias(extracto)
        hay_dependencias = (
            dep["conciliados"]
            or dep["aplicaciones"]
            or dep["propuestas"]
            or dep["soportes_vinculados"]
        )
        if hay_dependencias and not forzar:
            partes = []
            if dep["aplicaciones"]:
                monto = f"{round(dep['monto_aplicado']):,}".replace(",", ".")
                partes.append(
                    f"{dep['aplicaciones']} aplicación(es) a facturas por ${monto} "
                    "(se reversan sus abonos en Cartera y Cuentas por pagar)"
                )
            if dep["conciliados"]:
                partes.append(f"{dep['conciliados']} movimiento(s) conciliado(s)")
            if dep["soportes_vinculados"]:
                partes.append(
                    f"{dep['soportes_vinculados']} soporte(s) del correo vinculado(s) "
                    "(vuelven a pendientes)"
                )
            if dep["propuestas"]:
                partes.append(f"{dep['propuestas']} propuesta(s) de correlación (se eliminan)")
            aviso = ""
            if dep["asientos"]:
                aviso = (
                    f"Además, {dep['asientos']} asiento(s) contable(s) quedarán sin su movimiento "
                    "bancario (no se borran). "
                )
            raise ValidationError(
                {
                    "detail": (
                        "Este extracto ya se trabajó: " + "; ".join(partes) + ". Eliminarlo "
                        f"deshace todo eso. {aviso}Si está seguro, repita con forzar=true."
                    ),
                    "code": "extracto_con_dependencias",
                }
            )

        for aplicacion in list(
            MovimientoBancarioAplicacion.objects.filter(transaccion__extracto=extracto)
        ):
            MovimientoBancarioAplicacionCRUDService.eliminar_aplicacion(aplicacion)
        for tx in extracto.transacciones.filter(conciliado=True, factura_uuid__isnull=False):
            TransaccionBancariaCRUDService.conciliar_transaccion(tx, {"conciliado": False})
        SoportePagoCorreo.objects.filter(transaccion__extracto=extracto).update(
            transaccion=None, estado=SoportePagoCorreo.Estado.PENDIENTE
        )
        propuestas = CorrelacionPropuesta.objects.filter(transaccion__extracto=extracto)
        CorrelacionEvento.objects.filter(propuesta__in=propuestas).delete()
        propuestas.delete()

        extracto_id = extracto.id
        extracto.delete()  # CASCADE: sus TransaccionBancaria
        logger.info(
            "[ExtractoBancarioCRUD] Eliminado extracto ID=%s (forzar=%s) dependencias=%s",
            extracto_id,
            forzar,
            dep,
        )
        return dep


class TransaccionBancariaCRUDService:
    """Pure CRUD operations for TransaccionBancaria."""

    @staticmethod
    @transaction.atomic
    def crear_transaccion(data: dict) -> TransaccionBancaria:
        """Create a single bank transaction."""
        transaccion = TransaccionBancaria(**data)
        transaccion.full_clean()
        transaccion.save()
        return transaccion

    @staticmethod
    @transaction.atomic
    def crear_transacciones_bulk(transacciones_list: list, extracto: ExtractoBancario) -> list:
        """Bulk create transactions for a specific statement."""
        to_create = []
        for tx_data in transacciones_list:
            tx = TransaccionBancaria(extracto=extracto, **tx_data)
            to_create.append(tx)

        created = TransaccionBancaria.objects.bulk_create(to_create)
        logger.info(
            f"[TransaccionBancariaCRUD] Creadas {len(created)} transacciones bulk para extracto ID={extracto.id}"
        )
        return created

    @staticmethod
    @transaction.atomic
    def conciliar_transaccion(transaccion: TransaccionBancaria, data: dict) -> TransaccionBancaria:
        """Vincula una transaccion con factura_uuid, proveedor_uuid y/o cliente_uuid."""
        CAMPOS_CONCILIACION = (
            "factura_uuid",
            "proveedor_uuid",
            "cliente_uuid",
            "conciliado",
            "notas_conciliacion",
        )

        # REM P1-04 (docs/remediation/REM-P1-04.md): sin validacion previa,
        # se podia vincular una transaccion bancaria (pago) con una factura
        # emitida DESPUES de la fecha del pago -- un pago no puede ocurrir
        # antes de que exista el documento que paga. Solo se valida cuando
        # se esta vinculando/cambiando factura_uuid (no proveedor_uuid/
        # cliente_uuid, que enlazan a un tercero completo, no a un documento
        # con fecha propia). Si la factura no resuelve (soft-reference sin
        # match), no se bloquea -- mismo criterio ya usado en todo el
        # proyecto para soft-references (Kardex, Retenciones): un dato
        # incompleto no bloquea la operacion, solo un dato claramente
        # inconsistente lo hace.
        nueva_factura_uuid = data.get("factura_uuid")
        if nueva_factura_uuid and nueva_factura_uuid != transaccion.factura_uuid:
            from apps.facturas.services.business_service import FacturaInterAppAPI

            factura = FacturaInterAppAPI.get_by_id(factura_uuid=nueva_factura_uuid)
            if factura is not None and factura.fecha_emision is not None:
                fecha_pago = data.get("fecha", transaccion.fecha)
                fecha_doc = factura.fecha_emision
                if hasattr(fecha_doc, "date"):
                    fecha_doc = fecha_doc.date()
                if fecha_pago < fecha_doc:
                    raise ValidationError(
                        {
                            "factura_uuid": (
                                f"La fecha de la transaccion ({fecha_pago}) es anterior a la "
                                f"fecha de emision de la factura ({fecha_doc}). Un pago no "
                                f"puede ocurrir antes del documento que paga."
                            )
                        }
                    )

        # DEUDA-C03 "Clientes + Cartera" (decision del usuario, 2026-09-11):
        # capturado ANTES de aplicar los cambios, para saber si `conciliado`
        # esta transicionando False/None -> True AHORA (evita disparar un
        # segundo abono en Cartera si se re-guarda una conciliacion ya
        # existente sin cambiar el flag, ej. solo se edita notas_conciliacion).
        conciliado_previo = transaccion.conciliado
        factura_uuid_previa = transaccion.factura_uuid

        campos_a_guardar = []
        for field in CAMPOS_CONCILIACION:
            if field in data:
                setattr(transaccion, field, data[field])
                campos_a_guardar.append(field)

        if not campos_a_guardar:
            return transaccion

        transaccion.save(update_fields=campos_a_guardar)
        logger.info(
            "[TransaccionBancariaCRUD] Conciliada uuid=%s | factura=%s | proveedor=%s | cliente=%s | conciliado=%s",
            transaccion.uuid,
            transaccion.factura_uuid,
            transaccion.proveedor_uuid,
            transaccion.cliente_uuid,
            transaccion.conciliado,
        )

        # Reestructuracion arquitectonica v4.0.0 F2 (Facturas = document
        # store): se removio el disparo cross-app hacia
        # FacturaInterAppAPI.recalcular_estado_pago_automatico() -- ese
        # metodo (y las properties total_pagado_bancos/saldo_pendiente de
        # las que dependia) se eliminaron de Facturas en la misma pasada.
        # Bancos ya no escribe estado_pago en Factura; la conciliacion
        # vive enteramente en Bancos (campo `conciliado` + aplicaciones,
        # ver MovimientoBancarioAplicacion). El unico efecto lateral que
        # sigue vivo es el abono en Cartera (abajo), que es una
        # integracion Bancos->Clientes independiente, no Bancos->Facturas.
        # DEUDA-C03 "Clientes + Cartera" (decision del usuario,
        # 2026-09-11): Cartera es la UNICA SSoT real de pagos -- al
        # conciliar una transaccion contra una Factura de VENTA, Bancos
        # dispara automaticamente un abono en la Cartera asociada (la
        # crea si no existia todavia, mismo patron get_or_create que ya
        # usa CarteraViewSet.render_offcanvas_abono_factura()). Solo se
        # dispara en la transicion real no-conciliada -> conciliada
        # (evita doble abono si se re-guarda sin cambiar el flag).
        # LIMITACION CONOCIDA, documentada, no resuelta aqui:
        # des-conciliar una transaccion (True -> False) NO revierte el
        # abono ya aplicado -- Cartera no tiene hoy un mecanismo de
        # reverso de abonos (ver mision seccion 74, "no improvisar un
        # DELETE"); si esto se necesita, es una mision aparte.
        # PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        # (LOOP 2, BAN-P0-01, 2026-10-07): un solo punto de entrada
        # (PaymentApplicationService.sincronizar_documento()) para "aplicar
        # dinero real a una factura" -- resuelve naturaleza (VENTA->Cartera,
        # COMPRA->CxP) el mismo, nunca bloquea la conciliacion bancaria. Antes
        # este metodo repetia, con dos bloques try/except casi identicos, la
        # misma logica que ya vive (y esta probada) en ese servicio.
        if conciliado_previo and not transaccion.conciliado and factura_uuid_previa:
            from apps.bancos.services.payment_application_service import (
                PaymentApplicationService,
            )

            PaymentApplicationService.revertir_documento(
                factura_uuid_previa,
                abs(transaccion.valor),
                motivo="Movimiento des-conciliado.",
            )

        if transaccion.factura_uuid and transaccion.conciliado and not conciliado_previo:
            from apps.bancos.services.payment_application_service import (
                PaymentApplicationService,
            )

            PaymentApplicationService.sincronizar_documento(
                factura_uuid=transaccion.factura_uuid,
                monto=abs(transaccion.valor),
                fecha=transaccion.fecha,
            )

        return transaccion


class MovimientoBancarioAplicacionCRUDService:
    """Fase 5-7 (mision Bancos v3.0) + BANCOS_PDF_APLICACIONES_01 Fase 07/12:
    CRUD de aplicaciones multiples por movimiento.

    Cuando tipo_referencia=FACTURA_VENTA con referencia_uuid resuelto, SI
    sincroniza un abono en Cartera (unica SSoT real de pagos de cliente) via
    CarteraBusinessService.registrar_abono()/registrar_abono_desde_conciliacion_bancaria()
    (ver _sincronizar_cartera(), best-effort, nunca bloquea la aplicacion
    bancaria si Cartera falla).
    Antes de aplicar, valida `monto_aplicado <= saldo_disponible_factura`
    leyendo el saldo real de Cartera -- Bancos NO reimplementa esa formula
    (Cartera.saldo ya la calcula). Si no existe una Cartera para esa
    factura (soft-reference sin resolver, ej. nunca sincronizada), no se
    bloquea -- mismo criterio de soft-references ya usado en todo el
    proyecto (Kardex, Retenciones, conciliar_transaccion).

    Igual que el vinculo legado: editar/eliminar una aplicacion NO revierte
    un abono ya sincronizado (Cartera no tiene hoy un mecanismo de reverso,
    limitacion conocida y documentada, no resuelta aqui). Editar SI
    sincroniza el incremento cuando el monto_aplicado sube para la MISMA
    factura (nunca decrementos, nunca al cambiar de referencia)."""

    @staticmethod
    def _validar_naturaleza_movimiento(transaccion: TransaccionBancaria, tipo_referencia: str):
        """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (BAN-P0-03/LOOP 5, 2026-10-07): una ENTRADA (valor >= 0, dinero que
        recibimos) solo puede aplicarse a FACTURA_VENTA/CARTERA; una SALIDA
        (valor < 0, dinero que pagamos) solo a FACTURA_COMPRA/CUENTA_POR_PAGAR.
        Gap real cerrado: nada impedia antes aplicar un ingreso contra una
        factura de compra (o viceversa) -- la UI ya lo evita por convencion
        (filtra el autocomplete por naturaleza), pero el backend no lo exigia,
        asi que un llamado directo a la API podia mezclarlos sin error."""
        es_entrada = transaccion.valor >= 0
        if tipo_referencia == "FACTURA_COMPRA" and es_entrada:
            raise ValidationError(
                {
                    "tipo_referencia": (
                        "Este movimiento es una ENTRADA de dinero -- no puede aplicarse "
                        "a una factura de compra."
                    )
                }
            )
        if tipo_referencia == "FACTURA_VENTA" and not es_entrada:
            raise ValidationError(
                {
                    "tipo_referencia": (
                        "Este movimiento es una SALIDA de dinero -- no puede aplicarse "
                        "a una factura de venta."
                    )
                }
            )

    @staticmethod
    def _validar_no_sobreaplicar(
        transaccion: TransaccionBancaria, monto_nuevo: Decimal, excluir_uuid=None
    ):
        monto_movimiento = abs(transaccion.valor)
        qs = MovimientoBancarioAplicacion.objects.filter(transaccion=transaccion)
        if excluir_uuid:
            qs = qs.exclude(uuid=excluir_uuid)
        monto_existente = sum((a.monto_aplicado for a in qs), Decimal("0.00"))
        total = monto_existente + monto_nuevo
        if total - monto_movimiento > TOLERANCIA_APLICACION:
            raise ValidationError(
                {
                    "monto_aplicado": (
                        f"El monto aplicado total ({total}) excederia el valor del movimiento "
                        f"({monto_movimiento}). Ya hay {monto_existente} aplicado; el maximo "
                        f"disponible para esta aplicacion es {monto_movimiento - monto_existente}."
                    )
                }
            )
        return monto_existente

    @staticmethod
    def _validar_saldo_factura(tipo_referencia: str, referencia_uuid, monto: Decimal):
        """BANCOS_PDF_APLICACIONES_01 Fase 12 + PLAN_REESTRUCTURACION_CAUSACIONES_
        BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md (BAN-P0-08/LOOP 4, 2026-10-07):
        monto_aplicado <= saldo real (Cartera para VENTA, CuentasPagar para
        COMPRA). Gap real cerrado: antes solo se validaba FACTURA_VENTA --
        una aplicacion FACTURA_COMPRA podia sobreaplicar sin ningun error
        visible (el sobrepago solo se detectaba despues, en _sincronizar_cxp,
        atrapado en un try/except best-effort que nunca llega al usuario).

        Lee el saldo real desde el SSoT de cada dominio ya existente -- no
        reimplementa la formula. Si no existe Cartera/CuentasPagar para esa
        factura todavia, no bloquea (soft-reference sin resolver, mismo
        criterio del resto del proyecto)."""
        if tipo_referencia not in ("FACTURA_VENTA", "FACTURA_COMPRA") or not referencia_uuid:
            return

        if tipo_referencia == "FACTURA_VENTA":
            from apps.clientes.models import Cartera

            obligacion = (
                Cartera.objects.filter(factura_uuid=referencia_uuid)
                .only("saldo", "numero_factura")
                .first()
            )
        else:
            from apps.proveedores.models import CuentasPagar

            obligacion = (
                CuentasPagar.objects.filter(factura_uuid=referencia_uuid)
                .only("saldo", "numero_factura")
                .first()
            )
        cartera = obligacion
        if cartera is None:
            # ERP SINTEL (paso 9): sin Cartera/CxP todavia, el saldo real de la
            # factura es su total (aun sin abonos). Antes no se bloqueaba y el
            # exceso quedaba como sobreaplicacion silenciosa (el abono se acota
            # despues sin avisar al usuario).
            from apps.facturas.models import Factura

            factura = Factura.objects.filter(uuid=referencia_uuid).only("total", "numero").first()
            if factura is not None and monto - factura.total > TOLERANCIA_APLICACION:
                raise ValidationError(
                    {
                        "monto_aplicado": (
                            f"El monto aplicado ({monto}) excede el saldo pendiente de la "
                            f"factura {factura.numero} ({factura.total})."
                        )
                    }
                )
            return
        if monto - cartera.saldo > TOLERANCIA_APLICACION:
            raise ValidationError(
                {
                    "monto_aplicado": (
                        f"El monto aplicado ({monto}) excede el saldo pendiente de la "
                        f"factura {cartera.numero_factura} en Cartera ({cartera.saldo})."
                    )
                }
            )

    @staticmethod
    def _validar_naturaleza_documento(tipo_referencia: str, referencia_uuid):
        """ERP SINTEL (paso 9): FACTURA_VENTA solo puede apuntar a una Factura
        VENTA y FACTURA_COMPRA a una COMPRA. Gap real: asignar-pago deriva el
        tipo del signo del movimiento, y sincronizar_documento() abona segun la
        naturaleza REAL de la factura -- una entrada asignada a una factura de
        compra terminaba abonando CxP (dinero recibido reduciendo lo que se
        debe al proveedor)."""
        esperado = {"FACTURA_VENTA": "VENTA", "FACTURA_COMPRA": "COMPRA"}.get(tipo_referencia)
        if not esperado or not referencia_uuid:
            return
        from apps.facturas.models import Factura

        naturaleza = (
            Factura.objects.filter(uuid=referencia_uuid)
            .values_list("naturaleza", flat=True)
            .first()
        )
        if naturaleza is not None and naturaleza != esperado:
            raise ValidationError(
                {
                    "referencia_uuid": (
                        f"La factura referenciada es de naturaleza {naturaleza} y no "
                        f"corresponde a una aplicacion {tipo_referencia}."
                    )
                }
            )

    @staticmethod
    def _sincronizar_cartera(tipo_referencia: str, referencia_uuid, monto: Decimal, fecha):
        """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (LOOP 2, BAN-P0-01, 2026-10-07): delega en PaymentApplicationService
        (SSoT unico) en vez de reimplementar a mano la decision "¿ya existe
        Cartera o hay que crearla?" -- esa decision ya vive, correcta y
        probada, dentro de registrar_abono_desde_conciliacion_bancaria()."""
        if tipo_referencia != "FACTURA_VENTA" or not referencia_uuid:
            return
        from apps.bancos.services.payment_application_service import (
            PaymentApplicationService,
        )

        PaymentApplicationService.sincronizar_documento(referencia_uuid, monto, fecha)

    @staticmethod
    def _sincronizar_cxp(tipo_referencia: str, referencia_uuid, monto: Decimal, fecha):
        """Equivalente de _sincronizar_cartera() para FACTURA_COMPRA -- ver
        docstring de clase y de PaymentApplicationService."""
        if tipo_referencia != "FACTURA_COMPRA" or not referencia_uuid:
            return
        from apps.bancos.services.payment_application_service import (
            PaymentApplicationService,
        )

        PaymentApplicationService.sincronizar_documento(referencia_uuid, monto, fecha)

    @staticmethod
    def _sincronizar_conciliado(transaccion: TransaccionBancaria):
        """`conciliado` sube a True cuando el 100% del movimiento esta aplicado y, desde el
        reverso de abonos (B-07), vuelve a False si una aplicacion se borra o se reduce y ya no
        queda completo. Un movimiento vinculado por el camino legado (factura/proveedor/cliente
        en la propia transaccion) no se baja: ese vinculo se quita con `conciliar`."""
        monto_movimiento = abs(transaccion.valor)
        total_aplicado = sum(
            (
                a.monto_aplicado
                for a in MovimientoBancarioAplicacion.objects.filter(transaccion=transaccion)
            ),
            Decimal("0.00"),
        )
        completo = monto_movimiento - total_aplicado <= TOLERANCIA_APLICACION
        if not transaccion.conciliado and completo:
            transaccion.conciliado = True
            transaccion.save(update_fields=["conciliado"])
        elif transaccion.conciliado and not completo:
            vinculo_legado = (
                transaccion.factura_uuid or transaccion.proveedor_uuid or transaccion.cliente_uuid
            )
            if not vinculo_legado:
                transaccion.conciliado = False
                transaccion.save(update_fields=["conciliado"])

    @staticmethod
    @transaction.atomic
    def crear_aplicacion(
        transaccion: TransaccionBancaria, data: dict
    ) -> MovimientoBancarioAplicacion:
        # select_for_update: serializa aplicaciones concurrentes sobre el
        # mismo movimiento para que el guard de sobreaplicacion sea real
        # (Fase 6).
        transaccion = TransaccionBancaria.objects.select_for_update().get(pk=transaccion.pk)

        monto_aplicado = data["monto_aplicado"]
        tipo_referencia = data["tipo_referencia"]
        referencia_uuid = data.get("referencia_uuid")
        # La fecha efectiva del pago la fija el extracto (decision del usuario 2026-11-12: Bancos es
        # el unico dueno de las fechas de pago): por defecto la del movimiento, y el abono en
        # Cartera/CxP siempre lleva la fecha del movimiento, no la del dia en que se aplica.
        fecha_aplicacion = data.get("fecha_aplicacion") or transaccion.fecha

        MovimientoBancarioAplicacionCRUDService._validar_naturaleza_movimiento(
            transaccion, tipo_referencia
        )
        if tipo_referencia == "PRESTAMO_RECIBIDO":
            from apps.bancos.services.prestamo_recibido_service import PrestamoRecibidoService

            PrestamoRecibidoService.validar_aplicacion(transaccion, referencia_uuid, monto_aplicado)
        # Bancos es la autoridad: no aplicar un cobro que ya entro a Cartera por su comprobante.
        from apps.bancos.services.guard_doble_pago import validar_aplicacion_bancaria

        validar_aplicacion_bancaria(transaccion, tipo_referencia)
        from apps.bancos.services.guard_doble_pago import validar_aplicacion_bancaria_egreso

        validar_aplicacion_bancaria_egreso(
            transaccion, tipo_referencia, referencia_uuid, monto_aplicado
        )
        MovimientoBancarioAplicacionCRUDService._validar_naturaleza_documento(
            tipo_referencia, referencia_uuid
        )
        MovimientoBancarioAplicacionCRUDService._validar_no_sobreaplicar(
            transaccion, monto_aplicado
        )
        MovimientoBancarioAplicacionCRUDService._validar_saldo_factura(
            tipo_referencia, referencia_uuid, monto_aplicado
        )

        aplicacion = MovimientoBancarioAplicacion(
            transaccion=transaccion,
            tipo_referencia=tipo_referencia,
            referencia_uuid=referencia_uuid,
            tercero_tipo=data.get("tercero_tipo"),
            tercero_uuid=data.get("tercero_uuid"),
            monto_aplicado=monto_aplicado,
            fecha_aplicacion=fecha_aplicacion,
            notas=data.get("notas"),
            origen_matching=data.get("origen_matching", "MANUAL"),
            confianza=data.get("confianza"),
            propuesta_correlacion=data.get("propuesta_correlacion"),
            propuesta_pago=data.get("propuesta_pago"),
        )
        aplicacion.full_clean()
        aplicacion.save()

        MovimientoBancarioAplicacionCRUDService._sincronizar_conciliado(transaccion)
        MovimientoBancarioAplicacionCRUDService._sincronizar_cartera(
            tipo_referencia, referencia_uuid, monto_aplicado, transaccion.fecha
        )
        MovimientoBancarioAplicacionCRUDService._sincronizar_cxp(
            tipo_referencia, referencia_uuid, monto_aplicado, transaccion.fecha
        )

        logger.info(
            "[MovimientoBancarioAplicacionCRUD] Creada aplicacion uuid=%s tipo=%s monto=%s tx=%s",
            aplicacion.uuid,
            aplicacion.tipo_referencia,
            aplicacion.monto_aplicado,
            transaccion.uuid,
        )
        return aplicacion

    @staticmethod
    @transaction.atomic
    def asignar_pago_multiple(
        transaccion: TransaccionBancaria, asignaciones: list, tercero: dict | None
    ) -> list:
        """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (LOOP 5, BAN-P0-07, 2026-10-07): un pago que cubre varias facturas se
        confirma UNA sola vez (§40 "POST /asignar-pago/"), no fila por fila --
        o se aplican TODAS las asignaciones, o ninguna (si cualquiera falla
        su propia validacion, select_for_update() + @transaction.atomic
        revierte el lote completo, nunca deja aplicaciones parciales).

        Reutiliza crear_aplicacion() para cada asignacion individual -- NO
        reimplementa la validacion de saldo/naturaleza/sobreaplicacion, que
        ya vive ahi (§45, "no crear un segundo motor"). El unico chequeo
        nuevo es que la SUMA de las asignaciones no exceda el valor del
        movimiento (mensaje claro de una sola vez, en vez de que la fila N
        falle con un error generico de sobreaplicacion)."""
        transaccion = TransaccionBancaria.objects.select_for_update().get(pk=transaccion.pk)

        if not asignaciones:
            raise ValidationError({"asignaciones": "Debe incluir al menos una asignacion."})

        monto_movimiento = abs(transaccion.valor)
        suma_solicitada = sum((Decimal(str(a["monto"])) for a in asignaciones), Decimal("0.00"))
        if suma_solicitada - monto_movimiento > TOLERANCIA_APLICACION:
            raise ValidationError(
                {
                    "asignaciones": (
                        f"La suma de las asignaciones ({suma_solicitada}) excede el valor "
                        f"del movimiento ({monto_movimiento})."
                    )
                }
            )

        tipo_referencia = "FACTURA_VENTA" if transaccion.valor >= 0 else "FACTURA_COMPRA"
        tercero_tipo = (tercero or {}).get("tipo")
        tercero_uuid = (tercero or {}).get("uuid")

        creadas = []
        for asignacion in asignaciones:
            aplicacion = MovimientoBancarioAplicacionCRUDService.crear_aplicacion(
                transaccion,
                {
                    "tipo_referencia": tipo_referencia,
                    "referencia_uuid": asignacion["factura_uuid"],
                    "monto_aplicado": Decimal(str(asignacion["monto"])),
                    "tercero_tipo": tercero_tipo,
                    "tercero_uuid": tercero_uuid,
                    "origen_matching": asignacion.get("origen_matching", "MANUAL"),
                },
            )
            creadas.append(aplicacion)

        logger.info(
            "[MovimientoBancarioAplicacionCRUD] Asignacion multiple: %s aplicaciones creadas "
            "para tx=%s (suma=%s)",
            len(creadas),
            transaccion.uuid,
            suma_solicitada,
        )
        return creadas

    @staticmethod
    @transaction.atomic
    def editar_aplicacion(
        aplicacion: MovimientoBancarioAplicacion, data: dict
    ) -> MovimientoBancarioAplicacion:
        transaccion = TransaccionBancaria.objects.select_for_update().get(
            pk=aplicacion.transaccion_id
        )

        tipo_referencia_previo = aplicacion.tipo_referencia
        referencia_uuid_previa = aplicacion.referencia_uuid
        monto_previo = aplicacion.monto_aplicado
        if "PRESTAMO_RECIBIDO" in (tipo_referencia_previo, data.get("tipo_referencia")):
            raise ValidationError(
                {
                    "tipo_referencia": (
                        "Un prestamo recibido no se edita: quite la aplicacion y registrelo de nuevo."
                    )
                }
            )

        monto_nuevo = data.get("monto_aplicado", monto_previo)
        if "monto_aplicado" in data:
            MovimientoBancarioAplicacionCRUDService._validar_no_sobreaplicar(
                transaccion, monto_nuevo, excluir_uuid=aplicacion.uuid
            )
        tipo_referencia_final = data.get("tipo_referencia", tipo_referencia_previo)
        referencia_uuid_final = data.get("referencia_uuid", referencia_uuid_previa)
        if "tipo_referencia" in data:
            MovimientoBancarioAplicacionCRUDService._validar_naturaleza_movimiento(
                transaccion, tipo_referencia_final
            )
        if "tipo_referencia" in data or "referencia_uuid" in data:
            MovimientoBancarioAplicacionCRUDService._validar_naturaleza_documento(
                tipo_referencia_final, referencia_uuid_final
            )
        # El saldo de Cartera/CuentasPagar YA descuenta el monto previamente
        # aplicado por esta misma aplicacion -- solo el INCREMENTO (delta)
        # compite por el saldo restante, nunca el monto_nuevo completo.
        if (
            tipo_referencia_final in ("FACTURA_VENTA", "FACTURA_COMPRA")
            and referencia_uuid_final == referencia_uuid_previa
            and monto_nuevo > monto_previo
        ):
            MovimientoBancarioAplicacionCRUDService._validar_saldo_factura(
                tipo_referencia_final,
                referencia_uuid_final,
                monto_nuevo - monto_previo,
            )

        es_factura_previa = (
            tipo_referencia_previo in ("FACTURA_VENTA", "FACTURA_COMPRA") and referencia_uuid_previa
        )
        cambia_referencia = (
            tipo_referencia_previo != tipo_referencia_final
            or referencia_uuid_previa != referencia_uuid_final
        )
        # Reasignada a otra factura: la nueva compite por su saldo con el monto completo.
        if cambia_referencia:
            MovimientoBancarioAplicacionCRUDService._validar_saldo_factura(
                tipo_referencia_final, referencia_uuid_final, monto_nuevo
            )

        for field in (
            "tipo_referencia",
            "referencia_uuid",
            "tercero_tipo",
            "tercero_uuid",
            "monto_aplicado",
            "fecha_aplicacion",
            "notas",
        ):
            if field in data:
                setattr(aplicacion, field, data[field])
        aplicacion.full_clean()
        aplicacion.save()

        # B-07: lo que la aplicacion ya abono se revierte si se reasigna a otra factura o si el
        # monto baja (antes Cartera/CxP quedaban con el abono sin que nada lo respaldara).
        if es_factura_previa:
            from apps.bancos.services.payment_application_service import (
                PaymentApplicationService,
            )

            if cambia_referencia:
                PaymentApplicationService.revertir_documento(
                    referencia_uuid_previa,
                    monto_previo,
                    motivo="Aplicacion bancaria reasignada a otra factura.",
                )
                PaymentApplicationService.sincronizar_documento(
                    referencia_uuid_final, monto_nuevo, transaccion.fecha
                )
            elif monto_nuevo < monto_previo:
                PaymentApplicationService.revertir_documento(
                    referencia_uuid_previa,
                    monto_previo - monto_nuevo,
                    motivo="Aplicacion bancaria reducida.",
                )

        MovimientoBancarioAplicacionCRUDService._sincronizar_conciliado(transaccion)

        # Solo sincroniza el INCREMENTO cuando la aplicacion sigue apuntando
        # a la misma factura (nunca decrementos, nunca al reasignar la
        # referencia -- ver docstring de clase, Cartera/CuentasPagar no
        # revierten abonos).
        if (
            tipo_referencia_previo == tipo_referencia_final
            and tipo_referencia_final in ("FACTURA_VENTA", "FACTURA_COMPRA")
            and referencia_uuid_final == referencia_uuid_previa
            and monto_nuevo > monto_previo
        ):
            MovimientoBancarioAplicacionCRUDService._sincronizar_cartera(
                tipo_referencia_final,
                referencia_uuid_final,
                monto_nuevo - monto_previo,
                transaccion.fecha,
            )
            MovimientoBancarioAplicacionCRUDService._sincronizar_cxp(
                tipo_referencia_final,
                referencia_uuid_final,
                monto_nuevo - monto_previo,
                transaccion.fecha,
            )
        return aplicacion

    @staticmethod
    @transaction.atomic
    def eliminar_aplicacion(aplicacion: MovimientoBancarioAplicacion) -> None:
        aplicacion_uuid = aplicacion.uuid
        transaccion_id = aplicacion.transaccion_id
        tipo_previo = aplicacion.tipo_referencia
        referencia_previa = aplicacion.referencia_uuid
        monto_previo = aplicacion.monto_aplicado
        if tipo_previo == "PRESTAMO_RECIBIDO":
            from apps.bancos.services.prestamo_recibido_service import PrestamoRecibidoService

            PrestamoRecibidoService.antes_de_quitar(aplicacion)
        aplicacion.delete()
        if tipo_previo == "PRESTAMO_RECIBIDO":
            PrestamoRecibidoService.despues_de_quitar(referencia_previa)

        # B-07: borrar la aplicacion revierte el abono que hizo en Cartera/CxP y, si el movimiento
        # ya no queda aplicado al 100%, vuelve a pendiente.
        if tipo_previo in ("FACTURA_VENTA", "FACTURA_COMPRA") and referencia_previa:
            from apps.bancos.services.payment_application_service import (
                PaymentApplicationService,
            )

            PaymentApplicationService.revertir_documento(
                referencia_previa, monto_previo, motivo="Aplicacion bancaria eliminada."
            )
        transaccion = TransaccionBancaria.objects.select_for_update().get(pk=transaccion_id)
        MovimientoBancarioAplicacionCRUDService._sincronizar_conciliado(transaccion)
        logger.info(
            "[MovimientoBancarioAplicacionCRUD] Eliminada aplicacion uuid=%s tx_id=%s",
            aplicacion_uuid,
            transaccion_id,
        )
        # Eliminar SI puede bajar el total aplicado por debajo del 100%, pero
        # nunca revertimos `conciliado` automaticamente (ver docstring de
        # clase) -- el usuario decide si quitar el vinculo legado tambien.
