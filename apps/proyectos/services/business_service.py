"""
Business Service para Proyectos v3.5 - Business Logic Layer

WARNING: SINTEL v3.5: Capa de Logica de Negocio y Orquestacion
- SSoT: unica fuente de verdad para reglas de negocio
- Zero Trust: Validacion semantica de referencias
- Resiliencia: Gestion de snapshots desacoplada
"""

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import F, Sum
from rest_framework.exceptions import ValidationError

from ..models import AsignacionPersonal, HistorialFaseProyecto, ItemPedido, Proyecto, TareaCorta
from .crud_service import delete_tarea_corta, save_proyecto, save_tarea_corta
from .documentos_service import documentos_obligatorios_faltantes
from .margenes import calcular_margen
from .plantilla_service import GobernanzaProyecto, reglas_de_snapshot, resolver, snapshot

try:
    from apps.clientes.models import Cliente as _Cliente
except ImportError:
    _Cliente = None

try:
    from apps.empleados.models import Empleado as _Empleado
except ImportError:
    _Empleado = None

try:
    from apps.facturas.models import Factura as _Factura
except ImportError:
    _Factura = None

try:
    from apps.proveedores.models import Proveedor as _Proveedor
except ImportError:
    _Proveedor = None

try:
    from apps.inventario.models import Servicio as _Servicio
except ImportError:
    _Servicio = None

# ==============================================================================
# INDICADORES FINANCIEROS (P&L)
# ==============================================================================


def calcular_costo_mano_obra(proyecto):
    """
    Calcula el costo total de mano de obra sumando asignaciones activas.
    """
    total = AsignacionPersonal.objects.filter(proyecto=proyecto, activo=True).aggregate(
        total=Sum("costo_total_asignacion")
    )["total"] or Decimal("0.00")

    return total


def calcular_costo_materiales(proyecto):
    """
    Calcula el costo total de materiales sumando items de pedidos aprobados.
    """
    total = ItemPedido.objects.filter(
        pedido__proyecto=proyecto, pedido__estado="APROBADO"
    ).aggregate(total=Sum(F("cantidad") * F("precio_unitario")))["total"] or Decimal("0.00")

    return total


def calcular_costo_gastos(proyecto):
    """
    Calcula el costo real de Gastos (DocumentoSoporte) asociados al proyecto.

    GASTOS_PROYECTOS_01: Pull Model via UUID opaco (proyecto_uuid en
    DocumentoSoporte). GASTO_COST_AMOUNT_SSoT = subtotal (confirmado en
    apps/contabilidad/integracion/extractores/gastos.py: la linea
    contable DEBE -- el gasto real reconocido -- usa subtotal, no total;
    `total` es el pasivo neto a pagar al proveedor tras retenciones, un
    concepto de tesoreria, no de costo).

    PLAN_INTER_APP_ESTABILIZACION_SSoT_RELACIONES_LOOP, Hallazgo H2 (Fase
    3): antes filtraba `DocumentoSoporte` directo, duplicando exactamente
    el filtro ya encapsulado en `DocumentoSelector.get_by_proyecto()`
    (sincronizado solo por comentario cruzado entre los dos archivos).
    Ahora reusa el selector -- una sola implementacion de la regla.
    """
    from apps.gastos.services.selectors import DocumentoSelector

    total = DocumentoSelector.get_by_proyecto(proyecto_uuid=proyecto.uuid).aggregate(
        total=Sum("subtotal")
    )["total"] or Decimal("0.00")

    return total


def calcular_indicadores_financieros(proyecto):
    """
    Calcula P&L y actualiza los indicadores financieros del proyecto.
    """
    costo_mano_obra = calcular_costo_mano_obra(proyecto)
    costo_materiales = calcular_costo_materiales(proyecto)
    costo_gastos = calcular_costo_gastos(proyecto)
    costo_total = costo_mano_obra + costo_materiales + costo_gastos

    valor_contrato = proyecto.valor_contrato_proyectado or Decimal("0.00")
    utilidad_estimada = valor_contrato - costo_total

    margen_rentabilidad = calcular_margen(utilidad_estimada, valor_contrato)

    # Actualizacion optimizada via crud_service
    proyecto.costo_mano_obra_real = costo_mano_obra
    proyecto.costo_materiales_real = costo_materiales
    proyecto.costo_gastos_real = costo_gastos
    proyecto.utilidad_estimada = utilidad_estimada
    proyecto.margen_rentabilidad = margen_rentabilidad

    save_proyecto(
        proyecto,
        update_fields=[
            "costo_mano_obra_real",
            "costo_materiales_real",
            "costo_gastos_real",
            "utilidad_estimada",
            "margen_rentabilidad",
        ],
    )

    return {
        "costo_mano_obra_real": costo_mano_obra,
        "costo_materiales_real": costo_materiales,
        "costo_gastos_real": costo_gastos,
        "costo_total": costo_total,
        "utilidad_estimada": utilidad_estimada,
        "margen_rentabilidad": margen_rentabilidad,
    }


