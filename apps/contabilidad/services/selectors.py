"""
Selectors para la app contabilidad (v3.5).

[ARCHITECTURE v3.5]
- Centralización de todas las consultas GET optimizadas.
- Definición de LIST_FIELDS y DETAIL_FIELDS para alineación con Serializers.
- Zero Waste: Uso estricto de only(), select_related() y prefetch_related().
"""

from datetime import date
from decimal import Decimal
from typing import Any

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Exists, Max, OuterRef, Q, Sum

from apps.contabilidad.cierre import sin_cierre
from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
    PlantillaContable,
    Retencion,
    TipoComprobante,
)
from apps.contabilidad.services.conciliaciones_service import nit_base
from apps.core.ejercicios import aplicar_ejercicio

# ============================================================================
# FIELD SETS (SSoT para Serializers)
# ============================================================================

CUENTA_LIST_FIELDS = (
    "id",
    "uuid",
    "codigo",
    "nombre",
    "tipo",
    "activa",
    "created_at",
)

CUENTA_DETAIL_FIELDS = (
    "id",
    "uuid",
    "codigo",
    "nombre",
    "tipo",
    "descripcion",
    "cuenta_padre",
    "activa",
    "nivel",
    "exige_tercero",
    "created_at",
)

ASIENTO_LIST_FIELDS = (
    "id",
    "uuid",
    "numero",
    "fecha",
    "descripcion",
    "estado",
    "total_debe",
    "total_haber",
    "created_at",
)

ASIENTO_DETAIL_FIELDS = (
    "id",
    "uuid",
    "numero",
    "fecha",
    "descripcion",
    "estado",
    "total_debe",
    "total_haber",
    "tipo_comprobante",
    "numero_comprobante",
    "aprobado_por",
    "fecha_aprobacion",
    "created_at",
    "updated_at",
)

# Lo que el detalle muestra ademas, siempre de solo lectura.
ASIENTO_TRAZA_FIELDS = (
    "creado_por",
    "documento_origen_id",
)

PERIODO_LIST_FIELDS = (
    "id",
    "uuid",
    "periodo",
    "fecha_inicio",
    "fecha_fin",
    "estado",
    "fecha_cierre",
    "created_at",
)

PERIODO_DETAIL_FIELDS = (
    "id",
    "uuid",
    "periodo",
    "fecha_inicio",
    "fecha_fin",
    "estado",
    "fecha_cierre",
    "cerrado_por",
    "observaciones",
    "created_at",
    "updated_at",
)

CATALOGO_LIST_FIELDS = (
    "id",
    "codigo",
    "nombre",
    "nivel",
    "naturaleza",
    "activa",
)

TIPO_COMPROBANTE_LIST_FIELDS = (
    "id",
    "uuid",
    "codigo",
    "nombre",
    "prefijo",
    "activa",
)

TIPO_COMPROBANTE_DETAIL_FIELDS = (
    "id",
    "uuid",
    "codigo",
    "nombre",
    "prefijo",
    "consecutivo_actual",
    "activa",
    "created_at",
)

PLANTILLA_LIST_FIELDS = (
    "id",
    "uuid",
    "nombre",
    "tipo_transaccion",
    "clase",
    "activo",
    "created_at",
)

PLANTILLA_DETAIL_FIELDS = (
    "id",
    "uuid",
    "nombre",
    "tipo_transaccion",
    "clase",
    "activo",
    "cuenta_debe_codigo",
    "cuenta_credito_codigo",
    "created_at",
    "updated_at",
)

MOVIMIENTO_LIST_FIELDS = (
    "id",
    "cuenta",
    "debe",
    "haber",
    "descripcion",
    "orden",
)

MOVIMIENTO_DETAIL_FIELDS = (
    "id",
    "asiento",
    "cuenta",
    "tipo_tercero",
    "tercero_id",
    "tercero_nit",
    "tercero_razon_social",
    "debe",
    "haber",
    "descripcion",
    "base_iva",
    "iva_generado",
    "iva_descontable",
    "retefuente",
    "reteica",
    "orden",
)

# ============================================================================
# PREFIJOS PUC POR APP ORIGEN — SSoT para filtrado contextual de cuentas
# ============================================================================
# Mapea app_label → lista de prefijos de codigo PUC (startswith) relevantes.
# Usado en CuentaContableViewSet.get_queryset() cuando llega ?app_origen=X.
# Incluye tanto cuentas de nivel 6 como de nivel 4 para que el usuario
# pueda buscar por grupo (ej. "5135") y ver todas las auxiliares del grupo.
APP_ORIGEN_PREFIJOS: dict = {
    "facturas": [
        # Activo — Cartera clientes
        "130505",
        "130510",
        "1305",
        # Activo — Retenciones a favor
        "135515",
        "135517",
        "135518",
        "1355",
        # Ingresos operacionales
        "413505",
        "413510",
        "4135",
        # Devoluciones y descuentos en ventas
        "4175",
        "418",
        # IVA generado (240801) y descontable (240802): las que usan reglas y plantillas
        "240801",
        "240802",
        "240805",
        # Retenciones por pagar (aplicadas por el cliente)
        "236505",
        "236510",
        "236515",
        "236525",
        "236540",
        "2365",
        "236805",
        "2368",
    ],
    "clientes": [
        # Activo — Cartera clientes (Cuenta Control)
        "1305",
        "130505",
        # Ingresos por ventas (para vincular facturas a clientes)
        "4135",
        "413505",
        "413510",
        # Retenciones por cobrar (retefuente, reteica, reteiva)
        "1375",
    ],
    "gastos": [
        # Pasivo — Cuentas por pagar proveedores
        "233505",
        "233550",
        "233595",
        "2335",
        # Pasivo — Retenciones practicadas
        "236505",
        "236510",
        "236515",
        "236525",
        "236540",
        "2365",
        "236805",
        "2368",
        # Pasivo — IVA descontable
        "240802",
        "240810",
        # Gastos administrativos (grupos y auxiliares comunes)
        "510506",
        "511005",
        "511505",
        "512010",
        "513505",
        "513520",
        "513525",
        "513530",
        "513535",
        "514510",
        "514525",
        "519525",
        "519530",
        "5110",
        "5115",
        "5120",
        "5130",
        "5135",
        "5140",
        "5145",
        "5150",
        "5155",
        "5195",
        "5199",
        # Gastos generales (Clase 5 — Gastos)
        "51",
        # Costos de venta (si hay compra de inventario)
        "6",
    ],
    "empleados": [
        # Gastos de personal — Clase 5 nomina
        "5105",  # Sueldos y salarios
        "5110",  # Horas extras y recargos
        "5115",  # Comisiones
        "5120",  # Auxilios (transporte, alimentacion)
        "5125",  # Prestaciones sociales directas
        "5130",  # Aportes sobre nomina (EPS, AFP, ARL, parafiscales)
        "5140",  # Gastos de personal (bonificaciones)
        "510506",
        "510527",
        "510530",
        "510533",
        "510536",
        "510539",
        "510568",
        "510570",
        # Gastos generales de personal (prefijo genérico)
        "51",
        # Pasivo — Nomina por pagar (cuenta mas usada en PyMEs colombianas)
        "2335",  # Costos y gastos por pagar — nomina por pagar
        "233505",
        "233550",
        "233595",
        # Pasivo — Obligaciones laborales (clase 25 completa)
        "25",  # Cubre 2505 salarios, 2510 cesantias, 2515 intereses ces.,
        # 2520 prima, 2525 vacaciones, 2530 prestaciones extralegales,
        # 2540 pensiones, 2550 aportes EPS/AFP/ARL empleado
        # Pasivo — Retenciones de nomina
        "2370",  # Retenciones en la fuente (retefuente salarios)
        "2375",  # Cuotas sindicales
        "2380",  # Acreedores varios (prestamos empleados)
        # Pasivo — Seguridad social por pagar
        "2590",  # Otros pasivos laborales
    ],
    "inventario": [
        # Activo — Inventarios
        "143505",
        "143510",
        "1435",
        # Costos de ventas
        "613505",
        "613510",
        "6135",
        # Ingresos (contraparte de salida inventario)
        "413505",
        "413510",
        "4135",
        # Gastos de personal / depreciación
        "51",
        # Propiedades, Planta y Equipo (Activos Fijos)
        "15",
    ],
    "proveedores": [
        # Pasivo — Proveedores nacionales
        "2205",
        "220501",
        "220505",
        # Pasivo — Cuentas por pagar
        "2335",
        "233505",
        "233550",
        "233595",
        # Pasivo — Retenciones practicadas (retefuente, reteica, reteiva)
        "2365",
        "236505",
        "236510",
        "236515",
        "236525",
        "236540",
        "236805",
        "2368",
        # Pasivo — Anticipos recibidos de clientes
        "2805",
        "280505",
    ],
}


