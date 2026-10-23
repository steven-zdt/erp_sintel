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

logger = logging.getLogger(__name__)


class PaymentApplicationService:
    @staticmethod
    def sincronizar_documento(factura_uuid, monto, fecha=None):
        """Unico punto de entrada para abonar dinero real a una Factura --
        resuelve la naturaleza real del documento (VENTA -> Cartera/CxC,
        COMPRA -> CuentasPagar/CxP) y delega en el Business Service del
        dominio correspondiente, que ya sabe crear-o-reusar la obligacion y
        acotar el monto al saldo real (nunca sobrepago). Best-effort: nunca
        propaga una excepcion al caller -- un movimiento bancario ya
        validado por su propio dominio no debe revertirse por una
        discrepancia de Cartera/CxP."""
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

        try:
            if factura.naturaleza == "VENTA":
                from apps.clientes.services.business_service import (
                    CarteraBusinessService,
                )

                return CarteraBusinessService.registrar_abono_desde_conciliacion_bancaria(
                    factura_uuid=factura_uuid,
                    monto=monto,
                    fecha=fecha,
                )
            if factura.naturaleza == "COMPRA":
                from apps.proveedores.services.business_service import (
                    CuentasPagarBusinessService,
                )

                return CuentasPagarBusinessService.registrar_abono_desde_conciliacion_bancaria(
                    factura_uuid=factura_uuid,
                    monto=monto,
                    fecha=fecha,
                )
        except Exception as exc:
            logger.warning(
                "[PaymentApplicationService] No se pudo sincronizar abono para factura_uuid=%s: %s",
                factura_uuid,
                exc,
            )
        return None

    @staticmethod
    def revertir_documento(factura_uuid, monto, motivo=""):
        """Reverso (B-07) de lo abonado por `sincronizar_documento()`: se borro o redujo la
        aplicacion bancaria, o se des-concilio el movimiento. Misma politica best-effort."""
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
        try:
            if factura.naturaleza == "VENTA":
                from apps.clientes.services.business_service import CarteraBusinessService

                return CarteraBusinessService.revertir_abono_desde_conciliacion_bancaria(
                    factura_uuid=factura_uuid, monto=monto, motivo=motivo
                )
            if factura.naturaleza == "COMPRA":
                from apps.proveedores.services.business_service import (
                    CuentasPagarBusinessService,
                )

                return CuentasPagarBusinessService.revertir_abono_desde_conciliacion_bancaria(
                    factura_uuid=factura_uuid, monto=monto, motivo=motivo
                )
        except Exception as exc:
            logger.warning(
                "[PaymentApplicationService] No se pudo revertir abono de factura_uuid=%s: %s",
                factura_uuid,
                exc,
            )
        return None