# ==============================================================================
# CONTROL DE TIEMPO (Fase 3 - Ejecucion)
# ==============================================================================


def calcular_ejecucion_tiempo(proyecto) -> dict:
    """
    Clasificacion operacional del cronograma del Proyecto (PLAN_PROYECTOS_
    FASE_3_EJECUCION_TIEMPOS_GASTOS_NO_FACTURABLES, Seccion 16/40). SSoT
    unica -- vive aqui, no se replica en JavaScript. Usa `fecha_inicio` y
    `fecha_fin_estimada` (ya existentes en el modelo, no se agrega ningun
    campo de fecha nuevo) y `porcentaje_avance` (Seccion 17: SSoT del avance,
    no se crea un `porcentaje_ejecucion` adicional).
    """
    hoy = date.today()
    fecha_inicio = proyecto.fecha_inicio
    fecha_fin = proyecto.fecha_fin_estimada

    if not fecha_inicio or not fecha_fin:
        estado_cronograma = "SIN_FECHAS"
        dias_planificados = None
        dias_transcurridos = None
        dias_restantes = None
    else:
        dias_planificados = max((fecha_fin - fecha_inicio).days + 1, 0)
        dias_transcurridos = max((hoy - fecha_inicio).days + 1, 0)
        dias_restantes = (fecha_fin - hoy).days

        if proyecto.fase_actual == "CIERRE" or proyecto.estado_tarea == "COMPLETADO":
            estado_cronograma = "FINALIZADO"
        elif dias_restantes < 0:
            estado_cronograma = "ATRASADO"
        elif dias_restantes <= 7:
            estado_cronograma = "POR_VENCER"
        else:
            estado_cronograma = "EN_FECHA"

    return {
        "fecha_inicio": fecha_inicio.isoformat() if fecha_inicio else None,
        "fecha_fin_estimada": fecha_fin.isoformat() if fecha_fin else None,
        "dias_planificados": dias_planificados,
        "dias_transcurridos": dias_transcurridos,
        "dias_restantes": dias_restantes,
        "estado_cronograma": estado_cronograma,
        "porcentaje_avance": proyecto.porcentaje_avance,
    }


# ==============================================================================
# GENERACIoN DE CoDIGO uNICO
# ==============================================================================


def generar_codigo_proyecto():
    """
    Genera un codigo unico y predecible. Formato: PRJ-{YYYY}-{seq:04d}.
    El secuenciador basa el siguiente numero en el maximo existente para
    ese anio, de forma que sea determinista. El UniqueConstraint
    del modelo actua como red de seguridad ante colisiones concurrentes.
    """
    year = date.today().year
    prefix = f"PRJ-{year}-"

    codigos = Proyecto.objects.filter(codigo__startswith=prefix).values_list("codigo", flat=True)

    numeros = []
    for c in codigos:
        sufijo = c[len(prefix) :]
        if sufijo.isdigit():
            numeros.append(int(sufijo))

    seq = max(numeros) + 1 if numeros else 1
    return f"{prefix}{seq:04d}"


# ==============================================================================
# SNAPSHOTS Y DESACOPLAMIENTO (Zero-Coupling)
# ==============================================================================


def asignar_snapshot_cliente(proyecto, cliente_id=None, cliente_nombre=None):
    """
    Resuelve el nombre del cliente con DSV () y lo asigna en memoria.
    """
    if cliente_id:
        try:
            if _Cliente is None:
                raise ImportError
            cliente = _Cliente.objects.filter(id=cliente_id).only("razon_social").first()
            if not cliente:
                return
            proyecto.cliente_id = cliente_id
            proyecto.cliente_nombre = cliente_nombre or cliente.razon_social
        except ImportError:
            proyecto.cliente_id = cliente_id
            if cliente_nombre:
                proyecto.cliente_nombre = cliente_nombre
    elif cliente_nombre:
        proyecto.cliente_nombre = cliente_nombre


def asignar_snapshot_responsable(proyecto, responsable_id=None, responsable_nombre=None, fase=None):
    """
    Resuelve y asigna al responsable en memoria segun la fase.
    """
    if not fase:
        fase = proyecto.fase_actual

    if responsable_id and not responsable_nombre:
        try:
            if _Empleado is None:
                raise ImportError
            empleado = (
                _Empleado.objects.filter(id=responsable_id)
                .only("id", "primer_nombre", "primer_apellido")
                .first()
            )
            if empleado:
                responsable_nombre = getattr(empleado, "nombre_completo", str(empleado))
        except ImportError:
            pass

    # Mapeo de fase a campo del responsable
    if fase == "INICIO":
        proyecto.responsable_comercial_id = responsable_id
        if responsable_nombre:
            proyecto.responsable_comercial_nombre = responsable_nombre
    elif fase == "PLANEACION":
        proyecto.responsable_tecnico_id = responsable_id
        if responsable_nombre:
            proyecto.responsable_tecnico_nombre = responsable_nombre
    elif fase == "EJECUCION":
        proyecto.responsable_operativo_id = responsable_id
        if responsable_nombre:
            proyecto.responsable_operativo_nombre = responsable_nombre
    elif fase == "CIERRE":
        proyecto.responsable_administrativo_id = responsable_id
        if responsable_nombre:
            proyecto.responsable_administrativo_nombre = responsable_nombre

    # Responsable actual global
    proyecto.responsable_actual_id = responsable_id
    if responsable_nombre:
        proyecto.responsable_actual_nombre = responsable_nombre


