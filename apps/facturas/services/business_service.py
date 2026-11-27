"""
FacturaBusinessService — Logica de negocio avanzada para Facturas.

Responsabilidad única: Orquestar ingesta UBL/PDF, validación de naturaleza y snapshots.
SSoT para reglas de negocio fiscales y contables de la empresa.

Reglas SINTEL v3.5:
- Todos los métodos son @staticmethod.
- Snapshot Pattern: captura datos de terceros al momento de la transacción.
"""

import logging
import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.exceptions import ValidationError as DRFValidationError

from apps.empresa.models import Empresa
from apps.facturas.models import (
    MANUAL_EDITABLE_FIELDS,
    XML_IMMUTABLE_FIELDS,
    Factura,
    ItemFactura,
    ItemNotaCredito,
    NotaCredito,
)
from apps.facturas.services.crud_service import FacturaCRUDService
from apps.facturas.services.duplicados import documento_con_numero_equivalente
from apps.facturas.services.plantilla_service import GobernanzaFactura, identificar, snapshot

# Importación segura para Document Ingest Pipeline Universal
try:
    from services.document_ingest.ingest_service import ingest_document

    HAS_DOCUMENT_INGEST = True
except ImportError:
    ingest_document = None
    HAS_DOCUMENT_INGEST = False

logger = logging.getLogger(__name__)


def clean_nit(nit_str):
    if not nit_str:
        return ""
    nit_str = str(nit_str).strip()
    nit_str = nit_str.replace(".", "")
    if "-" in nit_str:
        nit_str = nit_str.split("-")[0]
    return re.sub(r"[^a-zA-Z0-9]", "", nit_str)


def same_nit(nit_a, nit_b) -> bool:
    """
    Compara dos NIT tratando el digito de verificacion (cuando viene
    delimitado por guion, ej. "900123456-7") como no significativo --
    unica funcion de comparacion de identidad fiscal (FACTURAS-UI-CRONO-01
    FASE 3, SSoT). Consolida sobre clean_nit() en vez de
    FacturaBusinessService.normalize_document_number(): esa segunda
    funcion CONCATENA el DV en vez de descartarlo (proposito distinto --
    limpieza generica de "numero" de factura, no comparacion fiscal), lo
    que daba falsos "no coincide" cuando el NIT del XML trae el DV con
    guion y Empresa.nit esta guardado sin el (hallazgo real, ver
    docs/facturas/FACTURAS_NATURALEZA_RULE.md). Requiere pasar los NIT
    "crudos" (antes de normalize_document_number), nunca ya concatenados.
    """
    a = clean_nit(nit_a)
    b = clean_nit(nit_b)
    return bool(a) and bool(b) and a == b