def filtrar_cuentas_por_app_origen(qs, app_origen: str):
    """
    Aplica filtro de prefijos PUC a un queryset de CuentaContable
    segun el app de origen del documento. Retorna el queryset filtrado
    si app_origen es reconocido, o el queryset original si no lo es.
    """
    prefijos = APP_ORIGEN_PREFIJOS.get(app_origen, [])
    if not prefijos:
        return qs
    q_filter = Q()
    for p in prefijos:
        q_filter |= Q(codigo__startswith=p)
    return qs.filter(q_filter)


# ============================================================================
# SELECTORS (QuerySets Optimizados)
# ============================================================================


class CuentaContableSelector:
    @staticmethod
    def get_qs_list():
        qs = CuentaContable.objects.only(*CUENTA_LIST_FIELDS)
        return qs

    @staticmethod
    def get_qs_detail():
        qs = CuentaContable.objects.select_related("cuenta_padre", "catalogo_referencia").only(
            *CUENTA_DETAIL_FIELDS, "catalogo_referencia"
        )
        return qs

    @staticmethod
    def get_by_uuid(uuid: Any) -> CuentaContable | None:
        return CuentaContable.objects.filter(uuid=uuid).first()

    @staticmethod
    def exists_by_uuid(uuid: Any) -> bool:
        if not uuid:
            return False
        return CuentaContable.objects.filter(uuid=uuid).exists()

    @staticmethod
    def get_label_by_uuid(uuid: Any) -> str:
        if not uuid:
            return ""
        try:
            cuenta = CuentaContable.objects.filter(uuid=uuid).only("codigo", "nombre").first()
            if cuenta:
                return f"{cuenta.codigo} - {cuenta.nombre}"
        except Exception:
            pass
        return ""

    @staticmethod
    def resolve_label_by_uuid(uuid: Any) -> tuple[str, str]:
        """Retorna tupla (codigo, nombre) para uso en DTOs de integracion."""
        if not uuid:
            return "", ""
        try:
            cuenta = CuentaContable.objects.filter(uuid=uuid).only("codigo", "nombre").first()
            if cuenta:
                return cuenta.codigo, cuenta.nombre
        except Exception:
            pass
        return "", ""


class AsientoContableSelector:
    @staticmethod
    def get_qs_list():
        qs = (
            aplicar_ejercicio(AsientoContable.objects.all(), "fecha")
            .only(*ASIENTO_LIST_FIELDS)
            .prefetch_related("movimientos")
        )
        return qs

    @staticmethod
    def get_qs_detail():
        qs = AsientoContable.objects.prefetch_related("movimientos", "movimientos__cuenta").only(
            *ASIENTO_DETAIL_FIELDS, *ASIENTO_TRAZA_FIELDS
        )
        return qs


class PeriodoContableSelector:
    @staticmethod
    def get_qs_list():
        qs = PeriodoContable.objects.select_related("cerrado_por").only(
            *PERIODO_LIST_FIELDS, "cerrado_por"
        )
        return qs

    @staticmethod
    def get_qs_detail():
        qs = (
            PeriodoContable.objects.select_related("cerrado_por__user")
            .only(*PERIODO_DETAIL_FIELDS, "cerrado_por")
            .prefetch_related("bitacora__usuario__user")
        )
        return qs


def qs_periodos_disponibles():
    """
    Retorna los periodos contables abiertos utilizables para contabilización.
    Optimizado (Zero-Waste).
    """
    return (
        PeriodoContable.objects.filter(estado="ABIERTO")
        .only("uuid", "periodo", "fecha_inicio", "fecha_fin")
        .order_by("-periodo")
    )


class TipoComprobanteSelector:
    @staticmethod
    def get_qs_list():
        qs = TipoComprobante.objects.only(*TIPO_COMPROBANTE_LIST_FIELDS)
        return qs

    @staticmethod
    def get_qs_detail():
        qs = TipoComprobante.objects.only(*TIPO_COMPROBANTE_DETAIL_FIELDS)
        return qs


# [LEGACY WRAPPER] Para compatibilidad con modulos que ya usan ContabilidadSelector
class ContabilidadSelector(CuentaContableSelector):
    """v3.5: Fachada de compatibilidad para CuentaContableSelector."""

    pass


def _get_por_uuid(qs, modelo, identifier: Any):
    """Lookup publico solo por uuid (nunca por PK). Un uuid inexistente o mal
    formado es `DoesNotExist` -> 404 via ServiceErrorMixin. El CRM aceptaba
    tambien el PK entero y respondia 500/422 cuando no encontraba el registro."""
    try:
        return qs.get(uuid=identifier)
    except DjangoValidationError, ValueError, TypeError:
        raise modelo.DoesNotExist(f"{modelo.__name__} no encontrado: {identifier}") from None


def get_asiento_by_identifier(identifier: Any) -> AsientoContable:
    return _get_por_uuid(AsientoContableSelector.get_qs_detail(), AsientoContable, identifier)