def asignar_snapshot_factura(proyecto, factura_id=None, factura_numero=None):
    """
    Resuelve el numero de la factura de manera segura y lo asigna en memoria.
    """
    if not factura_id:
        if factura_numero:
            proyecto.factura_costo_numero = factura_numero
        return

    # SINTEL v3.5: Robustez Extrema (ID vs Instancia) - Evita TypeError si Django ya resolvio el FK
    try:
        if _Factura is None:
            raise ImportError
        # Si ya es una instancia (o tiene .id), lo tratamos como tal
        if hasattr(factura_id, "id"):
            proyecto.factura_costo = factura_id
            if not factura_numero:
                proyecto.factura_costo_numero = getattr(factura_id, "numero", "")
        else:
            # Es un ID puro (int/str)
            proyecto.factura_costo_id = factura_id
            if not factura_numero:
                # Usar filter().only() para Zero Waste
                factura = _Factura.objects.filter(id=factura_id).only("id", "numero").first()
                if factura:
                    proyecto.factura_costo_numero = factura.numero
    except ImportError, ValueError, TypeError, Exception:
        # Fallback silencioso si no se puede resolver la factura
        if factura_numero:
            proyecto.factura_costo_numero = factura_numero


def asignar_snapshot_proveedor(proyecto, proveedor_id=None, proveedor_nombre=None):
    """
    Resuelve el nombre del proveedor con DSV () y lo asigna en memoria.
    """
    if proveedor_id:
        try:
            if _Proveedor is None:
                raise ImportError
            proveedor = _Proveedor.objects.filter(id=proveedor_id).only("razon_social").first()
            if not proveedor:
                return
            proyecto.proveedor_id = proveedor_id
            proyecto.proveedor_nombre = proveedor_nombre or proveedor.razon_social
        except ImportError:
            proyecto.proveedor_id = proveedor_id
            if proveedor_nombre:
                proyecto.proveedor_nombre = proveedor_nombre
    elif proveedor_nombre:
        proyecto.proveedor_nombre = proveedor_nombre


def asignar_snapshot_supervisor(proyecto, supervisor_id=None, supervisor_nombre=None):
    """
    PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION, Decision 01:
    Supervisor viene de apps.empleados, limitado a empleados
    ACTIVOS -- mismo patron DSV que asignar_snapshot_proveedor().
    """
    if supervisor_id:
        try:
            if _Empleado is None:
                raise ImportError
            empleado = (
                _Empleado.objects.filter(id=supervisor_id, estado="ACTIVO")
                .only("primer_nombre", "primer_apellido")
                .first()
            )
            if not empleado:
                return
            proyecto.supervisor_id = supervisor_id
            proyecto.supervisor_nombre = supervisor_nombre or empleado.nombre_completo
        except ImportError:
            proyecto.supervisor_id = supervisor_id
            if supervisor_nombre:
                proyecto.supervisor_nombre = supervisor_nombre
    elif supervisor_nombre:
        proyecto.supervisor_nombre = supervisor_nombre


def validar_servicio_asociado_dsv(proyecto, servicio_asociado):
    """
    Validacion DSV (Double Semantic Verification) para servicio_asociado.
    Garantiza que el servicio exista en el catalogo de inventario.
    Lanza ValidationError si falla la validacion.
    """
    if not servicio_asociado:
        return  # None o no enviado es valido

    try:
        if _Servicio is None:
            raise ImportError

        # Una instancia ya resuelta (p. ej. por el serializer) es valida
        if isinstance(servicio_asociado, _Servicio):
            return

        # Si es un ID/UUID, consultar la BD con DSV
        servicio_str = str(servicio_asociado)
        lookup = {"uuid": servicio_str} if "-" in servicio_str else {"id": servicio_asociado}
        servicio = _Servicio.objects.filter(**lookup).only("id").first()

        if not servicio:
            raise ValidationError(f'El servicio con ID "{servicio_asociado}" no existe.')
    except ImportError:
        # Si inventario no esta disponible, no validar
        pass
    except ValidationError:
        raise  # Re-lanzar ValidationError
    except Exception as e:
        raise ValidationError(f"Error validando servicio_asociado: {str(e)}") from e


# ==============================================================================
# MAQUINA DE ESTADOS DEL CICLO DE VIDA (Ciclo de Vida Controlado v4.0)
# ==============================================================================
# Patron identico al ya probado en produccion en
# apps.cotizaciones.services.business_service.CotizacionService.cambiar_estado:
# mapa estatico en Python (no configurable en BD), select_for_update()
# para serializar transiciones concurrentes, idempotente en el mismo estado, y
# gate documental resuelto ANTES de mutar cualquier campo.