def normalize_business_name(name) -> str:
    """Normaliza razon social para comparacion secundaria/informativa
    (mayusculas, espacios repetidos, puntuacion no significativa) --
    NUNCA usar como unica condicion de clasificacion VENTA/COMPRA
    (FACTURAS-UI-CRONO-01, regla explicita)."""
    if not name:
        return ""
    normalized = str(name).strip().upper()
    normalized = re.sub(r"[^\w\s]", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


def same_business_name(name_a, name_b) -> bool:
    """Comprobacion COMPLEMENTARIA de razon social -- nunca decide
    VENTA/COMPRA por si sola. Ver same_nit(), que es la unica fuente de
    verdad de identidad fiscal."""
    a = normalize_business_name(name_a)
    b = normalize_business_name(name_b)
    return bool(a) and bool(b) and a == b


class FacturaBusinessService:
    """
    Servicio de logica de negocio para Facturas.
    """

    @staticmethod
    def registrar_abono(factura: Factura, monto, observaciones: str = "") -> Factura:
        """
        Fase 3 de PLAN_SSOT_PAGOS_FACTURACION.md: registra un abono sobre `factura` segun su
        naturaleza -- delega en CuentasPagarBusinessService (COMPRA) o CarteraBusinessService
        (VENTA) CUANDO la factura tiene un proveedor/cliente resoluble (reutiliza su
        materializacion automatica de CxP/Cartera y su mismo historial, PagoProveedor para
        Contabilidad). En cualquier otro caso -- sin tercero resoluble, o naturaleza ambigua/None
        (documento "REVISAR" de `_resolver_naturaleza`, un estado real y valido, no un error) --
        no hay CxP/Cartera posible: se escribe directo en Factura via PagoFacturaService, sin
        mirror que sincronizar. La escritura real de Factura.valor_pagado/estado_pago siempre
        ocurre en PagoFacturaService (Fase 2), nunca aqui directo. Usado por FacturaViewSet.
        abonar()/pagar_completamente() y por actualizar_factura_limitado() (el PATCH directo a
        estado_pago="PAGADA").
        """
        from apps.facturas.services.pagos_service import PagoFacturaService

        if factura.naturaleza == Factura.Naturaleza.COMPRA:
            from apps.proveedores.services.business_service import CuentasPagarBusinessService

            if CuentasPagarBusinessService.resolver_cuenta_pagar(str(factura.uuid)):
                CuentasPagarBusinessService.registrar_abono(
                    cuenta_pagar_uuid=str(factura.uuid), monto=monto, observaciones=observaciones
                )
            else:
                PagoFacturaService.registrar_abono(factura, monto)
        elif factura.naturaleza == Factura.Naturaleza.VENTA:
            from apps.clientes.services.business_service import CarteraBusinessService

            # Plan de Cartera (2026-11-11): Cartera es la UNICA escritora del pago de ventas. Sin
            # cliente resoluble no hay Cartera, y ya no se escribe la factura por la puerta de atras.
            if not CarteraBusinessService.resolver_cartera(str(factura.uuid)):
                raise DRFValidationError(
                    {
                        "detail": (
                            "El pago de una factura de venta se registra en Cartera: vincule la "
                            "factura a un cliente (NIT del receptor) para poder abonarla."
                        )
                    }
                )
            CarteraBusinessService.registrar_abono(cartera_uuid=str(factura.uuid), monto=monto)
        else:
            PagoFacturaService.registrar_abono(factura, monto)
        factura.refresh_from_db()
        return factura

    # FISCAL-03 (docs/fiscal/FISCAL_03_ESTADOS.md): secuencia fiscal real
    # BORRADOR -> ENVIADA -> ACEPTADA|RECHAZADA|ERROR_TRANSMISION, +ANULADA
    # como excepcion desde cualquier estado no terminal. Unica fuente de
    # verdad de que transicion es legitima -- pensada para que el pipeline
    # de transmision real (FISCAL-05, cuando exista un adaptador detras de
    # ElectronicDocumentTransportPort) la use al procesar una respuesta.
    #
    # WARNING: por decision explicita del usuario (FISCAL-03), esta matriz
    # NO esta conectada a FacturaViewSet.cambiar_estado() -- ese endpoint
    # sigue permitiendo cualquier transicion manual (hoy es el mecanismo
    # real para sincronizar a mano el estado consultado en el portal de la
    # DIAN, mientras no existe transporte real). validar_transicion_automatica()
    # esta lista para cuando FISCAL-05 la necesite, sin bloquear el uso
    # administrativo actual.
    TRANSICIONES_VALIDAS = {
        "BORRADOR": {"ENVIADA", "ANULADA"},
        "ENVIADA": {"ACEPTADA", "RECHAZADA", "ERROR_TRANSMISION", "ANULADA"},
        "ACEPTADA": {"ANULADA"},
        "RECHAZADA": {"ENVIADA", "ANULADA"},
        "ERROR_TRANSMISION": {"ENVIADA", "ANULADA"},
        "ANULADA": set(),
    }

    @staticmethod
    def validar_transicion_automatica(factura: Factura, estado_destino: str) -> None:
        """
        Valida que `estado_destino` sea alcanzable desde `factura.estado`
        segun TRANSICIONES_VALIDAS. Pensado para uso futuro del pipeline de
        transmision real (FISCAL-05) al procesar un TransmissionResult --
        NO se invoca desde FacturaViewSet.cambiar_estado() hoy (ver nota en
        TRANSICIONES_VALIDAS). Lanza DRFValidationError si la transicion no
        es legitima; no hace nada si lo es.
        """
        permitidos = FacturaBusinessService.TRANSICIONES_VALIDAS.get(factura.estado, set())
        if estado_destino not in permitidos:
            raise DRFValidationError(
                {
                    "estado": f"No se puede pasar de {factura.estado} a {estado_destino}. "
                    f"Transiciones validas desde {factura.estado}: {sorted(permitidos) or 'ninguna'}."
                }
            )

    @staticmethod
    @transaction.atomic
    def eliminar_factura(factura: Factura) -> None:
        """
        REM P0-01 (docs/remediation/REM-P0-01.md): antes de esta correccion,
        FacturaViewSet.destroy() permitia hard-delete incondicional -- incluso
        de una factura ACEPTADA con CUFE ya reconocido por la DIAN, dejando
        huerfano el AsientoContable ya extraido (el extractor de Contabilidad
        solo toma estado='ACEPTADA', ver
        apps/contabilidad/integracion/extractores/facturas.py:52,71).

        Solo BORRADOR es eliminable de forma destructiva: es el unico estado
        con evidencia real de que no hay extraccion contable posible (nunca
        fue ENVIADA, no tiene CUFE aceptado). Para cualquier otro estado, la
        via sancionada es la anulacion (transicion a ANULADA via
        cambiar_estado(), ya alcanzable desde todo estado no terminal segun
        TRANSICIONES_VALIDAS) -- nunca DELETE fisico, mismo criterio que
        Venta.anular_venta()/Gasto.anular_documento() en sus apps.

        No revierte automaticamente AsientoContable/MovimientoInventario ya
        extraidos al anular -- eso queda fuera del alcance minimo de esta
        correccion (ver docs/remediation/REM-P0-01.md "Deuda pendiente").
        """
        if factura.estado != Factura.Estado.BORRADOR:
            raise DRFValidationError(
                {
                    "estado": (
                        f"No se puede eliminar una factura en estado '{factura.estado}'. "
                        "Solo facturas en BORRADOR admiten eliminacion directa. "
                        "Use la anulacion (cambiar estado a ANULADA) para facturas ya "
                        "enviadas/aceptadas/rechazadas -- preserva la trazabilidad fiscal "
                        "y contable del documento."
                    )
                }
            )
        FacturaCRUDService.eliminar(factura)

    @staticmethod
    def reversar_cxp_por_anulacion(factura: Factura) -> None:
        """
        CXP-008 (corregido): al anular una Factura de COMPRA, si ya tiene una
        CuentasPagar materializada (registrar_abono la crea en el primer
        abono, ver CuentasPagarBusinessService._materializar_desde_factura)
        con saldo > 0, se cierra -- antes de esta correccion, anular la
        factura no tocaba la CxP, dejando la obligacion activa pese a que el
        documento que la originaba ya no era valido. Llamado desde
        FacturaViewSet.cambiar_estado() tras una transicion real a ANULADA.

        Solo aplica a COMPRA (Ventas no genera CuentasPagar). No revierte
        AsientoContable/MovimientoInventario ya extraidos -- mismo alcance
        minimo que `eliminar_factura` (REM P0-01).
        """
        if factura.naturaleza != Factura.Naturaleza.COMPRA:
            return

        from apps.proveedores.services.business_service import CuentasPagarBusinessService

        CuentasPagarBusinessService.anular_cuentas_pagar_relacionadas(
            factura_uuid=factura.uuid,
            motivo=f"Factura {factura.numero} anulada.",
        )

    @staticmethod
    @transaction.atomic
    def eliminar_item_factura(item: ItemFactura) -> None:
        """Quita un item solo de una factura en BORRADOR y recalcula sus totales.

        En cualquier otro estado el item ya hace parte del documento fiscal/contable
        (el total ya se transmitio o se contabilizo): la correccion es una nota credito.
        """
        factura = Factura.objects.select_for_update().get(pk=item.factura_id)
        if factura.estado != Factura.Estado.BORRADOR:
            raise DRFValidationError(
                {
                    "estado": (
                        f"No se puede eliminar un item de una factura en estado '{factura.estado}'. "
                        "Solo facturas en BORRADOR; las demas se corrigen con nota credito."
                    )
                }
            )
        item.delete()
        sumas = factura.items.aggregate(
            subtotal=Sum("subtotal"), impuestos=Sum("valor_iva"), total=Sum("total")
        )
        factura.subtotal = sumas["subtotal"] or Decimal("0.00")
        factura.impuestos = sumas["impuestos"] or Decimal("0.00")
        factura.total = sumas["total"] or Decimal("0.00")
        factura.save(update_fields=["subtotal", "impuestos", "total", "updated_at"])

    @staticmethod
    @transaction.atomic
    def eliminar_nota_credito(nota: NotaCredito) -> None:
        """Rollback tecnico de una carga erronea: no si Contabilidad ya la contabilizo (aunque
        despues se haya reversado) ni si su fecha cae en un periodo contable cerrado."""
        from apps.contabilidad.models import AsientoContable
        from apps.contabilidad.services.selectors import verificar_periodo_cerrado

        if AsientoContable.objects.filter(
            documento_origen_app="facturas",
            documento_origen_modelo="NotaCredito",
            documento_origen_id=nota.id,
        ).exists():
            raise DRFValidationError(
                {
                    "asiento": (
                        "La nota credito ya fue contabilizada: no se puede eliminar. "
                        "Elimine el asiento en Contabilidad."
                    )
                }
            )
        cerrado, periodo = verificar_periodo_cerrado(nota.fecha_emision)
        if cerrado:
            raise DRFValidationError(
                {"periodo": f"La nota credito pertenece al periodo contable cerrado '{periodo}'."}
            )
        factura = nota.factura
        anulaba = factura.estado == Factura.Estado.ANULADA and nota.anula_factura
        nota.delete()
        if anulaba:
            # La anulacion nacio de esta nota: sin ella la factura vuelve a estar vigente.
            factura.estado = Factura.Estado.ACEPTADA
            factura.save(update_fields=["estado", "updated_at"])
            FacturaBusinessService._sincronizar_venta(factura)

    @staticmethod
    def _sincronizar_venta(factura) -> None:
        """Ventas sigue el estado de su factura (import perezoso: ventas ya depende de facturas)."""
        from apps.ventas.services.business_service import VentaBusinessService

        VentaBusinessService.sincronizar_estado_con_factura(factura)

    @staticmethod
    def anular_factura_si_la_nota_cubre_el_total(nota: NotaCredito) -> bool:
        """Una nota credito por el valor total anula la factura: pasa a ANULADA (y Contabilidad
        deja de contabilizar a ambas). Una nota parcial no cambia el estado de la factura."""
        factura = Factura.objects.get(pk=nota.factura_id)
        if factura.estado != Factura.Estado.ACEPTADA or not nota.anula_factura:
            return False
        if not GobernanzaFactura.nota_total_anula(factura):
            return False
        factura.estado = Factura.Estado.ANULADA
        factura.save(update_fields=["estado", "updated_at"])
        FacturaBusinessService._sincronizar_venta(factura)
        return True

    @staticmethod
    @transaction.atomic
    def crear_factura_desde_venta(dto: dict):
        """
        Crea una Factura de Venta electronica a partir del DTO canonico generado
        por VentaBusinessService._construir_dto_factura().

        El DTO debe contener:
          - emisor.nit / emisor.razon_social (snapshot empresa)
          - receptor.nit / receptor.razon_social (snapshot cliente)
          - totales.subtotal, totales.impuestos, totales.total
          - fecha_emision, lineas[], cliente_uuid, venta_uuid

        Genera un numero de factura provisional BORR-VTA-{uuid8} hasta que
        la DIAN asigne el numero definitivo en el proceso de firma y envio.
        Retorna la instancia de Factura creada.
        """
        import uuid as uuid_lib

        from django.db.models import Max

        emisor = dto.get("emisor", {})
        receptor = dto.get("receptor", {})
        totales = dto.get("totales", {})
        lineas = dto.get("lineas", [])

        # Numero provisional unico
        venta_uuid_str = dto.get("venta_uuid", str(uuid_lib.uuid4()))
        numero_provisional = "BORR-VTA-" + venta_uuid_str.replace("-", "").upper()[:12]

        # Consecutivo dentro de facturas VENTA de la empresa.
        # WARNING: [PERF-C2] select_for_update() sobre la fila Empresa (singleton)
        # serializa la asignacion de consecutivo entre transacciones concurrentes,
        # sin bloquear la tabla Factura (que crece sin limite). Mismo patron de lock sobre
        # entidad "contenedora" que ResolucionDIAN en gastos/services/crud_service.py.
        list(Empresa.objects.select_for_update().filter(singleton_key=1).only("id"))
        max_consec = (
            Factura.objects.filter(naturaleza=Factura.Naturaleza.VENTA).aggregate(
                m=Max("consecutivo")
            )["m"]
            or 0
        )
        consecutivo = max_consec + 1

        # Resolucion DIAN para poblar campos de autorizacion
        resol = dto.get("resolucion", {})
        num_definitivo = dto.get("numero_externo") or dto.get("num_fac") or numero_provisional

        # [OSF Fase F10] `sede_id` viaja en el DTO como dato plano (nunca
        # una FK directa Ventas->Facturas, ver VentaBusinessService.
        # _construir_dto_factura()). Un id invalido se ignora silenciosamente
        # (degrada a sede=None) en vez de romper la creacion de la Factura por
        # un dato de contexto secundario.
        sede = None
        sede_id_dto = dto.get("sede_id")
        if sede_id_dto:
            from apps.empresa.models import Sede

            sede = Sede.objects.filter(id=sede_id_dto).first()

        factura_data = {
            "numero": num_definitivo,
            "consecutivo": consecutivo,
            "tipo": Factura.TipoFactura.FE,
            "estado": Factura.Estado.BORRADOR,
            "naturaleza": Factura.Naturaleza.VENTA,
            # Facturas Hub FASE 7-8: crear_factura_desde_venta() nunca pasa
            # por guardar_desde_dto() -- es el unico otro punto de creacion
            # de Factura, siempre INTERNO/SINTEL (push real desde Ventas).
            "origen": Factura.Origen.INTERNO,
            "source_system": Factura.SourceSystem.SINTEL,
            "fecha_emision": timezone.now(),
            "fecha_vencimiento": dto.get("fecha_vencimiento") or None,
            "emisor_nit": emisor.get("nit", ""),
            "emisor_razon_social": emisor.get("razon_social", ""),
            "emisor_direccion": emisor.get("direccion", ""),
            "emisor_email": emisor.get("email", ""),
            "emisor_telefono": emisor.get("telefono", ""),
            "receptor_nit": receptor.get("nit", ""),
            "receptor_razon_social": receptor.get("razon_social", ""),
            "receptor_email": receptor.get("email", ""),
            "subtotal": Decimal(str(totales.get("subtotal", "0"))),
            "impuestos": Decimal(str(totales.get("impuestos", "0"))),
            "total": Decimal(str(totales.get("total", "0"))),
            "moneda": dto.get("moneda", "COP"),
            "cliente_uuid": dto.get("cliente_uuid"),
            "sede": sede,
            # Campos DIAN generados en Fase 5 (None en vez de "" para campos unique/integer)
            "cufe": dto.get("cufe") or None,
            "qr_url": dto.get("qr_string") or None,
            "xml_content": dto.get("xml_content") or None,
            "dian_response_xml": dto.get("dian_response_xml") or None,
            # Datos de autorizacion de la resolucion
            "autorizacion_numero": resol.get("numero_autorizacion") or None,
            "autorizacion_prefijo": resol.get("prefijo") or None,
            "autorizacion_rango_desde": int(resol["desde"]) if resol.get("desde") else None,
            "autorizacion_rango_hasta": int(resol["hasta"]) if resol.get("hasta") else None,
            "autorizacion_vigencia_inicio": resol.get("fecha_inicio") or None,
            "autorizacion_vigencia_fin": resol.get("fecha_fin") or None,
        }

        # COTIZACIONES-02: cierre del gap de idempotencia documentado --
        # antes, este metodo confiaba por completo en que el caller
        # (VentaBusinessService.procesar_y_facturar_venta, COMERCIAL-04)
        # revisara Venta.estado==FACTURADA_DIAN antes de invocar. Ahora la
        # propia Factura tiene un UniqueConstraint(numero)
        # (migracion facturas.0041) y esta funcion se protege a si misma:
        # si una llamada concurrente/repetida ya inserto la misma
        # Factura(numero) entre el calculo del consecutivo y este
        # insert, se recupera y devuelve la existente en vez de propagar el
        # IntegrityError. transaction.atomic() anidado crea un savepoint
        # real (nunca un savepoint "pelado" fuera de atomic() -- ver
        # incidente documentado de 2026-08-25) para que el rollback del
        # INSERT fallido no envenene la transaccion exterior.
        from django.db import IntegrityError

        try:
            with transaction.atomic():
                factura = FacturaCRUDService.crear(factura_data)
        except IntegrityError:
            factura_existente = (
                Factura.objects.filter(
                    numero=num_definitivo,
                )
                .only(
                    "id",
                    "uuid",
                    "numero",
                    "naturaleza",
                    "cufe",
                    "cliente_uuid",
                    "proveedor_uuid",
                )
                .first()
            )
            if not factura_existente:
                raise
            logger.info(
                "[FacturaBS] Factura ya existia (idempotencia numero=%s) -- "
                "devolviendo existente id=%s en vez de duplicar.",
                num_definitivo,
                factura_existente.id,
            )
            return factura_existente

        # Crear ItemFactura por cada linea del DTO
        from apps.facturas.models import ItemFactura

        items_a_crear = []
        for idx, linea in enumerate(lineas):
            cant = Decimal(str(linea.get("cantidad", "1")))
            pu = Decimal(str(linea.get("valor_unitario", "0")))
            pct_iva = Decimal(str(linea.get("porcentaje_iva", "0")))
            sub = cant * pu
            # El IVA del XML manda (AIU: va solo sobre la utilidad); sin el, subtotal x tarifa.
            iva_xml = linea.get("valor_iva")
            iva_val = (
                Decimal(str(iva_xml)) if iva_xml is not None else sub * (pct_iva / Decimal("100"))
            )
            items_a_crear.append(
                ItemFactura(
                    factura=factura,
                    linea_id=str(idx + 1),
                    descripcion=linea.get("descripcion", ""),
                    cantidad=cant,
                    valor_unitario=pu,
                    porcentaje_iva=pct_iva,
                    valor_iva=iva_val,
                    subtotal=sub,
                    total=sub + iva_val,
                )
            )
        if items_a_crear:
            ItemFactura.objects.bulk_create(items_a_crear)

        logger.info(
            "[FacturaBS] Factura creada desde Venta: numero=%s id=%s",
            factura.numero,
            factura.id,
        )
        return factura

    @staticmethod
    def _resolver_cliente_existente(receptor_nit_raw: str | None):
        """
        Reestructuracion arquitectonica (Facturas = document store, no dueño
        de Cliente): busca un Cliente YA EXISTENTE por NIT -- solo lectura,
        nunca crea. Usa clean_nit() (SSoT de comparacion fiscal, descarta el
        DV) sobre el NIT crudo, no normalize_document_number() (que lo
        concatena, formato distinto al usado para persistir numero_documento
        en Cliente).
        """
        nit = clean_nit(receptor_nit_raw)
        if not nit:
            return None
        from apps.clientes.services.selectors import ClienteSelector

        return ClienteSelector.get_cliente_by_documento(
            tipo_documento="NIT",
            numero_documento=nit,
        )

    @staticmethod
    def _resolver_proveedor_existente(emisor_nit_raw: str | None):
        """Equivalente a _resolver_cliente_existente() para Proveedor -- solo lectura."""
        nit = clean_nit(emisor_nit_raw)
        if not nit:
            return None
        from apps.proveedores.models import Proveedor

        return (
            Proveedor.objects.filter(
                tipo_documento="NIT",
                numero_documento=nit,
            )
            .only("id", "uuid")
            .first()
        )

    @staticmethod
    def normalize_document_number(value: str | None) -> str:
        """
        Normaliza números de documento eliminando espacios y caracteres no imprimibles.
        """
        if not value:
            return ""
        normalized = str(value).strip()
        normalized = re.sub(r"[^\w\-\.]", "", normalized)
        # Si es un NIT, estandarizar eliminando guiones y puntos
        if re.match(r"^[\d\-\.]+$", normalized) and not re.search(r"[A-Za-z]", normalized):
            normalized = normalized.replace("-", "").replace(".", "")
        return normalized

    @staticmethod
    def _resolver_naturaleza(
        emisor_nit: str | None, receptor_nit: str | None, empresa_nit: str | None
    ) -> str | None:
        """
        Resuelve si la factura es VENTA, COMPRA, o ambigua (SSoT).

        Retorna None ("Revisar" en UI, FACTURAS-UI-CRONO-01) en vez de
        adivinar cuando: la Empresa no tiene NIT configurado; emisor Y
        receptor son ambos la propia empresa (autofactura, caso no
        cubierto por esta regla); o ni emisor ni receptor son
        identificables como la empresa. Antes de esta mision, cualquier
        caso que no fuera "emisor == empresa" caia por defecto a COMPRA
        sin importar si el emisor estaba vacio o si el documento era en
        realidad ambiguo -- regla explicita nueva: "no inventar
        naturaleza". Usa same_nit() (no normalize_document_number) para
        que el digito de verificacion con guion no cause falsos
        negativos -- ver same_nit().
        """
        if not empresa_nit:
            return None

        tiene_emisor = bool(clean_nit(emisor_nit))
        tiene_receptor = bool(clean_nit(receptor_nit))
        emisor_es_empresa = tiene_emisor and same_nit(emisor_nit, empresa_nit)
        receptor_es_empresa = tiene_receptor and same_nit(receptor_nit, empresa_nit)

        if emisor_es_empresa and receptor_es_empresa:
            return None
        if emisor_es_empresa:
            # A diferencia de COMPRA (ver rama de abajo), VENTA no exige
            # receptor presente: ya sabemos con certeza que el emisor
            # somos nosotros (comparacion de NIT positiva), lo cual basta
            # -- mismo comportamiento que el wrapper de compatibilidad
            # _determinar_naturaleza() siempre tuvo (nunca recibio
            # receptor_nit), confirmado por su propia suite de tests
            # (test_naturaleza_unit.py::test_venta_igual). El FASE 4 de la
            # mision solo lista "Proveedor | Sin receptor | REVISAR" como
            # fila explicita -- no su simetrico.
            return Factura.Naturaleza.VENTA
        if receptor_es_empresa:
            # "Sin emisor | Nuestra Empresa | REVISAR" (FASE 4): que el
            # receptor seamos nosotros no basta si no sabemos quien
            # emitio el documento -- nunca inventar un proveedor.
            return Factura.Naturaleza.COMPRA if tiene_emisor else None
        return None

    @staticmethod
    def _derivar_a_revision_manual(
        result: dict, contenido, filename: str, *, origen: str, procedencia: dict | None = None
    ) -> None:
        """Si el rechazo es por la fecha de emision, deja el XML en la bandeja de revision manual."""
        from apps.facturas.services.revision_manual_service import (
            RevisionManualFacturaService,
            es_error_de_fecha,
        )

        motivo = es_error_de_fecha(result)
        if not motivo or not contenido:
            return
        xml_text = (
            contenido.decode("utf-8", errors="ignore")
            if isinstance(contenido, bytes)
            else str(contenido)
        )
        try:
            RevisionManualFacturaService.registrar(
                xml_text=xml_text,
                motivo=motivo,
                origen=origen,
                dto=result.get("dto") or {},
                nombre_archivo=filename or "",
                procedencia=procedencia,
            )
        except Exception:  # la bandeja nunca debe tapar el rechazo original
            logger.exception("[FacturaBS] no se pudo registrar la revision manual")

    @staticmethod
    @transaction.atomic
    def guardar_desde_dto(
        dto: dict[str, Any],
        xml_text: str = None,
        file_bytes: bytes = None,
        file_type: str = "xml",
        aceptar_ajena: bool = False,
    ) -> tuple[dict[str, Any], int]:
        """
        Persiste factura desde DTO canonico (v3.5).

        `aceptar_ajena=True` (el usuario eligio cargarlo desde la bandeja del correo): se admite un documento
        cuyo emisor y receptor no son la empresa; queda sin naturaleza ("Revisar"), nunca inventada.

        Soporta el DTO del pipeline universal (nested: emisor.nit, totales.subtotal, etc.)
        y el DTO legacy (flat: emisor_nit, subtotal, etc.).
        """
        while isinstance(dto.get("dto"), dict):
            dto = dto["dto"]

        # Empresa singleton: su NIT decide la naturaleza (VENTA/COMPRA).
        empresa_instance = Empresa.get_solo()
        if not empresa_instance:
            return {
                "error": "empresa_no_configurada",
                "message": "No hay ninguna empresa configurada.",
            }, 422

        # --- Helpers para leer nested O flat ---
        emisor = dto.get("emisor", {}) if isinstance(dto.get("emisor"), dict) else {}
        receptor = dto.get("receptor", {}) if isinstance(dto.get("receptor"), dict) else {}
        totales = dto.get("totales", {}) if isinstance(dto.get("totales"), dict) else {}
        identificadores = (
            dto.get("identificadores", {}) if isinstance(dto.get("identificadores"), dict) else {}
        )
        autorizacion = (
            dto.get("autorizacion", {}) if isinstance(dto.get("autorizacion"), dict) else {}
        )
        doc_type = dto.get("document_type") or dto.get("type") or dto.get("tipo") or ""
        doc_type_normalized = str(doc_type).lower()
        is_credit_note = "creditnote" in doc_type_normalized or doc_type_normalized in {
            "nc",
            "nota_credito",
        }

        # Extraer y normalizar
        numero = FacturaBusinessService.normalize_document_number(dto.get("numero"))
        # NIT "crudos" (antes de normalize_document_number, que concatena el
        # DV) -- same_nit()/clean_nit() son la unica fuente de verdad de
        # comparacion fiscal (FACTURAS-UI-CRONO-01 FASE 3). emisor_nit/
        # receptor_nit (normalizados) se conservan solo para el snapshot
        # guardado en el modelo, nunca para decidir identidad/naturaleza.
        emisor_nit_raw = emisor.get("nit") or dto.get("emisor_nit", "")
        receptor_nit_raw = receptor.get("nit") or dto.get("receptor_nit", "")
        emisor_nit = FacturaBusinessService.normalize_document_number(emisor_nit_raw)
        receptor_nit = FacturaBusinessService.normalize_document_number(receptor_nit_raw)

        # Validacion de campos obligatorios
        if not numero or (not is_credit_note and (not emisor_nit or not receptor_nit)):
            return {
                "error": "missing_required_fields",
                "message": "Numero, NIT Emisor y NIT Receptor son obligatorios.",
            }, 422

        # Gobernanza: se identifica el documento (venta, compra, nota credito, nota debito o sin
        # identificar: el tipo UBL y el rol de la empresa) y se procesa bajo la plantilla de ese tipo.
        es_nota_debito = "debitnote" in doc_type_normalized or doc_type_normalized in {
            "nd",
            "nota_debito",
        }
        tipo_documento = "NC" if is_credit_note else "ND" if es_nota_debito else "FE"
        naturaleza = FacturaBusinessService._resolver_naturaleza(
            emisor_nit_raw, receptor_nit_raw, empresa_instance.nit
        )
        ambito, plantilla, reglas = identificar(tipo_documento, naturaleza)

        # Validar pertenencia del NIT (DIAN) - Fase 1
        aceptar_ajena = aceptar_ajena or reglas.flag("identificacion", "admite_documento_ajeno")
        if (
            not aceptar_ajena
            and not same_nit(emisor_nit_raw, empresa_instance.nit)
            and not same_nit(receptor_nit_raw, empresa_instance.nit)
        ):
            from django.core.exceptions import ValidationError as DjangoValidationError

            raise DjangoValidationError(
                "El NIT de la empresa actual no coincide con el emisor ni con el receptor del documento."
            )

        # Cascading Security
        if naturaleza == Factura.Naturaleza.COMPRA and not is_credit_note and not aceptar_ajena:
            nit_empresa = FacturaBusinessService.normalize_document_number(empresa_instance.nit)
            if receptor_nit != nit_empresa:
                return {
                    "error": "document_not_for_empresa",
                    "message": f"Documento dirigido a tercero (NIT receptor: {receptor_nit}). No pertenece a esta empresa.",
                }, 422

        cliente_uuid = None
        proveedor_uuid = None
        emisor.get("razon_social") or dto.get("emisor_razon_social", "")
        emisor.get("direccion") or dto.get("emisor_direccion", "")
        emisor.get("email") or dto.get("emisor_email", "")
        emisor.get("telefono") or dto.get("emisor_telefono", "")
        emisor.get("actividad_ciiu") or dto.get("emisor_actividad_ciiu", "")
        receptor.get("razon_social") or dto.get("receptor_razon_social", "")
        receptor.get("direccion") or dto.get("receptor_direccion", "")
        receptor.get("email") or dto.get("receptor_email", "")
        receptor.get("telefono") or dto.get("receptor_telefono", "")

        cufe = (
            identificadores.get("cufe")
            or identificadores.get("cude")
            or identificadores.get("uuid")
            or dto.get("cufe", "")
        )
        # --- VINCULACIÓN DE NOTA DE CRÉDITO (Fase 7) ---
        if dto.get("tipo") == "NC":
            ref_cufe = dto.get("ref_factura_cufe")
            ref_numero = dto.get("ref_factura_numero")

            # Buscar factura original para el vínculo 1:1
            factura_original = None
            if ref_cufe:
                factura_original = Factura.objects.filter(cufe=ref_cufe).first()

            if not factura_original and ref_numero:
                factura_original = Factura.objects.filter(numero=ref_numero).first()

            if factura_original:
                # [VALIDACIÓN] Evitar duplicados (Idempotencia de Negocio)
                if NotaCredito.objects.filter(factura=factura_original).exists():
                    logger.warning(
                        f"[facturas:nc] Intento de duplicar NC para factura {factura_original.numero}"
                    )
                    return {"error": "Ya existe una Nota de Crédito asociada a esta factura."}, 422

                # Inyectar factura_id en el DTO para el CRUDService
                dto["factura_id"] = factura_original.id
                logger.info(
                    f"[facturas:nc] Vinculando NC {dto.get('numero')} con factura {factura_original.numero}"
                )
            else:
                logger.warning(
                    f"[facturas:nc] NC {dto.get('numero')} sin factura de referencia encontrada (CUFE: {ref_cufe})"
                )

        # Idempotencia por CUFE
        if cufe:
            if is_credit_note:
                nota_existente = (
                    NotaCredito.objects.filter(cude=cufe)
                    .only("id", "uuid", "numero", "cude")
                    .first()
                )
                if nota_existente:
                    return {
                        "id": nota_existente.id,
                        "uuid": str(nota_existente.uuid),
                        "numero": nota_existente.numero,
                        "cude": nota_existente.cude,
                        "created": False,
                        "error": "duplicate",
                        "message": "Nota credito ya existe.",
                    }, 200

            factura_existente = (
                Factura.objects.filter(cufe=cufe)
                .only(
                    "id",
                    "uuid",
                    "numero",
                    "naturaleza",
                    "cufe",
                    "cliente_uuid",
                    "proveedor_uuid",
                )
                .first()
            )
            if factura_existente:
                # Reestructuracion arquitectonica (mision "Facturas = document
                # store"): Facturas ya NO crea Cliente/Proveedor como efecto
                # lateral de importar un documento -- solo RESUELVE (lectura)
                # un tercero que ya exista por NIT. Si no existe, la
                # referencia queda sin resolver (cliente_uuid/proveedor_uuid
                # en None); vincularlo es responsabilidad de Clientes/
                # Proveedores o de una accion manual del usuario, nunca un
                # side-effect automatico de la ingestion documental.
                if (
                    factura_existente.naturaleza == Factura.Naturaleza.VENTA
                    and not factura_existente.cliente_uuid
                ):
                    cliente = FacturaBusinessService._resolver_cliente_existente(receptor_nit_raw)
                    if cliente:
                        FacturaCRUDService.actualizar(
                            factura_existente, {"cliente_uuid": cliente.uuid}
                        )

                if (
                    factura_existente.naturaleza == Factura.Naturaleza.COMPRA
                    and not factura_existente.proveedor_uuid
                ):
                    proveedor = FacturaBusinessService._resolver_proveedor_existente(emisor_nit_raw)
                    if proveedor:
                        FacturaCRUDService.actualizar(
                            factura_existente, {"proveedor_uuid": proveedor.uuid}
                        )

                return {
                    "id": factura_existente.id,
                    "uuid": str(factura_existente.uuid),
                    "numero": factura_existente.numero,
                    "naturaleza": factura_existente.naturaleza,
                    "cufe": factura_existente.cufe,
                    "created": False,
                    "message": "Factura ya existe.",
                }, 200
        else:
            # F26-006: sin CUFE (documento incompleto o DTO armado a mano)
            # la rama anterior no aplica, pero Factura.cufe/NotaCredito.cude
            # siguen siendo unique -- guardar "" ahi choca contra la unique
            # constraint con un IntegrityError sin manejar en el segundo
            # intento. Fallback de idempotencia por numero (mismo criterio
            # de "ya existe" que la rama por CUFE) antes de seguir a crear.
            if is_credit_note:
                nota_existente = (
                    NotaCredito.objects.filter(numero=numero)
                    .only("id", "uuid", "numero", "cude")
                    .first()
                )
                if nota_existente:
                    return {
                        "id": nota_existente.id,
                        "uuid": str(nota_existente.uuid),
                        "numero": nota_existente.numero,
                        "cude": nota_existente.cude,
                        "created": False,
                        "error": "duplicate",
                        "message": "Nota credito ya existe (idempotencia por numero, sin CUFE).",
                    }, 200
            else:
                factura_existente = (
                    Factura.objects.filter(numero=numero)
                    .only("id", "uuid", "numero", "naturaleza", "cufe")
                    .first()
                )
                if factura_existente:
                    return {
                        "id": factura_existente.id,
                        "uuid": str(factura_existente.uuid),
                        "numero": factura_existente.numero,
                        "naturaleza": factura_existente.naturaleza,
                        "cufe": factura_existente.cufe,
                        "created": False,
                        "message": "Factura ya existe (idempotencia por numero, sin CUFE).",
                    }, 200

        # Factura.numero es unique: un numero ya usado con OTRO CUFE (o sin CUFE
        # previo) no es el mismo documento; responder conflicto en vez de dejar
        # que la unique constraint reviente como 500.
        numero_en_uso = Factura.objects.filter(numero=numero).only("id", "cufe").first()
        if numero_en_uso:
            return {
                "error": "numero_duplicado",
                "message": (
                    f"Ya existe un documento con el numero {numero} y un CUFE distinto. "
                    "No se importa para no sobrescribir ni duplicar."
                ),
            }, 409

        # El mismo documento escrito distinto (`FE 123` / `fe-123`) tampoco se importa dos veces
        equivalente = documento_con_numero_equivalente(numero, emisor_nit)
        if equivalente:
            return {
                "error": "numero_duplicado",
                "message": (
                    f"Ya existe el documento {equivalente.numero}, que es el mismo numero "
                    f"({numero}) escrito con otro formato. No se importa para no duplicarlo."
                ),
            }, 409

        # Fecha emision
        # Regla fiscal (PLAN_ACCION_PARSEO 2026-11-12): la fecha de emision SOLO sale del documento. Si falta o no
        # se puede leer, NO se inventa (ni now() ni la fecha del correo): el documento no se guarda.
        fecha_emision_raw = dto.get("fecha_emision")
        fecha_emision = None
        if isinstance(fecha_emision_raw, str):
            try:
                fecha_emision = parse_datetime(fecha_emision_raw.strip())
                if fecha_emision is None:
                    d = parse_date(fecha_emision_raw.strip())
                    if d is not None:
                        fecha_emision = timezone.make_aware(
                            datetime.combine(d, datetime.min.time())
                        )
            except ValueError:  # formato correcto pero imposible (mes 13, dia 45...)
                fecha_emision = None
        elif hasattr(fecha_emision_raw, "tzinfo"):
            fecha_emision = fecha_emision_raw
        if fecha_emision is None:
            rechazo = {
                "error": "fecha_emision_invalida" if fecha_emision_raw else "fecha_emision_ausente",
                "message": (
                    "El documento no trae una fecha de emision valida: no se guarda ni se le asigna "
                    "ninguna fecha. Requiere revision manual con el XML original."
                ),
                "dto": dto,
            }
            FacturaBusinessService._derivar_a_revision_manual(
                rechazo, xml_text, dto.get("source_filename") or "", origen="CARGA"
            )
            return rechazo, 422

        # Fecha vencimiento
        fecha_vencimiento_raw = dto.get("fecha_vencimiento")
        fecha_vencimiento = (
            parse_date(fecha_vencimiento_raw)
            if isinstance(fecha_vencimiento_raw, str)
            else fecha_vencimiento_raw
        )

        # Determinar tipo de factura
        if is_credit_note:
            tipo = Factura.TipoFactura.NC
        elif es_nota_debito:
            tipo = Factura.TipoFactura.ND
        else:
            tipo = Factura.TipoFactura.FE

        # Estado: importadas se marcan como ACEPTADA
        estado = dto.get("estado") or Factura.Estado.ACEPTADA

        # Gobernanza: lo que la plantilla del tipo de documento exige para recibirlo
        original_encontrada = False
        if tipo == Factura.TipoFactura.ND:
            referencia_nd = dto.get("referencia") or {}
            ref_cufe_nd = referencia_nd.get("cufe") or dto.get("ref_factura_cufe")
            ref_numero_nd = referencia_nd.get("numero") or dto.get("ref_factura_numero")
            original_encontrada = bool(
                (ref_cufe_nd and Factura.objects.filter(cufe=ref_cufe_nd).exists())
                or (ref_numero_nd and Factura.objects.filter(numero=ref_numero_nd).exists())
            )
        try:
            GobernanzaFactura.validar_carga(
                reglas, tipo=tipo, cufe=cufe, original_encontrada=original_encontrada
            )
        except DRFValidationError as exc:
            return {
                "error": "plantilla_exige_requisitos",
                "message": f"El documento no cumple la plantilla de {ambito}.",
                "detalle": exc.detail,
            }, 422

        factura_original_para_nc = None
        if tipo == Factura.TipoFactura.NC:
            referencia_dto = dto.get("referencia", {})
            ref_cufe = referencia_dto.get("cufe") or dto.get("ref_factura_cufe")
            ref_numero = referencia_dto.get("numero") or dto.get("ref_factura_numero")

            if ref_cufe:
                factura_original_para_nc = (
                    Factura.objects.filter(cufe=ref_cufe).only("id", "numero", "cufe").first()
                )

            if not factura_original_para_nc and ref_numero:
                factura_original_para_nc = (
                    Factura.objects.filter(numero=ref_numero).only("id", "numero", "cufe").first()
                )

            if not factura_original_para_nc:
                return {
                    "error": "missing_invoice",
                    "message": "Factura original no encontrada.",
                }, 422

            if NotaCredito.objects.filter(factura=factura_original_para_nc).exists():
                logger.warning(
                    f"[facturas:nc] Intento de duplicar NC para factura {factura_original_para_nc.numero}"
                )
                return {
                    "error": "already_has_nc",
                    "message": "La factura ya tiene nota credito.",
                }, 422

        # Reestructuracion arquitectonica (mision "Facturas = document
        # store"): solo RESUELVE (lectura) un tercero que ya exista por NIT
        # -- nunca lo crea. cliente_uuid/proveedor_uuid quedan en None
        # (valor por defecto ya asignado arriba) cuando no hay match; eso NO
        # bloquea la persistencia del documento fiscal.
        if naturaleza == Factura.Naturaleza.VENTA:
            cliente = FacturaBusinessService._resolver_cliente_existente(receptor_nit_raw)
            cliente_uuid = cliente.uuid if cliente else None
        elif naturaleza == Factura.Naturaleza.COMPRA:
            proveedor = FacturaBusinessService._resolver_proveedor_existente(emisor_nit_raw)
            proveedor_uuid = proveedor.uuid if proveedor else None

        # Construir factura_data con TODOS los campos del modelo
        factura_data = {
            "numero": numero,
            "prefijo": dto.get("prefijo", ""),
            # REM P3-08 (docs/remediation/REM-P3-08.md): `consecutivo` es
            # exclusivamente el consecutivo INTERNO asignado por
            # crear_factura_desde_venta() (Empresa.select_for_update() +
            # Max()+1); para Origen.EXTERNO el DTO importado no trae ese
            # concepto -- 0 es un sentinel de "no aplica", NUNCA un
            # consecutivo real. La identidad fiscal real de CUALQUIER
            # Factura (interna o externa) es siempre `numero`
            # (unique=True), nunca `consecutivo`. No se hizo el campo
            # nullable (evaluado y descartado: requeriria migracion +
            # tocar cada consumidor que asume int, para un campo que ya no
            # se usa como identificador en ningun lado real) -- se
            # documenta el sentinel en su lugar.
            "consecutivo": dto.get("consecutivo", 0),
            "tipo": tipo,
            "estado": estado,
            "naturaleza": naturaleza,
            "plantilla": plantilla,
            "plantilla_snapshot": snapshot(plantilla, reglas, ambito),
            # Facturas Hub FASE 7-8: guardar_desde_dto() es el unico punto
            # de persistencia alcanzable desde importacion XML/upload
            # (confirmado en docs/facturas/FACTURAS_HUB_BASELINE.md §1) --
            # siempre EXTERNO. source_system solo si el DTO lo declara
            # explicitamente (nunca inferido del contenido del XML).
            "origen": Factura.Origen.EXTERNO,
            "source_system": dto.get("source_system") or Factura.SourceSystem.DESCONOCIDO,
            # UBL metadata
            "ubl_version": dto.get("ubl_version", ""),
            "customization_id": dto.get("customization_id", ""),
            "profile_id": dto.get("profile_id", ""),
            "profile_execution_id": dto.get("profile_execution_id", ""),
            "invoice_type_code": dto.get("invoice_type_code", ""),
            # Fechas
            "fecha_emision": fecha_emision,
            "fecha_vencimiento": fecha_vencimiento,
            # Emisor snapshot
            "emisor_nit": emisor_nit,
            "emisor_razon_social": emisor.get("razon_social") or dto.get("emisor_razon_social", ""),
            "emisor_direccion": emisor.get("direccion") or dto.get("emisor_direccion", ""),
            "emisor_email": emisor.get("email") or dto.get("emisor_email", ""),
            "emisor_telefono": emisor.get("telefono") or dto.get("emisor_telefono", ""),
            "emisor_actividad_ciiu": emisor.get("actividad_ciiu")
            or dto.get("emisor_actividad_ciiu", ""),
            # Receptor snapshot
            "receptor_nit": receptor_nit,
            "receptor_razon_social": receptor.get("razon_social")
            or dto.get("receptor_razon_social", ""),
            "receptor_direccion": receptor.get("direccion") or dto.get("receptor_direccion", ""),
            "receptor_email": receptor.get("email") or dto.get("receptor_email", ""),
            "receptor_telefono": receptor.get("telefono") or dto.get("receptor_telefono", ""),
            "cliente_uuid": cliente_uuid,
            "proveedor_uuid": proveedor_uuid,
            # Totales
            "moneda": totales.get("moneda") or dto.get("moneda", "COP"),
            "subtotal": totales.get("subtotal") or dto.get("subtotal", 0),
            "impuestos": totales.get("impuestos") or dto.get("impuestos", 0),
            "total": totales.get("total") or dto.get("total", 0),
            # Pago
            "forma_pago": dto.get("forma_pago", ""),
            "medio_pago_codigo": dto.get("medio_pago_codigo", ""),
            "payment_due_date": parse_date(dto.get("payment_due_date"))
            if isinstance(dto.get("payment_due_date"), str)
            else dto.get("payment_due_date"),
            # CUFE / identificadores
            # F26-006: None (no "") cuando falta -- unique=True + null=True
            # permite multiples NULL sin chocar; "" repetido si chocaba.
            "cufe": cufe or None,
            "qr_code": dto.get("qr_code", ""),
            "qr_url": dto.get("qr_url", ""),
            # Autorizacion DIAN
            "autorizacion_numero": autorizacion.get("numero") or dto.get("autorizacion_numero", ""),
            "autorizacion_prefijo": autorizacion.get("prefijo")
            or dto.get("autorizacion_prefijo", ""),
            "autorizacion_rango_desde": autorizacion.get("rango_desde")
            or dto.get("autorizacion_rango_desde", 0),
            "autorizacion_rango_hasta": autorizacion.get("rango_hasta")
            or dto.get("autorizacion_rango_hasta", 0),
            "autorizacion_vigencia_inicio": parse_date(autorizacion.get("vigencia_inicio"))
            if isinstance(autorizacion.get("vigencia_inicio"), str)
            else autorizacion.get("vigencia_inicio") or dto.get("autorizacion_vigencia_inicio"),
            "autorizacion_vigencia_fin": parse_date(autorizacion.get("vigencia_fin"))
            if isinstance(autorizacion.get("vigencia_fin"), str)
            else autorizacion.get("vigencia_fin") or dto.get("autorizacion_vigencia_fin"),
            # DIAN validation
            "dian_validation_code": dto.get("dian_validation_code", ""),
            "dian_validation_desc": dto.get("dian_validation_desc", ""),
            "dian_validation_fecha": parse_date(dto.get("dian_validation_fecha"))
            if isinstance(dto.get("dian_validation_fecha"), str)
            else dto.get("dian_validation_fecha"),
            "dian_validation_hora": dto.get("dian_validation_hora"),
            "dian_response_xml": dto.get("dian_response_xml", ""),
        }

        # Anexos
        anexos_data = {
            "ubl_xml": xml_text
            or (
                file_bytes.decode("utf-8", errors="ignore")
                if file_bytes and file_type == "xml"
                else ""
            ),
        }

        factura = FacturaCRUDService.crear(factura_data, anexos_data)

        # Cartera: si la factura de venta ya llega vencida (segun su fecha o el plazo del cliente)
        # queda registrada con su atraso. Nunca bloquea la carga.
        if cliente_uuid and naturaleza == Factura.Naturaleza.VENTA:
            from apps.clientes.services.business_service import CarteraBusinessService

            CarteraBusinessService.registrar_factura_vencida(factura)

        # D-P6: la compra nace con su cuenta por pagar (solo con proveedor ya existente y certeza del
        # documento). Un fallo aqui nunca bloquea la carga: queda en la lista unificada y se materializa al pagar.
        if naturaleza == Factura.Naturaleza.COMPRA:
            try:
                from django.db import transaction as _tx

                from apps.proveedores.services.business_service import CuentasPagarBusinessService

                with _tx.atomic():
                    CuentasPagarBusinessService.materializar_al_cargar(factura)
            except Exception:
                logger.exception("[facturas] no se pudo crear la CxP de %s", factura.numero)

        # Guardar impuestos desglosados - Fase 2
        from apps.facturas.models import FacturaImpuesto

        for imp_dto in dto.get("impuestos_desglosados", []):
            FacturaImpuesto.objects.create(
                factura=factura,
                tipo_impuesto=imp_dto.get("tipo_impuesto"),
                porcentaje=Decimal(str(imp_dto.get("porcentaje") or 0)),
                base_imponible=Decimal(str(imp_dto.get("base_imponible") or 0)),
                valor_impuesto=Decimal(str(imp_dto.get("valor_impuesto") or 0)),
            )

        # v3.7.1: Persistir retenciones en Contabilidad.Retencion (Pull Model)
        from apps.contabilidad.services.retenciones_service import RetencionesService

        for tipo_retencion, clave in [
            ("RETEFUENTE", "retefuente"),
            ("RETEICA", "reteica"),
            ("RETEIVA", "reteiva"),
        ]:
            monto_raw = totales.get(clave) or dto.get(clave, 0)
            monto = Decimal(str(monto_raw)) if monto_raw else Decimal("0")
            if monto > Decimal("0"):
                RetencionesService.crear_retencion(
                    tipo=tipo_retencion,
                    monto=monto,
                    # Base y tarifa tal como las trae el XML (TaxableAmount / Percent)
                    base=Decimal(str(totales.get(f"{clave}_base") or 0)),
                    porcentaje=Decimal(str(totales.get(f"{clave}_porcentaje") or 0)),
                    documento_origen_app="facturas",
                    documento_origen_modelo="Factura",
                    documento_origen_id=factura.id,
                    # VENTA: la retiene el cliente; COMPRA: la practica la empresa al proveedor.
                    naturaleza=factura.naturaleza,
                )

        # # WARNING: SINTEL v2.62: Persistencia delegada de Nota de Crédito
        if tipo == Factura.TipoFactura.NC:
            referencia_dto = dto.get("referencia", {})
            ref_cufe = referencia_dto.get("cufe") or dto.get("ref_factura_cufe")
            factura_original = factura_original_para_nc

            nota = NotaCredito.objects.create(
                factura=factura_original,
                numero=numero,
                cude=cufe or None,  # F26-006: ver nota en "cufe" de Factura mas arriba
                fecha_emision=fecha_emision,
                moneda=totales.get("moneda") or dto.get("moneda", "COP"),
                subtotal=Decimal(str(totales.get("subtotal") or dto.get("subtotal") or 0)),
                impuestos=Decimal(str(totales.get("impuestos") or dto.get("impuestos") or 0)),
                total=Decimal(str(totales.get("total") or dto.get("total") or 0)),
                motivo=dto.get("motivo")
                or referencia_dto.get("motivo")
                or "Anulación/Ajuste de factura",
                ref_factura_numero=factura_original.numero,
                ref_factura_cufe=factura_original.cufe,
                retefuente=Decimal(str(totales.get("retefuente") or 0)),
                reteica=Decimal(str(totales.get("reteica") or 0)),
                reteiva=Decimal(str(totales.get("reteiva") or 0)),
                xml_content=xml_text or "",
            )
            logger.info(
                f"[facturas:nc] Nota de Crédito {factura.numero} persistida y vinculada a referencia {ref_cufe}"
            )
            if FacturaBusinessService.anular_factura_si_la_nota_cubre_el_total(nota):
                logger.info(
                    f"[facturas:nc] Factura {factura_original.numero} anulada por la nota {numero}"
                )

            # v3.27: Items de la NC (CreditNoteLine, ya parseados por el pipeline
            # universal en dto["items"] -- mismo shape que los items de Factura)
            # + disparo real de ENTRADA_DEVOLUCION (Pull hacia Contabilidad se
            # resuelve solo via ExtractorInventario, F22, sin cambios).
            for idx, item in enumerate(dto.get("items", []), start=1):
                cantidad = Decimal(str(item.get("cantidad") or "0"))
                if cantidad <= 0:
                    continue
                valor_unitario = Decimal(str(item.get("valor_unitario") or "0"))
                porcentaje_iva = Decimal(str(item.get("porcentaje_iva") or "0"))
                subtotal_item = Decimal(str(item.get("subtotal") or (cantidad * valor_unitario)))
                total_item = Decimal(str(item.get("total") or subtotal_item))
                valor_iva = total_item - subtotal_item

                item_inventario_uuid = None
                item_inventario_tipo = None
                item_inventario_codigo = None
                codigo_item = (item.get("codigo") or "").strip()
                if codigo_item:
                    from apps.inventario.models import Producto

                    producto_resuelto = (
                        Producto.objects.filter(
                            codigo=codigo_item,
                            activo=True,
                        )
                        .only("id", "uuid")
                        .first()
                    )
                    if producto_resuelto:
                        item_inventario_uuid = producto_resuelto.uuid
                        item_inventario_tipo = ItemNotaCredito.TipoItemInventario.PRODUCTO
                        item_inventario_codigo = codigo_item

                ItemNotaCredito.objects.create(
                    nota_credito=nota,
                    linea_id=item.get("linea_id") or "",
                    codigo=codigo_item,
                    descripcion=item.get("descripcion") or "",
                    item_inventario_uuid=item_inventario_uuid,
                    item_inventario_tipo=item_inventario_tipo,
                    item_inventario_codigo=item_inventario_codigo,
                    cantidad=cantidad,
                    unidad_medida=item.get("unidad_medida") or "UND",
                    valor_unitario=valor_unitario,
                    porcentaje_iva=porcentaje_iva,
                    valor_iva=valor_iva,
                    subtotal=subtotal_item,
                    total=total_item,
                    orden=idx,
                )

            FacturaBusinessService._generar_entrada_devolucion(
                nota=nota,
                sede_id=factura_original.sede_id,
            )

            return {
                "id": nota.id,
                "uuid": str(nota.uuid),
                "numero": nota.numero,
                "cude": nota.cude,
                "created": True,
                "message": "Nota credito creada exitosamente.",
            }, 201

        # Crear items
        for item in dto.get("items", []):
            ItemFactura.objects.create(
                factura=factura,
                linea_id=item.get("linea_id", ""),
                codigo=item.get("codigo", ""),
                descripcion=item.get("descripcion", ""),
                cantidad=item.get("cantidad", 1),
                unidad_medida=item.get("unidad_medida", "UND"),
                valor_unitario=item.get("valor_unitario", 0),
                porcentaje_iva=item.get("porcentaje_iva", 0),
                valor_iva=item.get("valor_iva"),
                codigo_exencion_iva=item.get("codigo_exencion_iva", ""),
                porcentaje_retefuente=item.get("porcentaje_retefuente", 0),
                valor_retefuente=item.get("valor_retefuente", 0),
                porcentaje_reteiva=item.get("porcentaje_reteiva", 0),
                valor_reteiva=item.get("valor_reteiva", 0),
                porcentaje_reteica=item.get("porcentaje_reteica", 0),
                valor_reteica=item.get("valor_reteica", 0),
                subtotal=item.get("subtotal", 0),
                total=item.get("total", 0),
                es_servicio=item.get("es_servicio", False),
                orden=item.get("orden", 1),
            )

        # Modalidad del IVA otra vez con los items ya guardados (sin XML, la proporcion los necesita)
        from apps.facturas.services.modalidad_iva_service import ModalidadIvaService

        ModalidadIvaService.clasificar_sin_bloquear(
            factura, ubl_xml=anexos_data.get("ubl_xml") or None
        )

        return {
            "id": factura.id,
            "uuid": str(factura.uuid),
            "numero": factura.numero,
            "naturaleza": factura.naturaleza,
            "cufe": factura.cufe,
            "created": True,
            "message": "Factura creada exitosamente.",
        }, 201

    # ------------------------------------------------------------------
    # v3.27: entrada de inventario real por devolucion (Nota Credito)
    # ------------------------------------------------------------------

    @staticmethod
    def _generar_entrada_devolucion(nota: NotaCredito, sede_id: int | None) -> None:
        """
        Genera MovimientoInventario(ENTRADA_DEVOLUCION) por cada ItemNotaCredito
        con producto real resuelto (item_inventario_uuid no nulo). Reutiliza
        KardexService.registrar_movimiento() -- no se crea un servicio de
        inventario nuevo. Costo desde Producto.costo_promedio (mismo criterio
        que SALIDA_VENTA, nunca precio_unitario/valor_unitario del documento).
        Idempotente via el mismo UniqueConstraint que ya usa MovimientoInventario
        (documento_origen = ItemNotaCredito, mismo criterio de granularidad que
        ItemVenta/RecepcionCompraItem). Items sin producto resoluble (servicios,
        o codigo sin match en el catalogo) se omiten sin bloquear la NC -- mismo
        patron de omision elegante que RecepcionCompraBusinessService.confirmar_recepcion().
        """
        from apps.inventario.models import MovimientoInventario, Producto
        from apps.inventario.services.business_service import KardexService

        items_con_producto = nota.items.filter(item_inventario_uuid__isnull=False).only(
            "id", "cantidad", "item_inventario_uuid"
        )
        for item in items_con_producto:
            producto = (
                Producto.objects.filter(
                    uuid=item.item_inventario_uuid,
                    activo=True,
                )
                .only("id", "costo_promedio")
                .first()
            )
            if producto is None:
                logger.info(
                    "[FacturaBS] ItemNotaCredito id=%s referencia producto uuid=%s ya no "
                    "resoluble -- se omite ENTRADA_DEVOLUCION.",
                    item.id,
                    item.item_inventario_uuid,
                )
                continue
            KardexService.registrar_movimiento(
                producto_id=producto.id,
                tipo=MovimientoInventario.TipoMovimiento.ENTRADA_DEVOLUCION,
                cantidad=item.cantidad,
                costo_unitario=producto.costo_promedio,
                origen_referencia=f"NC {nota.numero}",
                sede_id=sede_id,
                documento_origen_app="facturas",
                documento_origen_modelo="ItemNotaCredito",
                documento_origen_id=item.id,
            )

    # LOOP 15 (PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN...): un listado/
    # manifiesto DIAN NUNCA debe tratarse como XML UBL -- ver guard al inicio
    # de importar_documento().
    _EXTENSIONES_LISTADO_DIAN = (".csv", ".xls", ".xlsx")

    @staticmethod
    def importar_documento(
        file_bytes, filename="ubl.xml", preview=False, async_mode=False, **kwargs
    ):
        """
        Inicia el proceso de importacion de un documento XML/PDF.

        Flujo:
        1. Delega parseo a ingest_document (pipeline universal).
        2. Si preview=True, retorna DTO sin persistir.
        3. Si preview=False, persiste via guardar_desde_dto.

        NO soporta CSV/XLS/XLSX (listados DIAN) -- esos son manifiestos de
        multiples filas, no un XML UBL individual; intentar procesarlos aqui
        decodificaria el binario del archivo como si fuera texto XML y lo
        guardaria en FacturaAnexos.ubl_xml (bug real H5 del plan de
        importacion de listados, seccion 0.2 "Prohibido"). Use en su lugar
        los endpoints dedicados import-list/preview|validate|commit
        (FacturaImportListMixin / FacturaImportBusinessService).
        """
        lower_name = (filename or "").lower()
        if lower_name.endswith(FacturaBusinessService._EXTENSIONES_LISTADO_DIAN):
            return {
                "error": "use_import_list_endpoint",
                "message": (
                    "Los archivos CSV/XLS/XLSX son listados DIAN (manifiestos de varias "
                    "filas), no XML UBL -- no se procesan aqui. Use "
                    "POST /api/v1/facturas/import-list/preview/ (y luego /validate/ y "
                    "/commit/) para importarlos correctamente."
                ),
            }, 415

        if HAS_DOCUMENT_INGEST and getattr(settings, "FEATURE_DOCUMENT_PIPELINE", False):
            try:
                result, code = ingest_document(
                    content=file_bytes,
                    filename=filename,
                    preview=preview,
                    async_mode=async_mode,
                )
            except Exception as e:
                logger.exception("[FacturaBS] ingest_document fallo con excepcion no controlada")
                return {"error": "parse_error", "message": str(e)}, 422

            # Si el parseo fallo o es preview, retornar tal cual. Un rechazo por la FECHA DE EMISION deja el
            # XML en la bandeja de revision manual (nunca se inventa la fecha).
            if code >= 400 and not preview:
                FacturaBusinessService._derivar_a_revision_manual(
                    result, file_bytes, filename, origen="CARGA"
                )
            if code >= 400 or preview:
                return result, code

            # Persistir el DTO parseado
            dto = result.get("dto", {})
            if not dto:
                return {
                    "error": "empty_dto",
                    "message": "El pipeline no produjo un DTO valido.",
                }, 422

            xml_text = (
                file_bytes.decode("utf-8", errors="ignore")
                if isinstance(file_bytes, bytes)
                else str(file_bytes)
            )
            return FacturaBusinessService.guardar_desde_dto(
                dto,
                xml_text=xml_text,
                file_bytes=file_bytes,
            )

        # DEF-002 (CHECKLIST_PRUEBAS_INTEGRALES_v2.95.md / memoria.md 2026-11-06): el fallback
        # legacy que vivia aqui (apps/facturas/utils/ubl_parser.py::parse_ubl_to_dict) se retiro
        # -- dormido en los 3 entornos reales (dev/test/Docker, FEATURE_DOCUMENT_PIPELINE=True sin
        # override en ninguno), sin test que dependiera de el, y 0/40 equivalente al pipeline
        # primario incluso despues de corregir su crash (DEF-001). Si el pipeline primario esta
        # apagado, el error ahora es honesto en vez de intentar un segundo parser roto.
        return {
            "error": "document_pipeline_disabled",
            "message": (
                "El pipeline de importacion de documentos esta deshabilitado "
                "(FEATURE_DOCUMENT_PIPELINE/HAS_DOCUMENT_INGEST). No hay una via alterna "
                "para procesar este XML."
            ),
        }, 503

    @staticmethod
    def materializar_desde_result(result):
        """
        Confirma la creación de una factura desde un resultado de preview.
        """
        dto = result.get("dto")
        if not dto:
            return {"error": "invalid_result", "message": "Resultado de pipeline inválido."}, 400

        return FacturaBusinessService.guardar_desde_dto(dto)

    @staticmethod
    def resumen():
        """Retorna el resumen financiero (vía Selectors)."""
        from apps.facturas.services.selectors import FacturaSelectors

        return FacturaSelectors.get_summary()

    @staticmethod
    def obtener_xml(factura, tipo="ubl"):
        """Retorna el XML de un anexo (vía Selectors)."""
        from apps.facturas.services.selectors import FacturaSelectors

        return FacturaSelectors.obtener_anexo_xml(factura, tipo)

    @staticmethod
    def actualizar_factura_limitado(
        factura: Factura,
        data: dict[str, Any],
        sede_ids=None,
    ) -> Factura:
        """
        Actualizacion parcial segura de factura (Limited Edit).

        - Rechaza con 400 cualquier campo XML inmutable.
        - Sanitiza "" a None para fechas y UUID.
        - Usa MANUAL_EDITABLE_FIELDS (SSoT en models.py).

        `sede_ids` (opcional) se conserva para el futuro alcance por sede
        (Fase 6); hoy nadie lo pasa y no restringe nada.
        """
        from rest_framework.exceptions import ValidationError

        # REM P0-02 (docs/remediation/REM-P0-02.md): PeriodoContable.__doc__
        # afirma "Bloquea edicion/anulacion de Facturas y Gastos en periodos
        # cerrados", pero verificar_periodo_cerrado() nunca se invocaba desde
        # aqui -- una factura podia editarse libremente con fecha dentro de
        # un periodo ya cerrado, descuadrando reportes ya emitidos.
        from apps.contabilidad.services.selectors import verificar_periodo_cerrado

        cerrado, periodo_nombre = verificar_periodo_cerrado(factura.fecha_emision)
        if cerrado:
            raise ValidationError(
                {
                    "detail": (
                        f"No se puede editar esta factura: su fecha de emision "
                        f"({factura.fecha_emision}) pertenece al periodo contable "
                        f"'{periodo_nombre}', que ya esta CERRADO."
                    )
                }
            )

        # Rechazar campos XML inmutables con 400 explicito
        attempted_xml = XML_IMMUTABLE_FIELDS & set(data.keys())
        if attempted_xml:
            raise ValidationError(
                {
                    field: f"Campo inmutable: '{field}' proviene del XML y no puede modificarse."
                    for field in attempted_xml
                }
            )

        update_data = {}

        for field in MANUAL_EDITABLE_FIELDS:
            if field not in data:
                continue
            val = data[field]

            # Sanitizar "" -> None para fechas y UUID
            if val == "":
                val = None

            # Validacion de cotizacion + auto-sync snapshot (v3.10.1)
            if field == "cotizacion_uuid" and val:
                from apps.facturas.services.selectors import CotizacionBridge

                if not CotizacionBridge.exists_by_uuid(val, sede_ids=sede_ids):
                    raise ValidationError({"cotizacion_uuid": "La cotización no existe."})
                # Auto-sync snapshot: obtener numero y guardarlo
                cot = CotizacionBridge.obtener_cotizacion_por_uuid(val, sede_ids=sede_ids)
                if cot:
                    update_data["cotizacion_numero"] = cot.get("numero_cotizacion")
            elif field == "cotizacion_uuid" and not val:
                # Desvincular: limpiar snapshot también
                update_data["cotizacion_numero"] = None

            # [OSF Fase F11] `sede` deja de ser meramente informativa: se
            # vuelve editable via el unico camino de escritura realmente
            # alcanzable hoy (Limited Edit) - antes de esta fase el DSV de
            # alcance ya existia en FacturaDetailSerializer.validate() (F8)
            # pero era codigo muerto (ese serializer nunca se usa para
            # escritura aqui, ver auditoria de F8). Resuelve UUID o PK
            # (mismo patron que UUIDOrPKRelatedField).
            elif field == "municipio_prestacion":
                val = str(val).strip() if val else ""
                if val and not (len(val) == 5 and val.isdigit()):
                    raise ValidationError(
                        {
                            "municipio_prestacion": "Codigo DANE del municipio: 5 digitos (p. ej. 25175 Chia)."
                        }
                    )

            elif field == "sede":
                if val:
                    from apps.empresa.models import Sede

                    data_str = str(val)
                    sede_obj = (
                        Sede.objects.filter(id=val).first()
                        if data_str.isdigit()
                        else Sede.objects.filter(uuid=val).first()
                    )
                    if sede_obj is None:
                        raise ValidationError({"sede": "La sede no existe."})
                    if sede_ids is not None and sede_obj.id not in sede_ids:
                        raise ValidationError(
                            {
                                "sede": "No tiene permiso para asignar esta sede "
                                "(fuera de su alcance organizacional)."
                            }
                        )
                    val = sede_obj
                else:
                    val = None

            update_data[field] = val

        if not update_data:
            return factura

        # Plan de Cartera (2026-11-11): el estado y la fecha de pago de una factura de VENTA solo
        # los escribe Cartera (registrar pago / reversar). Reenviar el valor actual no es un cambio.
        if factura.naturaleza == Factura.Naturaleza.VENTA:
            cambios = {
                campo: (
                    "El pago de una factura de venta se gestiona en Cartera "
                    "(registrar pago o reversar), no se edita aqui."
                )
                for campo in ("estado_pago", "fecha_pago")
                if campo in update_data
                and str(update_data[campo] or "") != str(getattr(factura, campo) or "")
            }
            if cambios:
                raise ValidationError(cambios)

        # Valores fuera del catalogo de opciones (estado_pago="INVENTADO") se guardaban tal cual:
        # el modelo no hace full_clean al actualizar por este camino.
        for campo, valor in update_data.items():
            opciones = Factura._meta.get_field(campo).choices if campo != "sede" else None
            if opciones and valor not in (None, "") and valor not in {k for k, _ in opciones}:
                raise ValidationError(
                    {
                        campo: f"Valor no valido: '{valor}'. Opciones: "
                        f"{', '.join(str(k) for k, _ in opciones)}."
                    }
                )

        # Validaciones de Gestion Manual (integracion Facturas<->Ventas):
        # se evaluan sobre el estado FINAL resultante (lo ya persistido +
        # lo que llega en este PATCH), no solo los campos de este request
        # -- evita que un PATCH que solo manda fecha_pago se salte la
        # consistencia con un estado_pago ya guardado antes, y viceversa.
        # Gobernanza: las reglas de pago son las de la copia de la factura (o las de siempre si es
        # anterior a las plantillas).
        GobernanzaFactura.validar_pago(
            GobernanzaFactura.reglas_de(factura), factura, update_data, set(data)
        )

        # Fase 3 de PLAN_SSOT_PAGOS_FACTURACION.md: este PATCH directo a estado_pago sigue
        # existiendo tal cual para NO_PAGADA/PAGO_PARCIAL (lo usan ademas otros callers reales,
        # ver VentaBusinessService.actualizar_gestion_pago() -- gestion de pago manual desde
        # Ventas, con su propia suite que exige poder marcar PAGO_PARCIAL como simple etiqueta;
        # no se reabre esa decision aqui). Solo PAGADA con saldo pendiente cambia: se traduce a
        # FacturaBusinessService.registrar_abono() (el mismo camino real de 'Pagar completamente'
        # /el boton nuevo), que ademas de estado_pago actualiza valor_pagado y sincroniza
        # CxP/Cartera -- antes (Fase 1/2) esto dejaba valor_pagado en 0 pese a decir PAGADA. Si
        # ya no hay saldo (ya estaba PAGADA, o PATCH idempotente) no se toca nada extra: evita
        # volver a pasar por aqui con monto 0.
        estado_pago_pedido = update_data.get("estado_pago")
        registrar_pago_completo = (
            estado_pago_pedido == Factura.EstadoPago.PAGADA and factura.saldo > Decimal("0.00")
        )
        if registrar_pago_completo:
            update_data.pop("estado_pago")

        # Nota (reestructuracion arquitectonica facturas=document store): se
        # retiro la validacion de estado_pago vs conciliacion bancaria
        # (v3.11.0, dependia 100% de Factura.total_pagado_bancos/
        # saldo_pendiente -> BancosBridge). Facturas ya no bloquea una
        # edicion de estado_pago basandose en datos de Bancos -- estado_pago
        # vuelve a ser un campo manual simple (MANUAL_EDITABLE_FIELDS), sin
        # tests que dependieran de este bloque (grep repo-wide, 0
        # resultados). El acoplamiento Bancos<->Facturas de fondo
        # (total_pagado_bancos/saldo_pendiente/BancosBridge en si) sigue
        # como deuda documentada, no se toco.
        factura = FacturaCRUDService.actualizar(factura, update_data) if update_data else factura
        if registrar_pago_completo:
            factura = FacturaBusinessService.registrar_abono(
                factura, factura.saldo, "Marcada pagada desde la edicion de la factura"
            )
        return factura


class FacturaInterAppAPI:
    """
    [v3.10.0] ABIERTO PARA APPS DE NEGOCIO.

    Contrato de acceso de lectura para otras apps.
    Usada por: Contabilidad, Proyectos, Gastos, Empleados, Proveedores, etc.

    Reglas:
    - LECTURA: todas las facturas.
    - ESCRITURA: usar FacturaBusinessService.
    - Llamadas desde servicios internos SOLO — no exponible como API HTTP
    """

    @staticmethod
    def list_all(search: str | None = None, order_by: str = "-fecha_emision"):
        """
        [ABIERTO] QuerySet de TODAS las facturas.
        Llamable desde apps de negocio para integracion.

        Params:
          search: filtro por numero/cufe/receptor/emisor
          order_by: campo de ordenamiento (default -fecha_emision)

        Returns:
          Django QuerySet — compatible con iteracion, agregacion, etc.
        """
        from apps.facturas.services.selectors import FacturaSelectors

        qs = FacturaSelectors.qs_list(search=search)
        if order_by:
            qs = qs.order_by(order_by)
        return qs

    @staticmethod
    def get_by_id(factura_id: int | None = None, factura_uuid: str | None = None):
        """
        [ABIERTO] Obtiene una factura por id o uuid.
        Llamable desde apps de negocio.
        """
        try:
            if factura_uuid:
                return Factura.objects.get(uuid=factura_uuid)
            elif factura_id:
                return Factura.objects.get(id=factura_id)
        except Factura.DoesNotExist:
            return None
        return None

    @staticmethod
    def summary_all() -> dict:
        """
        [ABIERTO] Resumen financiero consolidado.
        """
        from apps.facturas.services.selectors import FacturaSelectors

        return FacturaSelectors.get_summary()

    @staticmethod
    def get_by_cufe(cufe: str):
        """[ABIERTO] Busca factura por CUFE."""
        try:
            return Factura.objects.get(cufe=cufe)
        except Factura.DoesNotExist:
            return None

    @staticmethod
    def get_by_numero(numero: str):
        """[ABIERTO] Busca factura por número."""
        try:
            return Factura.objects.get(numero=numero)
        except Factura.DoesNotExist:
            return None

    @staticmethod
    def resolve_cotizacion(
        factura_uuid: str | None = None, factura_id: int | None = None
    ) -> dict | None:
        """
        [ABIERTO] Resuelve Cotizacion vinculada a una Factura.
        Importa desde servicio Cotizaciones usando CotizacionBridge.

        Params:
          factura_uuid o factura_id: identifica la factura

        Returns:
          dict con datos de Cotizacion o None
        """
        factura = None
        if factura_uuid:
            factura = FacturaInterAppAPI.get_by_id(factura_uuid=factura_uuid)
        elif factura_id:
            factura = FacturaInterAppAPI.get_by_id(factura_id=factura_id)

        if not factura or not factura.cotizacion_uuid:
            return None

        from apps.facturas.services.selectors import CotizacionBridge

        return CotizacionBridge.obtener_cotizacion_por_uuid(
            cotizacion_uuid=str(factura.cotizacion_uuid),
        )

    # Nota (reestructuracion arquitectonica v4.0.0 F2): se removio
    # `recalcular_estado_pago_automatico()` (disparo cross-app desde Bancos
    # tras conciliar una transaccion, v3.11.0) -- dependia de
    # `total_pagado_bancos`/`saldo_pendiente`, tambien removidos de
    # `Factura`. `estado_pago` vuelve a ser un campo manual simple; Bancos
    # ya no lo modifica. El unico call site (`bancos/services/crud_service.py
    # ::conciliar_transaccion()`) se actualizo en la misma pasada para dejar
    # de invocarlo.

    @staticmethod
    def contrato_fiscal(factura) -> dict:
        """
        Fase 1 de PLAN_ACCION_AUDITORIA_FACTURAS.md: contrato fiscal normalizado de una
        Factura, independiente de su canal de origen (XML, mail digester, carga manual).
        Ver CONTRATO_DATOS_FISCALES.md para el mapeo completo campo -> fuente -> disponibilidad.

        Regla del propio plan ("no inventar nombres... documentar NO VERIFICADO"): cada campo
        que el contrato ilustrativo del plan pide pero el sistema NO calcula hoy (descuentos y
        cargos de cabecera, los componentes A/I/U de AIU por separado, y la taxonomia completa
        de clasificacion fiscal -- EXENTA/EXCLUIDA/NO_GRAVADA/MIXTA, que requieren el Motor de
        Clasificacion de la Fase 2, todavia no construido) se devuelve en `None` + una entrada en
        `no_disponible` con el motivo exacto -- nunca un 0 ni un valor inventado que parezca dato
        real. `clasificacion_fiscal` solo distingue hoy lo que el sistema puede determinar de
        verdad: IVA_AIU, IVA_NORMAL o SIN_CLASIFICACION (fallback honesto, no EXENTA/EXCLUIDA/
        NO_GRAVADA porque no hay evidencia verificada de que el sistema los distinga).
        """
        from apps.facturas.services.aiu import analisis_iva

        analisis = analisis_iva(factura)
        # La modalidad guardada (evidencia del XML o confirmacion soportada, 2026-11-18) manda sobre
        # la proporcion IVA/subtotal; REVISAR no se presenta como AIU (sin certeza no se asume).
        es_aiu = factura.modalidad_iva == Factura.ModalidadIva.AIU

        if es_aiu:
            clasificacion_fiscal = "IVA_AIU"
        elif factura.impuestos and factura.impuestos > 0:
            clasificacion_fiscal = "IVA_NORMAL"
        else:
            clasificacion_fiscal = "SIN_CLASIFICACION"

        iva_row = (
            factura.impuestos_desglosados.filter(tipo_impuesto="IVA")
            .values("porcentaje", "base_imponible", "valor_impuesto")
            .first()
        )

        tiene_nota_credito = hasattr(factura, "nota_credito")
        tiene_anexos_xml = hasattr(factura, "anexos") and bool(
            getattr(factura.anexos, "ubl_xml", None)
        )

        no_disponible = [
            "totales.descuentos: el sistema no extrae AllowanceCharge del XML UBL en ningun "
            "parser -- ver docstring de apps/facturas/services/aiu.py (gotcha FV318, "
            "2026-11-03)",
            "totales.cargos: no modelado (no existe ningun campo ni parseo de cargos "
            "adicionales de cabecera)",
        ]
        if es_aiu:
            no_disponible.append(
                "aiu.administracion/imprevistos/utilidad: no se guardan por separado -- solo "
                "se calcula la base gravable total y la tarifa (apps/facturas/services/aiu.py)"
            )
        if clasificacion_fiscal == "SIN_CLASIFICACION":
            no_disponible.append(
                "clasificacion_fiscal: el sistema hoy solo distingue IVA_AIU/IVA_NORMAL -- "
                "EXENTA/EXCLUIDA/NO_GRAVADA/MIXTA son la Fase 2 (Motor de Clasificacion) del "
                "plan, todavia no construida"
            )

        return {
            "factura_uuid": str(factura.uuid),
            "numero": factura.numero,
            "tipo_documento": factura.tipo,
            "sentido": factura.naturaleza,
            "clasificacion_fiscal": clasificacion_fiscal,
            "estado_documento_dian": factura.estado,
            "estado_pago": factura.estado_pago,
            "totales": {
                "subtotal": factura.subtotal,
                "descuentos": None,
                "cargos": None,
                "base_gravable": (factura.aiu_base_gravable or analisis["base_gravable"])
                if es_aiu
                else factura.subtotal,
                "iva_normal": (iva_row["valor_impuesto"] if (iva_row and not es_aiu) else None),
                "iva_aiu": factura.impuestos if es_aiu else None,
                "retenciones": {
                    "retefuente": factura.total_retencion_fuente,
                    "reteiva": factura.total_reteiva,
                    "reteica": factura.total_reteica,
                },
                "total_documento": factura.total,
            },
            "aiu": (
                {
                    "tarifa": analisis["tarifa"],
                    "base_gravable": factura.aiu_base_gravable or analisis["base_gravable"],
                    "porcentaje_gravado": analisis["porcentaje_gravado"],
                    "administracion": None,
                    "imprevistos": None,
                    "utilidad": None,
                }
                if es_aiu
                else None
            ),
            "nota_credito_uuid": (str(factura.nota_credito.uuid) if tiene_nota_credito else None),
            "trazabilidad": {
                "xml_original_disponible": tiene_anexos_xml,
                "cufe": factura.cufe,
                "estado_validacion": None,  # Fase 4 (Motor de Validacion), no construida aun
            },
            "no_disponible": no_disponible,
        }


class FacturaService:
    """
    Facade de alto nivel para integraciones externas (Celery, management commands).
    No usar desde ViewSets — usar FacturaBusinessService directamente.
    """

    @staticmethod
    def crear_desde_xml(xml_content, usuario_id):
        """
        Procesamiento de factura XML UBL 2.1 desde Celery Task o integracion externa.
        """
        return FacturaBusinessService.importar_documento(xml_content, usuario_id=usuario_id)