def descripcion_documento_origen(asiento) -> str | None:
    """El documento del que viene el asiento, en palabras, para llegar al origen del dato."""
    app, modelo, pk = (
        asiento.documento_origen_app,
        asiento.documento_origen_modelo,
        asiento.documento_origen_id,
    )
    if not (app and modelo and pk):
        return None
    try:
        clase = django_apps.get_model(app, modelo)
    except LookupError:
        # Origenes que no son un documento guardado (cierre anual).
        return f"{modelo} {pk}"
    nombre = str(clase._meta.verbose_name)
    documento = clase.objects.filter(pk=pk).first()
    if documento is None:
        return f"{nombre} n.º {pk}: ya no existe"
    return f"{nombre}: {documento}"


SIN_TERCERO = "-"
CLASES_DEUDORAS = "1567"
# Cuentas del activo que restan (provisiones, depreciacion, amortizacion, agotamiento): naturaleza credito.
ACTIVO_QUE_RESTA = ("1299", "1399", "1499", "1592", "1596", "1597", "1598", "1599", "1698", "1699")


def libro_auxiliar_selector(
    cuentas: list[str], fecha_inicio: date, fecha_fin: date, tercero: str | None = None
) -> dict[str, Any]:
    """
    Libro auxiliar (Decreto 2270 de 2019, anexo 6, art. 8): cada movimiento aprobado de las cuentas que empiezan
    por `cuentas`, con saldo anterior, saldo corrido y el asiento del que sale. Solo lectura.

    `tercero` es el documento (sin importar puntos ni digito de verificacion) o "-" para lo que no tiene tercero.
    El saldo sigue la naturaleza de la primera cuenta: debito en las clases 1, 5, 6 y 7; credito en las demas y
    en las cuentas que restan del activo.
    """
    cero = Decimal("0.00")
    en_cuentas = Q()
    for cuenta in cuentas:
        en_cuentas |= Q(cuenta_codigo__startswith=cuenta)
    base = MovimientoContable.objects.filter(
        en_cuentas, asiento__estado="APROBADO", asiento__fecha__lte=fecha_fin
    )
    if tercero == SIN_TERCERO:
        base = base.filter(Q(tercero_nit__isnull=True) | Q(tercero_nit=""))
    elif tercero:
        buscado = nit_base(tercero)
        escritos = base.exclude(tercero_nit=None).order_by().values_list("tercero_nit", flat=True)
        base = base.filter(
            tercero_nit__in=[n for n in escritos.distinct() if nit_base(n) == buscado]
        )

    deudora = cuentas[0][0] in CLASES_DEUDORAS and not cuentas[0].startswith(ACTIVO_QUE_RESTA)
    signo = 1 if deudora else -1
    antes = base.filter(asiento__fecha__lt=fecha_inicio).aggregate(d=Sum("debe"), h=Sum("haber"))
    # `cero +`: sin movimientos anteriores, el signo credito dejaria un "-0.00".
    saldo_anterior = saldo = cero + signo * ((antes["d"] or cero) - (antes["h"] or cero))

    lineas = list(
        base.filter(asiento__fecha__gte=fecha_inicio)
        .select_related("asiento")
        .order_by("asiento__fecha", "asiento_id", "orden", "id")
    )
    nombres = dict(
        CuentaContable.objects.filter(codigo__in={m.cuenta_codigo for m in lineas}).values_list(
            "codigo", "nombre"
        )
    )
    movimientos, total_debe, total_haber = [], cero, cero
    for linea in lineas:
        asiento = linea.asiento
        saldo += signo * (linea.debe - linea.haber)
        total_debe += linea.debe
        total_haber += linea.haber
        movimientos.append(
            {
                "fecha": asiento.fecha,
                "asiento_uuid": str(asiento.uuid),
                "asiento": asiento.numero,
                "comprobante": asiento.numero_comprobante or "",
                "cuenta": linea.cuenta_codigo,
                "cuenta_nombre": nombres.get(linea.cuenta_codigo, ""),
                "tercero_nit": linea.tercero_nit or "",
                "tercero": linea.tercero_razon_social or "",
                "descripcion": linea.descripcion or asiento.descripcion or "",
                "documento": asiento.documento_origen_numero or "",
                "debe": linea.debe,
                "haber": linea.haber,
                "saldo": saldo,
            }
        )
    return {
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
        "cuentas": ", ".join(cuentas),
        "tercero": tercero or "",
        "naturaleza": "DEBITO" if signo == 1 else "CREDITO",
        "saldo_anterior": saldo_anterior,
        "movimientos": movimientos,
        "total_debe": total_debe,
        "total_haber": total_haber,
        "saldo_final": saldo,
    }


def get_cuenta_by_identifier(identifier: Any) -> CuentaContable:
    return _get_por_uuid(CuentaContableSelector.get_qs_detail(), CuentaContable, identifier)


def get_periodo_by_identifier(identifier: Any) -> PeriodoContable:
    return _get_por_uuid(PeriodoContableSelector.get_qs_detail(), PeriodoContable, identifier)


def get_tipo_comprobante_by_identifier(identifier: Any) -> TipoComprobante:
    return _get_por_uuid(TipoComprobanteSelector.get_qs_detail(), TipoComprobante, identifier)


# ============================================================================
# PENDIENTES DE CONTABILIZAR (Flujo Manual On-Demand)
# ============================================================================

PENDIENTE_FACTURA_FIELDS = (
    "id",
    "numero",
    "fecha_emision",
    "emisor_nit",
    "emisor_razon_social",
    "receptor_nit",
    "receptor_razon_social",
    "subtotal",
    "impuestos",
    "total",
    "naturaleza",
    "estado",
    "modalidad_iva",
)

PENDIENTE_GASTO_FIELDS = (
    "id",
    "consecutivo",
    "prefijo_conservado",
    "fecha",
    "subtotal",
    "total",
    # retefuente/reteica eliminados en v3.7.1 — leer via @property total_retefuente/total_reteica
)

PENDIENTE_NOMINA_FIELDS = (
    "id",
    "periodo_mes",
    "fecha_pago",
    "neto_pagar",
    "anulado",
)


def qs_facturas_pendientes():
    """Facturas que el Pull contable contabilizara y aun no tienen AsientoContable asociado.

    Usa la misma regla que el extractor (`facturas_contabilizables`): solo aceptadas, sin las
    anuladas por nota credito, sin las de cero pesos y sin las anteriores al corte de saldos iniciales.
    """
    from apps.contabilidad.integracion.extractores.facturas import facturas_contabilizables

    ya_ids = AsientoContable.objects.filter(
        documento_origen_app="facturas",
        documento_origen_modelo="Factura",
        documento_origen_id__isnull=False,
    ).values_list("documento_origen_id", flat=True)
    return (
        facturas_contabilizables()
        .exclude(id__in=ya_ids)
        .only(*PENDIENTE_FACTURA_FIELDS)
        .order_by("-fecha_emision")
    )