TRANSICIONES_VALIDAS_FASE = {
    "BORRADOR": {"INICIO"},
    "INICIO": {"PLANEACION"},
    "PLANEACION": {"EJECUCION"},
    "EJECUCION": {"CIERRE"},
    "CIERRE": set(),
}

RESPONSABLE_FIELDS = [
    "responsable_actual_id",
    "responsable_actual_nombre",
    "responsable_comercial_id",
    "responsable_comercial_nombre",
    "responsable_tecnico_id",
    "responsable_tecnico_nombre",
    "responsable_operativo_id",
    "responsable_operativo_nombre",
    "responsable_administrativo_id",
    "responsable_administrativo_nombre",
]


def _faltantes_registro(obj) -> list[str]:
    """Datos de la Fase 0 (Registro e Identificacion). `obj` es un Proyecto o un dict de datos."""
    get = obj.get if isinstance(obj, dict) else lambda k, d=None: getattr(obj, k, d)
    faltan = []
    if not (get("nombre") or "").strip():
        faltan.append("el nombre del proyecto")
    if not (get("cliente_id") or get("cliente_nombre")):
        faltan.append("el cliente")
    if not get("fecha_inicio"):
        faltan.append("la fecha estimada de inicio")
    if not (get("responsable_comercial_id") or get("responsable_comercial_nombre")):
        faltan.append("el comercial / asesor que cotizo")
    return faltan


def _faltantes_alcance(proyecto) -> list[str]:
    """Datos de la Fase 1 (Alcance del proyecto) que deben estar para pasar a Planeacion."""
    faltan = []
    if not (proyecto.alcance_vendido or "").strip():
        faltan.append("el alcance vendido")
    if not proyecto.responsable_tecnico_id:
        faltan.append("el responsable tecnico")
    from .alcance_service import faltantes as faltantes_ficha

    for f in faltantes_ficha(proyecto):
        if f != "el alcance detallado":  # ya se pidio arriba como «alcance vendido»
            faltan.append(f)
    return faltan


