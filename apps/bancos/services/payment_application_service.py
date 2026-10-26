"""
PaymentApplicationService -- PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_
CXC_CXP_UI_LOOP.md (LOOP 2, BAN-P0-01, 2026-10-07).

SSoT unico para la pregunta "¿que le pasa a Cartera/CxP cuando se aplica dinero real
de un movimiento bancario a esta factura?". Antes esta logica estaba DUPLICADA entre
dos caminos con comportamiento sutilmente distinto:

    CAMINO LEGADO (conciliar_transaccion, TransaccionBancariaCRUDService):
        llamaba CarteraBusinessService/CuentasPagarBusinessService directo,
        cada uno con su propio bloque try/except repetido.

    CAMINO NUEVO (MovimientoBancarioAplicacion, _sincronizar_cartera/_sincronizar_cxp):
        volvia a preguntar "¿ya existe Cartera/CxP?" y bifurcaba a mano entre
        registrar_abono() (si existe) y registrar_abono_desde_conciliacion_bancaria()
        (si no existe) -- la misma decision que registrar_abono_desde_conciliacion_
        bancaria() YA toma internamente. Diferencia real de comportamiento: la rama
        "ya existe" del camino nuevo llamaba registrar_abono() SIN acotar al saldo
        primero, confiando en que _validar_saldo_factura() ya bloqueo el exceso antes
        -- mientras que registrar_abono_desde_conciliacion_bancaria() siempre acota
        (nunca lanza). Unificar en un solo punto de entrada hace que ambos caminos
        tengan EXACTAMENTE el mismo comportamiento, sin importar si Cartera/CxP ya
        existia o no.

No se elimina `/conciliar/` (el plan pide explicitamente conservarlo como adaptador
de compatibilidad, §41) -- lo que se elimina es la logica de sincronizacion
duplicada; ambos caminos de API delegan ahora en este unico servicio.

Nunca bloquea al caller (Bancos): un problema de Cartera/CxP nunca debe revertir una
aplicacion/conciliacion bancaria ya validada por su propio dominio (decision
DEUDA-C03, 2026-09-11, extendida a CxP en LOOP 4 de este mismo plan).
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


class PaymentApplicationService:
    """Aplica (o revierte) en Cartera/CxP el dinero de un movimiento bancario.

    Sigue siendo best-effort hacia el caller (nunca lanza ni revierte la aplicacion bancaria), pero un fallo ya no se
    pierde en un log: queda como `SincronizacionBancaria` PENDIENTE, visible en la UI y reintentable.
    """

    @staticmethod
    def _preparar(factura_uuid, monto):
        """(factura, monto) validos, o None si no hay nada que sincronizar (no es un error)."""
        if not factura_uuid or monto is None:
            return None
        try:
            monto = Decimal(str(monto))
        except Exception:
            return None
        if monto <= 0:
            return None
        from apps.facturas.models import Factura

        factura = Factura.objects.filter(uuid=factura_uuid).only("id", "naturaleza").first()
        if not factura:
            return None
        return factura, monto

    @staticmethod
    def _ejecutar(operacion, factura, monto, fecha=None, motivo=""):
        """Hace la operacion en Cartera (VENTA) o CxP (COMPRA). LANZA si el dominio destino falla."""
        factura_uuid = factura.uuid
        if factura.naturaleza == "VENTA":
            from apps.clientes.services.business_service import CarteraBusinessService as destino
        elif factura.naturaleza == "COMPRA":
            from apps.proveedores.services.business_service import (
                CuentasPagarBusinessService as destino,
            )
        else:
            return None
        if operacion == "ABONO":
            return destino.registrar_abono_desde_conciliacion_bancaria(
                factura_uuid=factura_uuid, monto=monto, fecha=fecha
            )
        return destino.revertir_abono_desde_conciliacion_bancaria(
            factura_uuid=factura_uuid, monto=monto, motivo=motivo
        )

    @staticmethod
    def _intentar(operacion, factura_uuid, monto, fecha=None, motivo=""):
        """Operacion best-effort: si falla deja la SincronizacionBancaria PENDIENTE y devuelve None."""
        preparado = PaymentApplicationService._preparar(factura_uuid, monto)
        if preparado is None:
            return None
        factura, monto = preparado
        try:
            with transaction.atomic():  # punto de guardado: un fallo no envenena la transaccion del caller
                return PaymentApplicationService._ejecutar(operacion, factura, monto, fecha, motivo)
        except Exception as exc:
            logger.warning(
                "[PaymentApplicationService] %s pendiente de sincronizar (factura_uuid=%s): %s",
                operacion,
                factura_uuid,
                exc,
            )
            PaymentApplicationService._registrar_pendiente(
                operacion, factura_uuid, monto, fecha, motivo, exc
            )
        return None

    @staticmethod
    def _registrar_pendiente(operacion, factura_uuid, monto, fecha, motivo, exc):
        from apps.bancos.models import SincronizacionBancaria as S

        error = f"{type(exc).__name__}: {exc}"[:500]
        pendiente = S.objects.filter(
            operacion=operacion,
            factura_uuid=factura_uuid,
            monto=monto,
            fecha=fecha,
            estado=S.Estado.PENDIENTE,
        ).first()
        if pendiente:
            pendiente.intentos += 1
            pendiente.ultimo_error = error
            pendiente.save(update_fields=["intentos", "ultimo_error", "updated_at"])
            return pendiente
        return S.objects.create(
            operacion=operacion,
            factura_uuid=factura_uuid,
            monto=monto,
            fecha=fecha,
            motivo=(motivo or "")[:255],
            ultimo_error=error,
        )

    @staticmethod
    def sincronizar_documento(factura_uuid, monto, fecha=None):
        """Unico punto de entrada para abonar dinero real a una Factura -- resuelve la naturaleza real del documento
        (VENTA -> Cartera/CxC, COMPRA -> CuentasPagar/CxP) y delega en el Business Service del dominio, que ya sabe
        crear-o-reusar la obligacion y acotar el monto al saldo real (nunca sobrepago). Best-effort: nunca propaga
        una excepcion al caller; un fallo queda como SincronizacionBancaria PENDIENTE."""
        return PaymentApplicationService._intentar("ABONO", factura_uuid, monto, fecha)

    @staticmethod
    def revertir_documento(factura_uuid, monto, motivo=""):
        """Reverso (B-07) de lo abonado por `sincronizar_documento()`: se borro o redujo la aplicacion bancaria, o se
        des-concilio el movimiento. Misma politica best-effort."""
        return PaymentApplicationService._intentar(
            "REVERSA", factura_uuid, monto, motivo=motivo
        )

    @staticmethod
    def reintentar(sincronizacion):
        """Reintenta una SincronizacionBancaria PENDIENTE. True si quedo RESUELTA; False si sigue pendiente."""
        from apps.bancos.models import SincronizacionBancaria as S

        if sincronizacion.estado == S.Estado.RESUELTA:
            return True
        preparado = PaymentApplicationService._preparar(
            sincronizacion.factura_uuid, sincronizacion.monto
        )
        try:
            if preparado is not None:
                factura, monto = preparado
                with transaction.atomic():
                    PaymentApplicationService._ejecutar(
                        sincronizacion.operacion,
                        factura,
                        monto,
                        sincronizacion.fecha,
                        sincronizacion.motivo,
                    )
        except Exception as exc:
            sincronizacion.intentos += 1
            sincronizacion.ultimo_error = f"{type(exc).__name__}: {exc}"[:500]
            sincronizacion.save(update_fields=["intentos", "ultimo_error", "updated_at"])
            return False
        # Sin factura (borrada) o monto invalido ya no hay nada que sincronizar: tambien se cierra.
        sincronizacion.estado = S.Estado.RESUELTA
        sincronizacion.resuelta_en = timezone.now()
        sincronizacion.ultimo_error = ""
        sincronizacion.save(update_fields=["estado", "resuelta_en", "ultimo_error", "updated_at"])
        return True