def qs_gastos_pendientes():
    """DocumentosSoporte activos que aun no tienen AsientoContable asociado."""
    from apps.gastos.models import DocumentoSoporte

    ya_ids = AsientoContable.objects.filter(
        documento_origen_app="gastos",
        documento_origen_modelo="DocumentoSoporte",
        documento_origen_id__isnull=False,
    ).values_list("documento_origen_id", flat=True)
    return (
        DocumentoSoporte.objects.filter(anulado=False)
        .exclude(id__in=ya_ids)
        .select_related("proveedor", "resolucion_dian")
        .only(*PENDIENTE_GASTO_FIELDS, "proveedor", "resolucion_dian")
        .order_by("-fecha")
    )


def qs_nominas_pendientes():
    """Nominas que aun no tienen AsientoContable asociado."""
    from apps.empleados.models import Devengo

    ya_ids = AsientoContable.objects.filter(
        documento_origen_app="empleados",
        documento_origen_modelo="Devengo",
        documento_origen_id__isnull=False,
    ).values_list("documento_origen_id", flat=True)
    return (
        Devengo.objects.filter(anulado=False)
        .exclude(id__in=ya_ids)
        .select_related("empleado")
        .only(
            *PENDIENTE_NOMINA_FIELDS,
            "empleado__numero_documento",
            "empleado__primer_nombre",
            "empleado__primer_apellido",
        )
        .order_by("-fecha_pago")
    )


def qs_inventario_movimientos_recientes_pendientes():
    """
    Movimientos recientes de Inventario pendientes de contabilizar.

    Contrato v3.9.2: Contabilidad consume exclusivamente el agregado
    Inventario/Movimientos Recientes (`get_movimientos_timeline`). No consulta
    Producto, Servicio, ActivoFijo ni MovimientoInventario directamente.

    WARNING: [PERF-M2] `get_movimientos_timeline` traia TODO el historico del
    tenant (sin filtro de fecha) solo para diferenciar contra los IDs ya
    contabilizados en Python -- crecia linealmente con la antiguedad del tenant.
    Se acota a los ultimos ~2 anos (730 dias): un documento pendiente de
    contabilizar mas antiguo que eso indicaria un problema de proceso mayor que
    esta funcion no esta pensada para resolver. Si el equipo necesita revisar un
    backlog mas antiguo, debe hacerse con un comando dedicado (fuera de este
    chequeo periodico), no ampliando esta ventana.
    """
    from datetime import timedelta

    from django.utils import timezone

    from apps.inventario.services.selectors import get_movimientos_timeline

    desde = timezone.now() - timedelta(days=730)

    ya_ids_por_modelo = {}
    rows = (
        AsientoContable.objects.filter(
            documento_origen_app="inventario",
            documento_origen_modelo__in=["MovimientoInventario", "HistorialServicio"],
            documento_origen_id__isnull=False,
        )
        .only("documento_origen_modelo", "documento_origen_id")
        .values_list("documento_origen_modelo", "documento_origen_id")
    )
    for modelo, doc_id in rows:
        ya_ids_por_modelo.setdefault(modelo, set()).add(doc_id)

    pendientes = []
    for item in get_movimientos_timeline(desde=desde):
        modelo = item.get("modelo_origen")
        documento_id = item.get("documento_id")
        if not modelo or not documento_id:
            continue
        if documento_id in ya_ids_por_modelo.get(modelo, set()):
            continue
        pendientes.append(item)
    return pendientes


def get_documento_pendiente(app_label: str, modelo: str, documento_id: int):
    """
    Obtiene un documento especifico para el offcanvas de contabilizacion manual.
    Solo responde para apps origen instaladas (None en otro caso).
    """
    if app_label == "facturas" and modelo == "Factura":
        from apps.facturas.models import Factura

        return Factura.objects.filter(id=documento_id).only(*PENDIENTE_FACTURA_FIELDS).first()
    if app_label == "gastos" and modelo == "DocumentoSoporte":
        from apps.gastos.models import DocumentoSoporte

        return (
            DocumentoSoporte.objects.filter(id=documento_id)
            .select_related("proveedor", "resolucion_dian")
            .only(
                *PENDIENTE_GASTO_FIELDS,
                "proveedor__numero_documento",
                "proveedor__razon_social",
                "resolucion_dian__prefijo",
                "resolucion_dian__consecutivo",
                "prefijo_conservado",
            )
            .first()
        )
    if app_label == "empleados" and modelo == "Devengo":
        from apps.empleados.models import Devengo

        return (
            Devengo.objects.filter(id=documento_id, anulado=False)
            .select_related("empleado")
            .only(
                *PENDIENTE_NOMINA_FIELDS,
                "empleado__numero_documento",
                "empleado__primer_nombre",
                "empleado__primer_apellido",
                "auxilio_transporte",
                "otros_devengos",
                "salud_empleado",
                "pension_empleado",
                "prestamos",
                "descuentos_operativos",
            )
            .first()
        )
    if app_label == "inventario" and modelo in {"MovimientoInventario", "HistorialServicio"}:
        for item in qs_inventario_movimientos_recientes_pendientes():
            if item.get("modelo_origen") == modelo and item.get("documento_id") == documento_id:
                return item
    return None


# ============================================================================
# HELPER SELECTORS (Lógica de Lectura)
# ============================================================================


def verificar_periodo_cerrado(fecha: Any) -> tuple[bool, str | None]:
    """Verifica si una fecha pertenece a un periodo cerrado."""
    if hasattr(fecha, "date"):
        fecha = fecha.date()

    periodo = (
        PeriodoContable.objects.filter(
            estado="CERRADO", fecha_inicio__lte=fecha, fecha_fin__gte=fecha
        )
        .only("periodo")
        .first()
    )

    if periodo:
        return True, periodo.periodo
    return False, None


def get_tercero_movimiento(tipo_tercero: str, tercero_id: int) -> Any | None:
    """Obtiene el objeto del tercero segun tipo e ID. Solo CLIENTE y PROVEEDOR.
    EMPLEADO se resuelve unicamente via Devengo (Pull Model — boundary empleados)."""
    if not tipo_tercero or not tercero_id:
        return None

    try:
        if tipo_tercero == "CLIENTE":
            from apps.clientes.models import Cliente

            return (
                Cliente.objects.filter(id=tercero_id)
                .only("id", "razon_social", "numero_documento")
                .first()
            )
        elif tipo_tercero == "PROVEEDOR":
            from apps.proveedores.models import Proveedor

            return (
                Proveedor.objects.filter(id=tercero_id)
                .only("id", "razon_social", "numero_documento")
                .first()
            )
    except Exception:
        return None
    return None


# ============================================================================
# REPORTES FINANCIEROS (SELECTORS)
# ============================================================================