@transaction.atomic
def cambiar_fase_proyecto(
    proyecto, nueva_fase, responsable_id=None, responsable_nombre=None, usuario=None, motivo=""
):
    """
    Valida y cambia la fase del proyecto -- maquina de estados estricta (sin
    saltos de fase). El checklist documental es informativo, NO bloqueante
    (ver documentos_service.REQUISITOS_TRANSICION).

    Atomicidad (Fase 4): select_for_update + validacion + persistencia de
    fase_actual/responsable + creacion del HistorialFaseProyecto ocurren TODOS
    en esta misma transaccion. Si algo falla, nada se persiste -- nunca queda
    un proyecto "parcialmente avanzado" ni un historial huerfano sin su
    cambio de fase correspondiente.

    Raises:
        ValidationError: fase invalida, transicion no adyacente, o algun
        documento marcado explicitamente como obligatorio faltante (hoy
        ninguno lo esta -- todos son opcionales).
    """
    fases_validas = dict(Proyecto.FASES)
    if nueva_fase not in fases_validas:
        raise ValidationError({"detail": f"Fase invalida: {nueva_fase}"})

    # Lock de fila: dos POST /avanzar-fase/ simultaneos sobre el mismo
    # proyecto se serializan aqui (Fase 48 - concurrencia).
    proyecto_actual = Proyecto.objects.select_for_update().get(pk=proyecto.pk)
    fase_actual = proyecto_actual.fase_actual

    if nueva_fase == fase_actual:
        return proyecto  # idempotente: doble-click no rompe nada, no crea historial

    if nueva_fase not in TRANSICIONES_VALIDAS_FASE.get(fase_actual, set()):
        raise ValidationError(
            {"detail": f"Transicion no permitida: {fase_actual} -> {nueva_fase}."}
        )

    # Plan de reestructuracion del flujo (2026-12-04): requisitos propios de cada fase, en el
    # Service Layer (nunca solo ocultos en la UI).
    if fase_actual == "BORRADOR" and nueva_fase == "INICIO":
        faltan = _faltantes_registro(proyecto_actual)
        if faltan:
            raise ValidationError(
                {
                    "detail": f"Para pasar a Alcance del proyecto falta: {', '.join(faltan)}.",
                    "error": "registro_incompleto",
                }
            )
    if fase_actual == "INICIO" and nueva_fase == "PLANEACION":
        faltan = _faltantes_alcance(proyecto_actual)
        if faltan:
            raise ValidationError(
                {
                    "detail": f"Para confirmar el alcance y pasar a Planeacion falta: {', '.join(faltan)}.",
                    "error": "alcance_incompleto",
                }
            )
    if fase_actual == "PLANEACION" and nueva_fase == "EJECUCION":
        from .planeacion_service import ChecklistPlaneacionService

        ChecklistPlaneacionService.validar_o_fallar(proyecto_actual)
        _reglas_planeacion = reglas_de_snapshot(proyecto_actual.plantilla_snapshot)
        if _reglas_planeacion is not None and _reglas_planeacion.flag(
            "fases", "planeacion_exige_visita_acta"
        ):
            from .planeacion_tecnica_service import PlaneacionTecnicaService

            PlaneacionTecnicaService.validar_o_fallar(proyecto_actual)

    # Gobernanza: lo que la plantilla con la que nacio el proyecto exige para avanzar. Los
    # proyectos anteriores a las plantillas (sin copia) no se validan.
    reglas = reglas_de_snapshot(proyecto_actual.plantilla_snapshot)
    if reglas is not None:
        GobernanzaProyecto.validar_avance_de_fase(reglas, proyecto_actual, fase_actual, nueva_fase)

    # PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION, Seccion 34/
    # 87 (Regla de Oro): "No hay Planeacion sin aprobacion del Inicio
    # economico." Gate real en Service Layer -- nunca solo oculto en el
    # frontend (Seccion 35: "un usuario podria llamar POST /avanzar-fase/
    # directamente"). Decision 08: aprobar SOLO desbloquea; esta es la
    # UNICA puerta de entrada real a PLANEACION, se evalua aqui para que
    # tambien cubra la ruta generica PATCH/PUT (orchestrate_update_proyecto)
    # y no solo la accion dedicada avanzar-fase.
    if fase_actual == "INICIO" and nueva_fase == "PLANEACION":
        from .inicio_service import ProyectoInicioAprobacionService

        if not ProyectoInicioAprobacionService.can_enter_planeacion(proyecto_actual):
            raise ValidationError(
                {
                    "detail": (
                        "El proyecto debe tener una aprobacion administrativa vigente "
                        "del Inicio (viabilidad economica) antes de pasar a Planeacion."
                    ),
                    "error": "aprobacion_inicio_requerida",
                }
            )

    # PLAN_REESTRUCTURACION_FASE_3_EJECUCION_FASE_4_CIERRE, Seccion 22/44/69
    # (Regla de Oro de Cierre): "No se puede cerrar el proyecto con
    # ejecucion incompleta." Gate duro (NO informativo, a diferencia del
    # checklist documental generico de mas abajo) evaluado aqui para cubrir
    # tanto la accion dedicada avanzar-fase como la ruta PATCH generica
    # (Seccion 41 del plan).
    if fase_actual == "EJECUCION" and nueva_fase == "CIERRE":
        from .cierre_service import ProyectoCierreGateService

        ProyectoCierreGateService.validar_o_fallar(proyecto_actual)

    # Decision de producto (2026-09-18): el checklist documental es
    # informativo, no bloqueante -- solo detienen la transicion los requisitos
    # marcados explicitamente como obligatorios (hoy ninguno). Antes CUALQUIER
    # documento faltante abortaba con 400 y dejaba el proyecto atascado en su
    # fase. La UI sigue viendo que falta via `requisitos_siguiente_fase`.
    obligatorios_faltantes = documentos_obligatorios_faltantes(
        proyecto_actual, fase_actual, nueva_fase
    )
    if obligatorios_faltantes:
        raise ValidationError(
            {
                "detail": f"No puede avanzar a {fases_validas.get(nueva_fase, nueva_fase)}. Faltan documentos obligatorios.",
                "missing_documents": obligatorios_faltantes,
            }
        )

    proyecto.fase_actual = nueva_fase
    update_fields = ["fase_actual", "updated_at"]
    if responsable_id or responsable_nombre:
        asignar_snapshot_responsable(proyecto, responsable_id, responsable_nombre, nueva_fase)
        update_fields += RESPONSABLE_FIELDS

    # Seccion 25 del plan: fecha_cierre_real representa el momento FINAL
    # real del proyecto -- se asigna aqui, al confirmar el cierre, nunca
    # como campo libre editable (evita "falsificar" la transicion).
    if nueva_fase == "CIERRE" and not proyecto.fecha_cierre_real:
        proyecto.fecha_cierre_real = date.today()
        update_fields.append("fecha_cierre_real")

    # Persistencia dentro de la MISMA transaccion que valido todo lo anterior
    # (Fase 47 - la version anterior solo mutaba en memoria, dependia de que
    # el caller hiciera un save() explicito despues; eso ya no es necesario).
    save_proyecto(proyecto, update_fields=update_fields)

    if fase_actual == "INICIO" and nueva_fase == "PLANEACION":
        from .alcance_service import confirmar_linea_base

        confirmar_linea_base(proyecto, usuario=usuario)

    HistorialFaseProyecto.objects.create(
        proyecto=proyecto,
        fase_anterior=fase_actual,
        fase_nueva=nueva_fase,
        usuario=usuario,
        motivo=motivo or "",
    )

    return proyecto


@transaction.atomic
def cerrar_proyecto_definitivamente(proyecto, usuario=None):
    """Fase 4: "Cerrar Proyecto Definitivamente". Exige Acta firmada, informe final y
    retroalimentacion; fija el tiempo real y deja el proyecto en solo lectura."""
    from django.utils import timezone

    from .cierre_service import ProyectoCierreGateService

    actual = Proyecto.objects.select_for_update().get(pk=proyecto.pk)
    if actual.fase_actual != "CIERRE":
        raise ValidationError(
            {
                "detail": "Solo se puede cerrar definitivamente un proyecto en Fase 4 (Cierre).",
                "error": "campo_fuera_de_fase",
            }
        )
    if actual.cierre_definitivo_en:
        return actual  # idempotente
    ProyectoCierreGateService.validar_definitivo_o_fallar(actual)
    fin = actual.fecha_cierre_real or date.today()
    actual.fecha_cierre_real = fin
    if actual.fecha_inicio:
        actual.tiempo_real_dias = max((fin - actual.fecha_inicio).days, 0)
    actual.cierre_definitivo_en = timezone.now()
    save_proyecto(
        actual,
        update_fields=[
            "fecha_cierre_real",
            "tiempo_real_dias",
            "cierre_definitivo_en",
            "updated_at",
        ],
    )
    return actual


# ==============================================================================
# ORQUESTACIoN CRUD (v3.5)
# ==============================================================================


@transaction.atomic
def orchestrate_create_proyecto(data, gobernar=False):
    """
    Orquestador para la creacion de proyectos con logica de negocio.

    Gobernanza: todo proyecto guarda la plantilla de su tipo de servicio y una copia de sus reglas
    (o la plantilla pedida con `plantilla_uuid`); con `gobernar=True` (captura manual por la API)
    ademas se validan los datos contra ellas. Los que crea otro documento (cotizacion) no se validan.
    """
    plantilla_uuid = data.pop("plantilla_uuid", None)
    plantilla, reglas = resolver(data.get("tipo_servicio") or "PROYECTO_INTEGRAL", plantilla_uuid)
    if gobernar:
        GobernanzaProyecto.validar_datos(reglas, GobernanzaProyecto.datos_finales(None, data))
        faltan = _faltantes_registro(data)
        if faltan:
            raise ValidationError(
                {
                    "detail": f"Para registrar el proyecto falta: {', '.join(faltan)}.",
                    "error": "registro_incompleto",
                }
            )
    data["plantilla"] = plantilla
    data["plantilla_snapshot"] = snapshot(plantilla, reglas)

    # WARNING: Generar o validar codigo unico
    codigo = data.get("codigo", None)

    # [SHIELD] Normalizar codigo: quitar espacios en blanco
    if codigo:
        codigo = str(codigo).strip()

    if not codigo:
        # Si no hay codigo, generar uno automaticamente
        data["codigo"] = generar_codigo_proyecto()
    else:
        # Validar que el codigo no exista ya
        if Proyecto.objects.filter(codigo=codigo).exists():
            raise ValidationError(
                {"codigo": f'El codigo "{codigo}" ya esta registrado para otro proyecto.'}
            )
        data["codigo"] = codigo

    cliente_id = data.pop("cliente_id", None)
    cliente_nombre = data.pop("cliente_nombre", None)
    responsable_id = data.pop("responsable_actual_id", None)
    responsable_nombre = data.pop("responsable_actual_nombre", None)
    factura_id = data.pop("factura_costo", None) or data.pop("factura_costo_id", None)
    factura_numero = data.pop("factura_costo_numero", None)
    proveedor_id = data.pop("proveedor_id", None)
    proveedor_nombre = data.pop("proveedor_nombre", None)
    supervisor_id = data.pop("supervisor_id", None)
    supervisor_nombre = data.pop("supervisor_nombre", None)
    servicio_asociado = data.pop("servicio_asociado", None)

    proyecto = Proyecto(**data)
    asignar_snapshot_cliente(proyecto, cliente_id, cliente_nombre)

    if responsable_id or responsable_nombre:
        asignar_snapshot_responsable(proyecto, responsable_id, responsable_nombre)

    if factura_id or factura_numero:
        asignar_snapshot_factura(proyecto, factura_id, factura_numero)

    if proveedor_id or proveedor_nombre:
        asignar_snapshot_proveedor(proyecto, proveedor_id, proveedor_nombre)

    if supervisor_id or supervisor_nombre:
        asignar_snapshot_supervisor(proyecto, supervisor_id, supervisor_nombre)

    if servicio_asociado:
        validar_servicio_asociado_dsv(proyecto, servicio_asociado)
        proyecto.servicio_asociado = servicio_asociado

    proyecto = save_proyecto(proyecto)
    calcular_indicadores_financieros(proyecto)
    return proyecto