def balance_prueba_selector(fecha_inicio: Any, fecha_fin: Any):
    """
    Calcula el Balance de Prueba (Saldos y Movimientos) para un periodo.

    Retorna una lista de dicts con:
    - codigo, nombre, nivel
    - saldo_anterior
    - debito_periodo, credito_periodo
    - nuevo_saldo
    """

    # WARNING: BUGFIX: Contabilizador._construir_asiento() (el camino real de
    # todos los extractores -- facturas/gastos/nomina/inventario) solo llena
    # cuenta_codigo (string), nunca el FK legacy `cuenta`. Agrupar por
    # cuenta__codigo via SQL (annotate+values+annotate con Coalesce sobre una
    # relacion nullable) excluia TODO movimiento real de la agregacion --
    # Balance de Prueba quedaba vacio para cualquier tenant usando la
    # integracion actual, verificado con datos reales. Se agrega en Python:
    # menos elegante pero robusto frente a la ambiguedad de agrupar por una
    # expresion Coalesce sobre un JOIN opcional.
    def _codigo_efectivo(mov_dict):
        return mov_dict["cuenta_codigo"] or mov_dict["cuenta__codigo"]

    # 1. Movimientos del periodo
    movimientos_periodo = MovimientoContable.objects.filter(
        asiento__fecha__range=(fecha_inicio, fecha_fin),
        asiento__estado="APROBADO",
    ).values("cuenta_codigo", "cuenta__codigo", "debe", "haber")

    acumulado_periodo: dict[str, dict[str, Decimal]] = {}
    for mov in movimientos_periodo:
        codigo = _codigo_efectivo(mov)
        if not codigo:
            continue
        acc = acumulado_periodo.setdefault(
            codigo, {"debito": Decimal("0"), "credito": Decimal("0")}
        )
        acc["debito"] += mov["debe"] or Decimal("0")
        acc["credito"] += mov["haber"] or Decimal("0")

    # 2. Saldos anteriores (fecha < fecha_inicio)
    movimientos_anteriores = MovimientoContable.objects.filter(
        asiento__fecha__lt=fecha_inicio, asiento__estado="APROBADO"
    ).values("cuenta_codigo", "cuenta__codigo", "debe", "haber")

    anteriores_map: dict[str, dict[str, Decimal]] = {}
    for mov in movimientos_anteriores:
        codigo = _codigo_efectivo(mov)
        if not codigo:
            continue
        acc = anteriores_map.setdefault(
            codigo, {"total_debe_ant": Decimal("0"), "total_haber_ant": Decimal("0")}
        )
        acc["total_debe_ant"] += mov["debe"] or Decimal("0")
        acc["total_haber_ant"] += mov["haber"] or Decimal("0")

    # 3. Nombre/nivel: cuenta_codigo es un string suelto (sin FK) -- resolver
    # por lote contra CuentaContable en vez de depender del JOIN implicito.
    codigos_todos = set(acumulado_periodo.keys()) | set(anteriores_map.keys())
    cuentas_map = {
        c.codigo: c
        for c in CuentaContable.objects.filter(codigo__in=codigos_todos).only(
            "codigo", "nombre", "nivel"
        )
    }

    resultado = []
    # Todas las cuentas con movimientos en el periodo O con saldo anterior: sin las segundas el balance no cuadra.
    for codigo in codigos_todos:
        item = acumulado_periodo.get(codigo, {"debito": Decimal("0"), "credito": Decimal("0")})
        ant = anteriores_map.get(
            codigo, {"total_debe_ant": Decimal("0"), "total_haber_ant": Decimal("0")}
        )

        debito_ant = ant["total_debe_ant"]
        credito_ant = ant["total_haber_ant"]

        debito_p = item["debito"]
        credito_p = item["credito"]

        # Determinar naturaleza por primer digito
        naturaleza = "D" if codigo[0] in ["1", "5", "6", "7"] else "C"

        if naturaleza == "D":
            saldo_ant = debito_ant - credito_ant
            nuevo_saldo = saldo_ant + debito_p - credito_p
        else:
            saldo_ant = credito_ant - debito_ant
            nuevo_saldo = saldo_ant + credito_p - debito_p

        if not saldo_ant and not debito_p and not credito_p:
            continue  # cuenta ya saldada antes del periodo y sin movimiento

        cuenta_obj = cuentas_map.get(codigo)
        resultado.append(
            {
                "codigo": codigo,
                "nombre": cuenta_obj.nombre if cuenta_obj else f"Cuenta {codigo}",
                "nivel": cuenta_obj.nivel if cuenta_obj else len(codigo),
                "saldo_anterior": saldo_ant,
                "debito": debito_p,
                "credito": credito_p,
                "nuevo_saldo": nuevo_saldo,
            }
        )

    return sorted(resultado, key=lambda x: x["codigo"])


def estado_resultados_selector(fecha_inicio: Any, fecha_fin: Any):
    """
    Calcula el Estado de Resultados (P&G) para un periodo.
    Filtra cuentas de Clase 4 (Ingresos), 5 (Gastos) y 6 (Costos).
    """
    import re

    # WARNING: BUGFIX: mismo problema que balance_prueba_selector -- filtrar por
    # cuenta__codigo (FK legacy, via annotate+Coalesce sobre un JOIN opcional)
    # excluia todo movimiento real (Contabilizador solo llena cuenta_codigo),
    # verificado con datos reales. Se agrega en Python por la misma razon.
    movimientos = MovimientoContable.objects.filter(
        sin_cierre(),
        asiento__fecha__range=(fecha_inicio, fecha_fin),
        asiento__estado="APROBADO",
    ).values("cuenta_codigo", "cuenta__codigo", "debe", "haber")

    acumulado: dict[str, dict[str, Decimal]] = {}
    for mov in movimientos:
        codigo = mov["cuenta_codigo"] or mov["cuenta__codigo"]
        if not codigo or not re.match(r"^[456]", codigo):
            continue
        acc = acumulado.setdefault(codigo, {"debito": Decimal("0"), "credito": Decimal("0")})
        acc["debito"] += mov["debe"] or Decimal("0")
        acc["credito"] += mov["haber"] or Decimal("0")

    cuentas_map = {
        c.codigo: c.nombre
        for c in CuentaContable.objects.filter(codigo__in=acumulado.keys()).only("codigo", "nombre")
    }

    ingresos = []
    gastos = []
    costos = []

    total_ingresos = Decimal("0")
    total_gastos = Decimal("0")
    total_costos = Decimal("0")

    for codigo in sorted(acumulado.keys()):
        item = acumulado[codigo]
        nombre = cuentas_map.get(codigo, f"Cuenta {codigo}")
        debito = item["debito"]
        credito = item["credito"]

        # Valor neto según naturaleza
        if codigo.startswith("4"):  # Ingresos (C)
            valor = credito - debito
            ingresos.append({"codigo": codigo, "nombre": nombre, "valor": valor})
            total_ingresos += valor
        elif codigo.startswith("5"):  # Gastos (D)
            valor = debito - credito
            gastos.append({"codigo": codigo, "nombre": nombre, "valor": valor})
            total_gastos += valor
        elif codigo.startswith("6"):  # Costos (D)
            valor = debito - credito
            costos.append({"codigo": codigo, "nombre": nombre, "valor": valor})
            total_costos += valor

    utilidad_bruta = total_ingresos - total_costos
    utilidad_neta = utilidad_bruta - total_gastos

    return {
        "ingresos": ingresos,
        "gastos": gastos,
        "costos": costos,
        "totales": {
            "ingresos": total_ingresos,
            "gastos": total_gastos,
            "costos": total_costos,
            "utilidad_bruta": utilidad_bruta,
            "utilidad_neta": utilidad_neta,
        },
    }