@transaction.atomic
def orchestrate_update_proyecto(proyecto, data, usuario=None):
    """
    Orquestador para la actualizacion de proyectos con logica de negocio.

    `usuario` (Perfil) queda como autor del HistorialFaseProyecto si el PATCH cambia la fase,
    igual que en `avanzar-fase`.
    """
    if not proyecto:
        raise ValidationError({"proyecto": "Proyecto invalido."})

    # Gobernanza: rige la copia con la que nacio el proyecto; si cambia el tipo de servicio, la
    # plantilla del tipo nuevo. Los proyectos anteriores a las plantillas (sin copia) no se validan.
    data.pop("plantilla_uuid", None)
    enviados = set(data)
    if data.get("tipo_servicio") and data["tipo_servicio"] != proyecto.tipo_servicio:
        enviados = None  # tipo nuevo: el proyecto se evalua completo contra su plantilla
        plantilla, reglas = resolver(data["tipo_servicio"])
        proyecto.plantilla = plantilla
        proyecto.plantilla_snapshot = snapshot(plantilla, reglas)
    else:
        reglas = reglas_de_snapshot(proyecto.plantilla_snapshot)
    if reglas is not None:
        GobernanzaProyecto.validar_datos(
            reglas, GobernanzaProyecto.datos_finales(proyecto, data), enviados
        )

    # WARNING: Validar codigo unico si se esta actualizando
    codigo = data.get("codigo", None)
    if codigo is not None:
        codigo = str(codigo).strip()
        if (
            codigo != proyecto.codigo
            and Proyecto.objects.filter(codigo=codigo).exclude(id=proyecto.id).exists()
        ):
            raise ValidationError({"codigo": f'El codigo "{codigo}" ya existe para otro proyecto.'})

        # [SHIELD] Asegurar que el codigo vacio se maneje segun la regla de negocio
        if not codigo and not proyecto.codigo:
            # Si no hay codigo previo y se envia vacio, generar uno
            data["codigo"] = generar_codigo_proyecto()
        else:
            data["codigo"] = codigo

    cliente_id = data.pop("cliente_id", None)
    cliente_nombre = data.pop("cliente_nombre", None)
    responsable_id = data.pop("responsable_actual_id", None)
    responsable_nombre = data.pop("responsable_actual_nombre", None)
    factura_id = data.pop("factura_costo", None) or data.pop("factura_costo_id", None)
    factura_numero = data.pop("factura_costo_numero", None)
    proveedor_id = data.pop("proveedor_id", None)
    proveedor_nombre = data.pop("proveedor_nombre", None)
    supervisor_id = data.pop("supervisor_id", None)
    supervisor_nombre = data.pop("supervisor_nombre", None)
    servicio_asociado = data.pop("servicio_asociado", None)
    nueva_fase = data.pop("fase_actual", None)

    # PLAN_AJUSTE_CICLO_PROYECTOS_FASE_1_VIABILIDAD_APROBACION, Decision 07:
    # cambiar el Contratista/Proveedor o el Supervisor despues de una
    # aprobacion de Inicio vigente invalida esa aprobacion (requiere nueva
    # revision) -- se comparan contra el valor PREVIO a mutar nada.
    proveedor_id_previo = proyecto.proveedor_id
    supervisor_id_previo = proyecto.supervisor_id

    # PLAN_REESTRUCTURACION_FASE_3_EJECUCION_FASE_4_CIERRE, Seccion 4/5/40/
    # 50: "porcentaje_avance"/"estado_tarea" son responsabilidad EXCLUSIVA
    # de la Fase 3 (Ejecucion) -- no se editan antes (no tiene sentido
    # operativo) ni despues (Fase 4 es consolidado read-only, Seccion 26).
    # `nueva_fase` ya se extrajo arriba, asi que una transicion simultanea a
    # EJECUCION en el mismo PATCH si se permite.
    if "porcentaje_avance" in data or "estado_tarea" in data:
        fase_efectiva = nueva_fase or proyecto.fase_actual
        if fase_efectiva != "EJECUCION":
            raise ValidationError(
                {
                    "detail": (
                        "El avance y el estado operativo solo se pueden editar "
                        "mientras el proyecto esta en Fase 3 (Ejecucion)."
                    ),
                    "error": "campo_fuera_de_fase",
                }
            )

    from . import alcance_service

    alcance_service.bloquear_si_confirmado(proyecto, data)
    alcance_service.validar_datos(proyecto, data)

    for key, value in data.items():
        if hasattr(proyecto, key):
            setattr(proyecto, key, value)

    if cliente_id is not None or cliente_nombre:
        asignar_snapshot_cliente(proyecto, cliente_id, cliente_nombre)

    if nueva_fase and nueva_fase != proyecto.fase_actual:
        cambiar_fase_proyecto(
            proyecto, nueva_fase, responsable_id, responsable_nombre, usuario=usuario
        )
    elif responsable_id is not None or responsable_nombre:
        asignar_snapshot_responsable(proyecto, responsable_id, responsable_nombre)

    if factura_id is not None or factura_numero:
        asignar_snapshot_factura(proyecto, factura_id, factura_numero)

    if proveedor_id is not None or proveedor_nombre:
        asignar_snapshot_proveedor(proyecto, proveedor_id, proveedor_nombre)

    if supervisor_id is not None or supervisor_nombre:
        asignar_snapshot_supervisor(proyecto, supervisor_id, supervisor_nombre)

    if servicio_asociado is not None:
        validar_servicio_asociado_dsv(proyecto, servicio_asociado)
        proyecto.servicio_asociado = servicio_asociado

    proyecto = save_proyecto(proyecto)
    calcular_indicadores_financieros(proyecto)

    if (
        proyecto.proveedor_id != proveedor_id_previo
        or proyecto.supervisor_id != supervisor_id_previo
    ):
        from .inicio_service import ProyectoInicioAprobacionService

        ProyectoInicioAprobacionService.invalidar_si_aprobado(
            proyecto, motivo="Se modifico el supervisor o el contratista/proveedor del proyecto."
        )

    return proyecto