# ============================================================================
# LIBRO DIARIO UNIFICADO (v3.7.1)
# ============================================================================


def get_libro_diario_periodo(fecha_inicio: date, fecha_fin: date) -> dict:
    """
    Consolida documentos de todas las apps de negocio para el Libro Diario.
    Arquitectura Pull: Interroga a cada extractor por su 'DocumentoEnriquecido'.
    Orden cronológico estricto según Art. 48 Código de Comercio.

    Retorna dict con:
    - periodo: YYYY-MM
    - documentos: lista de DocumentoEnriquecido.to_dict()
    - resumen: totales, cuadratura y clasificación normativa
    """
    import logging

    from ..integracion.extractores import extractores_disponibles

    extractores = [
        cls() for cls in extractores_disponibles("facturas", "gastos", "nomina").values()
    ]

    libro_diario = []
    for ext in extractores:
        try:
            documentos = ext.get_documentos_enriquecidos(fecha_inicio, fecha_fin)
            libro_diario.extend(documentos)
        except Exception as e:
            logging.getLogger(__name__).error(
                f"[LibroDiario] Error en {ext.__class__.__name__}: {str(e)}"
            )

    # Orden cronológico (Art. 48 Código de Comercio)
    documentos_ordenados = sorted(libro_diario, key=lambda x: (x.fecha, x.numero))

    # Documentos de un ejercicio historico (anterior al corte de saldos iniciales): no se
    # contabilizan, asi que no estan "pendientes" de nada.
    from apps.core.ejercicios import pago_no_gestionado

    for d in documentos_ordenados:
        if d.estado_contable == "PENDIENTE" and pago_no_gestionado(d.fecha):
            d.estado_contable = "ANTERIOR_AL_CORTE"

    # Clasificar por estado contable
    contabilizados = [d for d in documentos_ordenados if d.estado_contable == "CONTABILIZADO"]
    pendientes = [d for d in documentos_ordenados if d.estado_contable == "PENDIENTE"]

    # Calcular totales del período (solo documentos contabilizados)
    total_debe = Decimal("0")
    total_haber = Decimal("0")
    for d in contabilizados:
        for mov in d.movimientos:
            total_debe += mov.debe
            total_haber += mov.haber

    # Clasificación normativa de comprobantes
    clasificacion = {
        "CI": 0,  # Comprobante de Ingreso
        "CE": 0,  # Comprobante de Egreso
        "CN": 0,  # Comprobante de Nómina
        "CD": 0,  # Comprobante de Diario
        "NC": 0,  # Nota de Crédito
        "CA": 0,  # Comprobante de Ajuste
    }
    for d in contabilizados:
        tipo = d.tipo_comprobante
        if tipo in clasificacion:
            clasificacion[tipo] += 1

    # Resumen del período
    resumen = {
        "total_documentos": len(documentos_ordenados),
        "contabilizados": len(contabilizados),
        "pendientes": len(pendientes),
        "anteriores_al_corte": sum(
            1 for d in documentos_ordenados if d.estado_contable == "ANTERIOR_AL_CORTE"
        ),
        "total_debe": str(total_debe),
        "total_haber": str(total_haber),
        "diferencia": str(abs(total_debe - total_haber)),
        "cuadra": abs(total_debe - total_haber) < Decimal("0.01"),
        "por_tipo_comprobante": {
            "CI": clasificacion["CI"],
            "CE": clasificacion["CE"],
            "CN": clasificacion["CN"],
            "CD": clasificacion["CD"],
            "NC": clasificacion["NC"],
            "CA": clasificacion["CA"],
        },
    }

    return {
        "periodo": fecha_inicio.strftime("%Y-%m"),
        "fecha_inicio": str(fecha_inicio),
        "fecha_fin": str(fecha_fin),
        "documentos": [d.to_dict() for d in documentos_ordenados],
        "resumen": resumen,
    }


class PlantillaContableSelector:
    @staticmethod
    def obtener_plantilla_activa(
        tipo_transaccion: str, concepto: str | None = None
    ) -> PlantillaContable | None:
        """
        Modo Resolver (legacy): obtiene plantilla activa via regla contable.
        Usado por resolver.py para resoluciones automaticas de 2 cuentas.
        """
        q = Q(
            regla__tipo_transaccion=tipo_transaccion,
            activo=True,
            regla__activo=True,
        )
        if concepto:
            q &= Q(regla__concepto=concepto)

        return PlantillaContable.objects.filter(q).select_related("regla").first()

    @staticmethod
    def obtener_motor_plantilla(
        tipo_motor: str,
        clase: str = "",
    ) -> PlantillaContable | None:
        """
        Motor Fase 3: obtiene la PlantillaContable activa para el motor de
        partida doble completa. Filtra por tipo_transaccion (VENTA/COMPRA/GASTO/NOMINA)
        y hace prefetch de todas las lineas con sus cuentas para evitar N+1 queries.
        """
        base = PlantillaContable.objects.filter(
            tipo_transaccion=tipo_motor, activo=True
        ).prefetch_related("lineas__cuenta_contable")
        # La de la clase pedida; si no existe, la general del tipo y luego cualquiera del tipo.
        return base.filter(clase=clase).first() or base.order_by("clase", "id").first()

    @staticmethod
    def get_qs_list():
        """Queryset optimizado para listado de PlantillaContable."""
        return (
            PlantillaContable.objects.all()
            .only(*PLANTILLA_LIST_FIELDS)
            .order_by("-activo", "tipo_transaccion", "nombre")
        )

    @staticmethod
    def get_qs_detail():
        """Queryset con lineas para detalle/edicion de PlantillaContable."""
        return (
            PlantillaContable.objects.all()
            .prefetch_related(
                "lineas__cuenta_contable",
            )
            .order_by("-activo", "tipo_transaccion", "nombre")
        )


# Cuenta del PUC donde se causa cada retencion que SINTEL practica (F-350) y ley de su saldo (haber - debe).
SIN_CONCEPTO = "SIN_CLASIFICAR"
CUENTA_RETENCION_PRACTICADA = {"RETEFUENTE": "2365", "RETEIVA": "2367", "RETEICA": "2368"}


def retenciones_con_asiento_aprobado(
    fecha_inicio: Any, fecha_fin: Any, estado: str | None = "APROBADO"
):
    """
    Retenciones cuyo asiento (en `estado`, o cualquiera si es None) cae en el rango. El asiento se busca por la
    FK `asiento_contable` o, si esta vacia, por el documento de origen: hasta 2026-10-31 el Contabilizador no
    llenaba la FK y las retenciones de produccion quedaron sin ella.
    """
    filtro_asiento = {"fecha__range": (fecha_inicio, fecha_fin)}
    if estado:
        filtro_asiento["estado"] = estado
    asiento_del_documento = AsientoContable.objects.filter(
        documento_origen_app=OuterRef("documento_origen_app"),
        documento_origen_modelo=OuterRef("documento_origen_modelo"),
        documento_origen_id=OuterRef("documento_origen_id"),
        documento_origen_reversado=False,
        **filtro_asiento,
    )
    por_fk = Q(**{f"asiento_contable__{k}": v for k, v in filtro_asiento.items()})
    return Retencion.objects.filter(
        por_fk | (Q(asiento_contable__isnull=True) & Exists(asiento_del_documento))
    )


def persona_por_nit(nit: str | None) -> str | None:
    """
    JURIDICA / NATURAL segun el numero de identificacion del tercero (None si no hay). La DIAN asigna a las
    personas juridicas NIT de 9 digitos que empiezan por 8 o 9 (10 con el DV pegado); el resto son cedulas.
    """
    digitos = "".join(ch for ch in (nit or "").split("-")[0] if ch.isdigit())
    if not digitos:
        return None
    return "JURIDICA" if digitos[0] in "89" and len(digitos) in (9, 10) else "NATURAL"


def _por_concepto_y_persona(retenciones) -> list[dict[str, Any]]:
    """
    Agrupa por (concepto, persona del tercero): el F-350 tiene una casilla por concepto para personas juridicas
    y otra para naturales. El tercero sale de los movimientos del asiento del documento (`tercero_nit`).
    """
    filas = list(
        retenciones.values(
            "asiento_contable_id",
            "documento_origen_app",
            "documento_origen_modelo",
            "documento_origen_id",
            "concepto",
            "base",
            "monto",
        )
    )
    movimientos = MovimientoContable.objects.filter(
        Q(asiento_id__in={f["asiento_contable_id"] for f in filas if f["asiento_contable_id"]})
        | Q(
            asiento__documento_origen_reversado=False,
            asiento__documento_origen_id__in={f["documento_origen_id"] for f in filas},
        ),
        tercero_nit__gt="",
    ).values(
        "asiento_id",
        "asiento__documento_origen_app",
        "asiento__documento_origen_modelo",
        "asiento__documento_origen_id",
        "tercero_nit",
    )
    nit_por_asiento: dict[int, str] = {}
    nit_por_documento: dict[tuple, str] = {}
    for m in movimientos:
        nit_por_asiento.setdefault(m["asiento_id"], m["tercero_nit"])
        clave = (
            m["asiento__documento_origen_app"],
            m["asiento__documento_origen_modelo"],
            m["asiento__documento_origen_id"],
        )
        nit_por_documento.setdefault(clave, m["tercero_nit"])

    cero = Decimal("0.00")
    grupos: dict[tuple, dict[str, Any]] = {}
    for f in filas:
        nit = nit_por_asiento.get(f["asiento_contable_id"]) or nit_por_documento.get(
            (f["documento_origen_app"], f["documento_origen_modelo"], f["documento_origen_id"])
        )
        clave = (f["concepto"] or SIN_CONCEPTO, persona_por_nit(nit))
        g = grupos.setdefault(clave, {"documentos": 0, "base": cero, "monto": cero})
        g["documentos"] += 1
        g["base"] += f["base"] or cero
        g["monto"] += f["monto"] or cero
    return [
        {"concepto": concepto, "persona": persona, **g}
        for (concepto, persona), g in sorted(grupos.items(), key=lambda x: (x[0][0], x[0][1] or ""))
    ]


def retenciones_declaracion_selector(fecha_inicio: Any, fecha_fin: Any) -> dict[str, Any]:
    """
    Retenciones del periodo para preparar el F-350 (Declaracion mensual de retenciones en la fuente) y su
    cuadre contra el PUC. Solo cuentan retenciones de asientos APROBADO dentro del rango y no reversadas.

    - `practicadas` (naturaleza COMPRA): las que SINTEL retiene a proveedores; son lo que se declara y paga.
      Se agrupan por tarifa: la tarifa identifica el concepto del formulario (honorarios, servicios, compras...).
    - `sufridas` (naturaleza VENTA): las que los clientes le retienen a SINTEL; son un saldo a favor.
    - `cuadre`: total de las retenciones practicadas contra el movimiento neto (haber - debe) de la cuenta del
      PUC. Una diferencia en 2365 puede ser retencion de nomina, que no pasa por `Retencion`.
    """
    base = retenciones_con_asiento_aprobado(fecha_inicio, fecha_fin).filter(reversada=False)
    cero = Decimal("0.00")

    def resumen(naturaleza: str) -> dict[str, Any]:
        salida: dict[str, Any] = {}
        for tipo, _etiqueta in Retencion.TIPO_RETENCION_CHOICES:
            filas = (
                base.filter(naturaleza=naturaleza, tipo=tipo)
                .values("porcentaje")
                .annotate(documentos=Count("id"), base_total=Sum("base"), monto_total=Sum("monto"))
                .order_by("porcentaje")
            )
            por_tarifa = [
                {
                    "porcentaje": f["porcentaje"],
                    "documentos": f["documentos"],
                    "base": f["base_total"] or cero,
                    "monto": f["monto_total"] or cero,
                }
                for f in filas
            ]
            filas_concepto = (
                base.filter(naturaleza=naturaleza, tipo=tipo)
                .values("concepto")
                .annotate(documentos=Count("id"), base_total=Sum("base"), monto_total=Sum("monto"))
                .order_by("concepto")
            )
            por_concepto = [
                {
                    "concepto": f["concepto"] or SIN_CONCEPTO,
                    "documentos": f["documentos"],
                    "base": f["base_total"] or cero,
                    "monto": f["monto_total"] or cero,
                }
                for f in filas_concepto
                if tipo == "RETEFUENTE"
            ]
            salida[tipo] = {
                "base": sum((t["base"] for t in por_tarifa), cero),
                "monto": sum((t["monto"] for t in por_tarifa), cero),
                "por_tarifa": por_tarifa,
                "por_concepto": por_concepto,
                "por_concepto_persona": (
                    _por_concepto_y_persona(base.filter(naturaleza=naturaleza, tipo=tipo))
                    if tipo == "RETEFUENTE"
                    else []
                ),
                "sin_clasificar": sum(
                    (c["documentos"] for c in por_concepto if c["concepto"] == SIN_CONCEPTO), 0
                ),
            }
        return salida

    practicadas = resumen("COMPRA")
    cuadre = []
    for tipo, prefijo in CUENTA_RETENCION_PRACTICADA.items():
        mov = MovimientoContable.objects.filter(
            asiento__estado="APROBADO",
            asiento__fecha__range=(fecha_inicio, fecha_fin),
            cuenta_codigo__startswith=prefijo,
        ).aggregate(debe=Sum("debe"), haber=Sum("haber"))
        saldo = (mov["haber"] or cero) - (mov["debe"] or cero)
        total = practicadas[tipo]["monto"]
        cuadre.append(
            {
                "tipo": tipo,
                "cuenta": prefijo,
                "total_retenciones": total,
                "saldo_cuenta": saldo,
                "diferencia": saldo - total,
            }
        )
    return {
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
        "practicadas": practicadas,
        "sufridas": resumen("VENTA"),
        "cuadre": cuadre,
    }