# ==============================================================================
# TAREAS CORTAS BUSINESS SERVICE (v3.10.0)
# ==============================================================================


class TareasCortasBusinessService:
    """
    Logica de negocio para la gestion de Tareas Cortas v3.10.0.
    Responsable de:
    - Validacion de rango de fechas (coherencia interna).
    - Presencia de cliente y empleado.
    """

    @staticmethod
    def _validar_fechas(fecha_inicio, fecha_fin):
        """
        Valida que fecha_inicio <= fecha_fin.
        """
        if fecha_inicio > fecha_fin:
            raise ValidationError(
                f"La fecha de inicio ({fecha_inicio}) no puede ser posterior a la fecha de fin ({fecha_fin})."
            )

    @staticmethod
    @transaction.atomic
    def crear_tarea_corta(
        empleado,
        fecha_inicio,
        fecha_fin,
        titulo,
        cliente=None,
        descripcion="",
        prioridad="NORMAL",
        notas_progreso="",
    ):
        """
        Crea una nueva TareaCorta con logica de negocio.
        """
        if not cliente:
            raise ValidationError("La tarea corta requiere un cliente destino.")
        if not empleado:
            raise ValidationError("La tarea corta requiere un empleado asignado.")

        TareasCortasBusinessService._validar_fechas(fecha_inicio, fecha_fin)

        tarea = TareaCorta(
            cliente=cliente,
            empleado=empleado,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
            titulo=titulo,
            descripcion=descripcion,
            prioridad=prioridad,
            notas_progreso=notas_progreso,
            estado="PENDIENTE",
        )

        save_tarea_corta(tarea)
        return tarea

    @staticmethod
    def _validar_abierta(tarea_corta):
        """P-02: una tarea COMPLETADA/CANCELADA es historial; para tocarla se reabre."""
        if tarea_corta.estado in (TareaCorta.Estado.COMPLETADA, TareaCorta.Estado.CANCELADA):
            raise ValidationError(
                f"Una tarea {tarea_corta.estado} no se edita ni se elimina; "
                "reabrala primero con cambiar-estado."
            )

    @staticmethod
    @transaction.atomic
    def actualizar_tarea_corta(tarea_corta, data):
        """
        Actualiza los campos editables de una TareaCorta.
        """
        TareasCortasBusinessService._validar_abierta(tarea_corta)
        permitidos = [
            "fecha_inicio",
            "fecha_fin",
            "titulo",
            "descripcion",
            "prioridad",
            "notas_progreso",
            "cliente",
            "empleado",
        ]

        if "cliente" in data:
            cliente = data["cliente"]
            if not cliente:
                raise ValidationError("La tarea corta requiere un cliente destino.")
            tarea_corta.cliente = cliente

        if "empleado" in data:
            empleado = data["empleado"]
            if not empleado:
                raise ValidationError("La tarea corta requiere un empleado asignado.")
            tarea_corta.empleado = empleado

        for key in permitidos:
            if key in data and key not in ("cliente", "empleado"):
                setattr(tarea_corta, key, data[key])

        if "fecha_inicio" in data or "fecha_fin" in data:
            TareasCortasBusinessService._validar_fechas(
                tarea_corta.fecha_inicio, tarea_corta.fecha_fin
            )

        save_tarea_corta(tarea_corta)
        return tarea_corta

    @staticmethod
    @transaction.atomic
    def cambiar_estado_tarea_corta(tarea_corta, nuevo_estado):
        """
        Cambia el estado de una TareaCorta.
        """
        if nuevo_estado not in dict(TareaCorta.Estado.choices):
            raise ValidationError(f"Estado invalido: {nuevo_estado}")

        tarea_corta.estado = nuevo_estado
        save_tarea_corta(tarea_corta)
        return tarea_corta

    @staticmethod
    @transaction.atomic
    def eliminar_tarea_corta(tarea_corta):
        """
        Elimina una TareaCorta.
        """
        TareasCortasBusinessService._validar_abierta(tarea_corta)
        delete_tarea_corta(tarea_corta)
        return True