# Cuentas que alimentan cada columna del auxiliar por tercero (informacion exogena). Prefijos del PUC.
EXOGENA_INGRESOS = ("4",)
EXOGENA_COSTOS_GASTOS = ("5", "6")
EXOGENA_RET_PRACTICADAS = ("2365", "2367", "2368")
EXOGENA_RET_SUFRIDAS = ("1355",)
EXOGENA_CXC = ("13",)
EXOGENA_CXC_EXCLUIDAS = ("1355",)
EXOGENA_CXP = ("22", "23")
EXOGENA_CXP_EXCLUIDAS = ("236",)


def _suma_cuentas(campo: str, prefijos: tuple[str, ...], excluidas: tuple[str, ...] = ()):
    """Suma `campo` (debe/haber) de los movimientos cuya cuenta empieza por alguno de los prefijos."""
    cond = Q()
    for p in prefijos:
        cond |= Q(cuenta_codigo__startswith=p)
    for p in excluidas:
        cond &= ~Q(cuenta_codigo__startswith=p)
    return Sum(campo, filter=cond)


def _flujos_exogena() -> dict[str, Any]:
    return {
        "ing_h": _suma_cuentas("haber", EXOGENA_INGRESOS),
        "ing_d": _suma_cuentas("debe", EXOGENA_INGRESOS),
        "cg_d": _suma_cuentas("debe", EXOGENA_COSTOS_GASTOS),
        "cg_h": _suma_cuentas("haber", EXOGENA_COSTOS_GASTOS),
        "rp_h": _suma_cuentas("haber", EXOGENA_RET_PRACTICADAS),
        "rp_d": _suma_cuentas("debe", EXOGENA_RET_PRACTICADAS),
        "rs_d": _suma_cuentas("debe", EXOGENA_RET_SUFRIDAS),
        "rs_h": _suma_cuentas("haber", EXOGENA_RET_SUFRIDAS),
    }


def _saldos_exogena() -> dict[str, Any]:
    return {
        "cxc_d": _suma_cuentas("debe", EXOGENA_CXC, EXOGENA_CXC_EXCLUIDAS),
        "cxc_h": _suma_cuentas("haber", EXOGENA_CXC, EXOGENA_CXC_EXCLUIDAS),
        "cxp_d": _suma_cuentas("debe", EXOGENA_CXP, EXOGENA_CXP_EXCLUIDAS),
        "cxp_h": _suma_cuentas("haber", EXOGENA_CXP, EXOGENA_CXP_EXCLUIDAS),
    }


def auxiliar_terceros_selector(fecha_inicio: Any, fecha_fin: Any) -> dict[str, Any]:
    """
    Auxiliar por tercero para preparar la informacion exogena (solo asientos APROBADO).

    Por cada tercero (NIT) del movimiento contable:
    - `ingresos`: cuentas 4 en el rango (haber - debe).
    - `costos_gastos`: cuentas 5 y 6 en el rango (debe - haber).
    - `retenciones_practicadas`: 2365/2367/2368 en el rango (haber - debe).
    - `retenciones_sufridas`: 1355 en el rango (debe - haber).
    - `saldo_cxc` y `saldo_cxp`: saldo acumulado AL `fecha_fin` de las cuentas 13 (sin 1355) y 22/23 (sin 236).
    Los movimientos sin NIT no se pueden reportar: se totalizan aparte en `sin_tercero` para que se corrijan.
    No aplica topes ni conceptos de la resolucion del ano: eso lo decide el contador sobre este auxiliar.
    """
    cero = Decimal("0.00")
    aprobados = MovimientoContable.objects.filter(asiento__estado="APROBADO")
    del_rango = aprobados.filter(sin_cierre(), asiento__fecha__range=(fecha_inicio, fecha_fin))
    hasta_fin = aprobados.filter(asiento__fecha__lte=fecha_fin)
    con_nit = Q(tercero_nit__isnull=False) & ~Q(tercero_nit="")
    sin_nit = ~con_nit

    def flujo(a: dict[str, Any]) -> dict[str, Decimal]:
        return {
            "ingresos": (a["ing_h"] or cero) - (a["ing_d"] or cero),
            "costos_gastos": (a["cg_d"] or cero) - (a["cg_h"] or cero),
            "retenciones_practicadas": (a["rp_h"] or cero) - (a["rp_d"] or cero),
            "retenciones_sufridas": (a["rs_d"] or cero) - (a["rs_h"] or cero),
        }

    def saldos(a: dict[str, Any]) -> dict[str, Decimal]:
        return {
            "saldo_cxc": (a["cxc_d"] or cero) - (a["cxc_h"] or cero),
            "saldo_cxp": (a["cxp_h"] or cero) - (a["cxp_d"] or cero),
        }

    terceros: dict[str, dict[str, Any]] = {}

    def fila(nit: str) -> dict[str, Any]:
        return terceros.setdefault(
            nit,
            {
                "nit": nit,
                "razon_social": "",
                "ingresos": cero,
                "costos_gastos": cero,
                "retenciones_practicadas": cero,
                "retenciones_sufridas": cero,
                "saldo_cxc": cero,
                "saldo_cxp": cero,
            },
        )

    for r in (
        del_rango.filter(con_nit)
        .values("tercero_nit")
        .annotate(razon=Max("tercero_razon_social"), **_flujos_exogena())
    ):
        f = fila(r["tercero_nit"])
        f["razon_social"] = r["razon"] or ""
        f.update(flujo(r))

    for r in (
        hasta_fin.filter(con_nit)
        .values("tercero_nit")
        .annotate(razon=Max("tercero_razon_social"), **_saldos_exogena())
    ):
        s = saldos(r)
        if not s["saldo_cxc"] and not s["saldo_cxp"]:
            continue
        f = fila(r["tercero_nit"])
        f["razon_social"] = f["razon_social"] or r["razon"] or ""
        f.update(s)

    filas = sorted(terceros.values(), key=lambda t: t["nit"])
    columnas = (
        "ingresos",
        "costos_gastos",
        "retenciones_practicadas",
        "retenciones_sufridas",
        "saldo_cxc",
        "saldo_cxp",
    )
    sin_tercero = {
        **flujo(del_rango.filter(sin_nit).aggregate(**_flujos_exogena())),
        **saldos(hasta_fin.filter(sin_nit).aggregate(**_saldos_exogena())),
    }
    return {
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
        "terceros": filas,
        "totales": {c: sum((t[c] for t in filas), cero) for c in columnas},
        "sin_tercero": sin_tercero,
    }
