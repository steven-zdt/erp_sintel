"""
Selectors de Empleados - Consultas GET optimizadas (read-only).

WARNING: SINTEL v2.61.4: Arquitectura Service Layer Modular.
- Este archivo contiene SOLO consultas de lectura optimizadas.
- Todas las funciones son @staticmethod.
- Usa .only() para cargar solo campos necesarios (Zero Waste).
"""

import uuid as uuid_mod
from datetime import date
from decimal import Decimal

from django.db.models import Count, Exists, F, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, Greatest

from apps.core.ejercicios import (
    aplicar_ejercicio_mes,
    aplicar_ejercicio_solapado,
    fecha_referencia,
)
from apps.empleados.models import Contrato, Devengo, Empleado, PeriodoNomina
from apps.empleados.services.plantilla_service import parametros_activos

# ==============================================================================
# CONSTANTES SSoT - Campos para consultas optimizadas
# ==============================================================================

# Campos estrictamente necesarios para LISTAS (Tabulator)
EMPLEADO_LIST_FIELDS = (
    "id",
    "uuid",
    "tipo_documento",
    "numero_documento",
    "primer_nombre",
    "primer_apellido",
    "segundo_nombre",
    "segundo_apellido",
    "estado",
    "fecha_ingreso",
    "foto",
    "email",
    "telefono",
    "sede",
    "area",
    "resolucion_dian",
)

_SEDE_AREA_TRAVERSALS = (
    "sede__id",
    "sede__uuid",
    "sede__nombre",
    "area__id",
    "area__uuid",
    "area__nombre",
)

CONTRATO_LIST_FIELDS = (
    "id",
    "uuid",
    "empleado",
    "tipo",
    "fecha_inicio",
    "fecha_fin",
    "salario_mensual",
    "auxilio_transporte",
    "cargo",
    "estado",
    "activo",
    "horas_semanales",
)

_CONTRATO_LIST_EMPLEADO_TRAVERSALS = (
    "empleado__id",
    "empleado__uuid",
    "empleado__primer_nombre",
    "empleado__primer_apellido",
)

DEVENGO_LIST_FIELDS = (
    "id",
    "uuid",
    # Empleado (cross-model via select_related)
    "empleado",
    # Contrato (cross-model via select_related)
    "contrato",
    # Nómina — período y fechas
    "periodo_mes",
    "fecha_inicio",
    "fecha_fin",
    "fecha_pago",
    "dias_laborados",
    # Devengos
    "salario_base",
    "auxilio_transporte",
    "otros_devengos",
    "horas_extras_diurnas",
    "horas_extras_nocturnas",
    "recargo_nocturno_horas",
    "recargo_festivo_horas",
    "valor_horas_extras",
    # Deducciones
    "salud_empleado",
    "pension_empleado",
    "prestamos",
    "descuentos_operativos",
    # Totales y estado
    "neto_pagar",
    "anulado",
    "estado_pago",
)

_DEVENGO_LIST_TRAVERSALS = (
    "empleado__id",
    "empleado__uuid",
    "empleado__tipo_documento",
    "empleado__numero_documento",
    "empleado__primer_nombre",
    "empleado__primer_apellido",
    "contrato__id",
    "contrato__uuid",
    "contrato__tipo",
    "contrato__cargo",
    "contrato__salario_mensual",
)

# Campos completos para DETALLE (formularios de edicion)
EMPLEADO_DETAIL_FIELDS = (
    "id",
    "uuid",
    "tipo_documento",
    "numero_documento",
    "primer_nombre",
    "segundo_nombre",
    "primer_apellido",
    "segundo_apellido",
    "email",
    "telefono",
    "eps",
    "afp",
    "arl",
    "nivel_riesgo_arl",
    "estado",
    "fecha_ingreso",
    "fecha_retiro",
    "foto",
    "sede",
    "area",
    "resolucion_dian",
)

_EMPLEADO_DETAIL_TRAVERSALS = (
    "sede__id",
    "sede__uuid",
    "sede__nombre",
    "area__id",
    "area__uuid",
    "area__nombre",
    "resolucion_dian__id",
    "resolucion_dian__uuid",
    "resolucion_dian__numero_resolucion",
    "resolucion_dian__prefijo",
    "resolucion_dian__vigente",
)

CONTRATO_DETAIL_FIELDS = (
    "id",
    "uuid",
    "empleado",
    "tipo",
    "fecha_inicio",
    "fecha_fin",
    "salario_mensual",
    "auxilio_transporte",
    "prestamos_empresa",
    "cargo",
    "archivo_pdf",
    "estado",
    "activo",
    "horas_semanales",
    "plantilla_snapshot",
)

_CONTRATO_DETAIL_TRAVERSALS = (
    "empleado__id",
    "empleado__uuid",
    "empleado__primer_nombre",
    "empleado__primer_apellido",
)

DEVENGO_DETAIL_FIELDS = (
    "id",
    "uuid",
    # Empleado
    "empleado",
    # Contrato
    "contrato",
    # Nómina
    "periodo_mes",
    "fecha_inicio",
    "fecha_fin",
    "fecha_pago",
    "dias_laborados",
    # Devengos
    "salario_base",
    "auxilio_transporte",
    "otros_devengos",
    "horas_extras_diurnas",
    "horas_extras_nocturnas",
    "recargo_nocturno_horas",
    "recargo_festivo_horas",
    "valor_horas_extras",
    # Deducciones
    "salud_empleado",
    "pension_empleado",
    "prestamos",
    "descuentos_operativos",
    # Totales, notas y estado
    "observaciones",
    "neto_pagar",
    "anulado",
)

_DEVENGO_DETAIL_TRAVERSALS = (
    "empleado__id",
    "empleado__uuid",
    "empleado__tipo_documento",
    "empleado__numero_documento",
    "empleado__primer_nombre",
    "empleado__primer_apellido",
    "contrato__id",
    "contrato__uuid",
    "contrato__tipo",
    "contrato__salario_mensual",
)


# ==============================================================================
# SELECTOR CLASSES - Organizadas por modelo
# ==============================================================================


class EmpleadoSelector:
    """Read-only selectors para modelo Empleado."""

    @staticmethod
    def buscar_por_documento(numero_documento: str, excluir_uuid=None) -> list[dict]:
        """Colaboradores con ese numero de documento (cualquier tipo), para avisar de un
        duplicado mientras se llena el formulario. `excluir_uuid`: el que se esta editando."""
        numero = " ".join((numero_documento or "").split())
        if not numero:
            return []
        qs = Empleado.objects.filter(numero_documento__iexact=numero).only(
            "uuid", "tipo_documento", "primer_nombre", "primer_apellido", "estado"
        )
        if excluir_uuid:
            try:
                qs = qs.exclude(uuid=uuid_mod.UUID(str(excluir_uuid)))
            except ValueError:
                pass
        return [
            {
                "uuid": str(e.uuid),
                "tipo_documento": e.tipo_documento,
                "nombre": e.nombre_completo,
                "estado": e.estado,
            }
            for e in qs[:5]
        ]

    @staticmethod
    def get_list(search: str = None, sede_ids=None, area_ids=None):
        """
        QuerySet optimizado para LISTAR Empleados.
        Anota estados secuenciales para logica de botones UI.

        [OSF Fase F7] `sede_ids`/`area_ids=None` (default) no restringe -
        comportamiento identico al de antes de esta fase. El 100% de los
        Empleado reales tiene sede=NULL/area=NULL hoy (verificado
        empiricamente) - un registro sin sede/area queda visible para todos
        los alcances (filtro NULL-safe), para no ocultar datos existentes.
        """
        has_contract = Contrato.objects.filter(
            empleado_id=OuterRef("pk"), activo=True, estado="ACTIVO"
        )

        has_payroll = Devengo.objects.filter(empleado_id=OuterRef("pk"), anulado=False)

        contrato_activo_uuid = Subquery(
            Contrato.objects.filter(
                empleado_id=OuterRef("pk"),
                activo=True,
                estado="ACTIVO",
            ).values("uuid")[:1]
        )

        cargo = Subquery(
            Contrato.objects.filter(
                empleado_id=OuterRef("pk"),
                activo=True,
                estado="ACTIVO",
            ).values("cargo")[:1]
        )

        qs = (
            Empleado.objects.all()
            .annotate(
                tiene_contrato_activo=Exists(has_contract),
                tiene_nominas_registradas=Exists(has_payroll),
                contrato_activo_uuid=contrato_activo_uuid,
                cargo=cargo,
            )
            .select_related("sede", "area")
            .only(*EMPLEADO_LIST_FIELDS, *_SEDE_AREA_TRAVERSALS)
        )

        if sede_ids is not None:
            qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))
        if area_ids is not None:
            qs = qs.filter(Q(area_id__isnull=True) | Q(area_id__in=area_ids))

        if search:
            qs = qs.filter(
                Q(numero_documento__icontains=search)
                | Q(primer_nombre__icontains=search)
                | Q(primer_apellido__icontains=search)
                | Q(segundo_nombre__icontains=search)
                | Q(segundo_apellido__icontains=search)
            )

        return qs.order_by("-fecha_ingreso", "id")

    @staticmethod
    def get_detail(empleado_uuid, sede_ids=None, area_ids=None):
        """QuerySet optimizado para DETALLE de Empleado.

        [OSF Fase F13] `sede_ids`/`area_ids=None` (default) no restringen -
        mismo criterio NULL-safe de F7 (get_list). Antes de esta fase,
        `EmpleadoViewSet.get_object()` (retrieve/update/partial_update/
        destroy, via get_qs_detail() generico) solo filtraba por empresa_id -
        mismo gap que F11/F13(gastos/cotizaciones/inventario/proyectos)
        encontraron y corrigieron.
        """
        qs = (
            Empleado.objects.filter(uuid=empleado_uuid)
            .select_related("sede", "area")
            .only(*EMPLEADO_DETAIL_FIELDS, *_EMPLEADO_DETAIL_TRAVERSALS)
        )
        if sede_ids is not None:
            qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))
        if area_ids is not None:
            qs = qs.filter(Q(area_id__isnull=True) | Q(area_id__in=area_ids))
        return qs.get()

    @staticmethod
    def get_by_id(empleado_id: int):
        """Obtiene un empleado por PK interno solo para payloads validados."""
        return Empleado.objects.filter(pk=empleado_id).only("id", "uuid", "estado").get()

    @staticmethod
    def get_empleados_activos():
        """Retorna todos los empleados activos."""
        return Empleado.objects.filter(estado="ACTIVO").only(
            "id",
            "uuid",
            "numero_documento",
            "primer_nombre",
            "segundo_nombre",
            "primer_apellido",
            "segundo_apellido",
        )

    @staticmethod
    def get_empleados_sin_contrato():
        """Retorna empleados activos que NO tienen un contrato vigente."""
        has_contract = Contrato.objects.filter(
            empleado_id=OuterRef("pk"), activo=True, estado="ACTIVO"
        )
        return (
            Empleado.objects.filter(estado="ACTIVO")
            .annotate(tiene_contrato_activo=Exists(has_contract))
            .filter(tiene_contrato_activo=False)
            .only(
                "id",
                "uuid",
                "numero_documento",
                "primer_nombre",
                "segundo_nombre",
                "primer_apellido",
                "segundo_apellido",
            )
        )

    @classmethod
    def get_disponibles_para_periodo(cls, fecha_inicio, fecha_fin):
        """
        Retorna los empleados de la empresa con contrato activo que NO
        tienen nominas registradas (no anuladas) solapadas con el rango dado.
        """
        if isinstance(fecha_inicio, str):
            fecha_inicio = date.fromisoformat(fecha_inicio)
        if isinstance(fecha_fin, str):
            fecha_fin = date.fromisoformat(fecha_fin)

        start_month = fecha_inicio.strftime("%Y-%m")
        end_month = fecha_fin.strftime("%Y-%m")

        solapados = (
            Devengo.objects.filter(anulado=False)
            .filter(
                Q(fecha_inicio__lte=fecha_fin, fecha_fin__gte=fecha_inicio)
                | Q(
                    Q(fecha_inicio__isnull=True) | Q(fecha_fin__isnull=True),
                    periodo_mes__gte=start_month,
                    periodo_mes__lte=end_month,
                )
            )
            .values_list("empleado_id", flat=True)
        )

        has_contract = Contrato.objects.filter(
            empleado_id=OuterRef("pk"), activo=True, estado="ACTIVO"
        )

        return (
            Empleado.objects.filter(estado="ACTIVO")
            .annotate(tiene_contrato_activo=Exists(has_contract))
            .filter(tiene_contrato_activo=True)
            .exclude(id__in=solapados)
            .only("id", "uuid", "primer_nombre", "primer_apellido", "numero_documento")
        )

    @staticmethod
    def get_empleados_pendientes_para_periodo(periodo, search: str = None):
        """
        Fuente unica de "empleados pendientes" de un PeriodoNomina especifico
        (mision auditoria nomina FASE 4/6/15, 2026-09-10): empleados ACTIVOS
        con contrato ACTIVO que todavia NO tienen un Devengo (no anulado)
        vinculado a ESTE periodo. A diferencia de get_disponibles_para_periodo()
        (que mira solapamiento de fechas para decidir elegibilidad ANTES de
        preliquidar), este metodo mira el estado REAL del periodo DESPUES de
        preliquidar -- es lo que responde "a quien le falta liquidar" y lo que
        bloquea el cierre en PeriodoNominaBusinessService.cerrar_periodo().

        `search` (PLAN_REDISENO_UX_NOMINA, F2): filtro server-side opcional
        por nombre/apellido/documento -- el frontend nunca debe implementar
        su propia busqueda local sobre esta lista.
        """
        tiene_devengo_en_periodo = Devengo.objects.filter(
            empleado_id=OuterRef("pk"),
            periodo_id=periodo.id,
            anulado=False,
        )
        has_contract = Contrato.objects.filter(
            empleado_id=OuterRef("pk"),
            activo=True,
            estado="ACTIVO",
        )
        qs = (
            Empleado.objects.filter(
                estado="ACTIVO",
            )
            .annotate(
                tiene_contrato_activo=Exists(has_contract),
                tiene_devengo_en_periodo=Exists(tiene_devengo_en_periodo),
                # FASE 11: la tabla de pendientes muestra cargo/tipo de contrato,
                # nunca IDs tecnicos -- se anotan aqui para evitar N+1 en el
                # endpoint (un solo query, no un fetch de Contrato por empleado).
                contrato_uuid=Subquery(has_contract.values("uuid")[:1]),
                contrato_cargo=Subquery(has_contract.values("cargo")[:1]),
                contrato_tipo=Subquery(has_contract.values("tipo")[:1]),
            )
            .filter(
                tiene_contrato_activo=True,
                tiene_devengo_en_periodo=False,
            )
        )
        if search:
            qs = qs.filter(
                Q(primer_nombre__icontains=search)
                | Q(primer_apellido__icontains=search)
                | Q(segundo_nombre__icontains=search)
                | Q(segundo_apellido__icontains=search)
                | Q(numero_documento__icontains=search)
            )
        return qs.only(
            "id",
            "uuid",
            "primer_nombre",
            "primer_apellido",
            "numero_documento",
            "fecha_ingreso",
        ).order_by("primer_apellido", "primer_nombre")


class ContratoSelector:
    """Read-only selectors para modelo Contrato."""

    @staticmethod
    def get_list(search: str = None, empleado_id: int = None):
        """QuerySet optimizado para LISTAR Contratos."""
        qs = (
            aplicar_ejercicio_solapado(Contrato.objects.all(), "fecha_inicio", "fecha_fin")
            .select_related("empleado")
            .only(*CONTRATO_LIST_FIELDS, *_CONTRATO_LIST_EMPLEADO_TRAVERSALS)
        )

        if empleado_id:
            qs = qs.filter(empleado_id=empleado_id)

        if search:
            qs = qs.filter(
                Q(cargo__icontains=search)
                | Q(empleado__primer_nombre__icontains=search)
                | Q(empleado__primer_apellido__icontains=search)
            )

        return qs.order_by("-fecha_inicio", "id")

    @staticmethod
    def get_detail(contrato_uuid):
        """QuerySet optimizado para DETALLE de Contrato."""
        return (
            Contrato.objects.filter(uuid=contrato_uuid)
            .select_related("empleado")
            .only(*CONTRATO_DETAIL_FIELDS, *_CONTRATO_DETAIL_TRAVERSALS)
            .get()
        )

    @staticmethod
    def get_by_id(contrato_id: int):
        """Obtiene un contrato por PK interno solo para payloads validados."""
        return (
            Contrato.objects.filter(pk=contrato_id)
            .select_related("empleado")
            .only(*CONTRATO_DETAIL_FIELDS, *_CONTRATO_DETAIL_TRAVERSALS)
            .get()
        )

    @staticmethod
    def get_activo_for_empleado(empleado_id: int):
        """Retorna el contrato activo del empleado ."""
        return (
            Contrato.objects.filter(
                empleado_id=empleado_id,
                estado="ACTIVO",
                activo=True,
            )
            .select_related("empleado")
            .only(*CONTRATO_DETAIL_FIELDS, *_CONTRATO_DETAIL_TRAVERSALS)
            .first()
        )


class DevengoSelector:
    """Read-only selectors para modelo Devengo (Nomina)."""

    @staticmethod
    def get_list(search: str = None, empleado_id: int = None, periodo_mes: str = None):
        """QuerySet optimizado para LISTAR Devengos/Nominas."""
        qs = (
            aplicar_ejercicio_mes(Devengo.objects.all(), "periodo_mes")
            .select_related("empleado", "contrato")
            .only(*DEVENGO_LIST_FIELDS, *_DEVENGO_LIST_TRAVERSALS)
        )

        if empleado_id:
            qs = qs.filter(empleado_id=empleado_id)

        if periodo_mes:
            qs = qs.filter(periodo_mes=periodo_mes)

        if search:
            qs = qs.filter(
                Q(periodo_mes__icontains=search)
                | Q(empleado__primer_nombre__icontains=search)
                | Q(empleado__primer_apellido__icontains=search)
            )

        return qs.order_by("-fecha_pago", "-periodo_mes", "id")

    @staticmethod
    def get_by_periodo(periodo_id: int):
        """
        FASE 17 (mision auditoria nomina, correccion arquitectonica 2026-09-10):
        tab "Liquidados" de un PeriodoNomina especifico -- Devengo (no anulados)
        vinculados a ESE periodo, con datos humanos de presentacion (nunca solo
        UUID/PK). Complementa EmpleadoSelector.get_empleados_pendientes_para_
        periodo() -- juntos responden "quien ya se liquido" y "a quien le falta".
        """
        return (
            Devengo.objects.filter(
                periodo_id=periodo_id,
                anulado=False,
            )
            .select_related("empleado", "contrato")
            .only(*DEVENGO_LIST_FIELDS, *_DEVENGO_LIST_TRAVERSALS)
            .order_by("empleado__primer_apellido", "empleado__primer_nombre")
        )

    @staticmethod
    def get_detail(devengo_uuid):
        """QuerySet optimizado para DETALLE de Devengo."""
        return (
            Devengo.objects.filter(uuid=devengo_uuid)
            .select_related("empleado", "contrato")
            .only(*DEVENGO_DETAIL_FIELDS, *_DEVENGO_DETAIL_TRAVERSALS)
            .get()
        )

    @staticmethod
    def get_historial(empleado_id: int, search: str = None):
        """QuerySet optimizado para HISTORIAL de Nominas de un empleado."""
        qs = (
            Devengo.objects.filter(empleado_id=empleado_id)
            .select_related("empleado", "contrato")
            .only(*DEVENGO_LIST_FIELDS, *_DEVENGO_LIST_TRAVERSALS)
        )

        if search:
            qs = qs.filter(Q(periodo_mes__icontains=search) | Q(fecha_pago__icontains=search))

        return qs.order_by("-fecha_pago", "-periodo_mes", "id")

    @staticmethod
    def exists_for_periodo(empleado_id: int, periodo_mes: str) -> bool:
        """Indica si ya hay nomina vigente para un empleado y periodo."""
        return (
            Devengo.objects.filter(
                empleado_id=empleado_id,
                periodo_mes=periodo_mes,
                anulado=False,
            )
            .only("id")
            .exists()
        )

    # Rediseño UI de Empleados (2026-10-29, Fase C): estado_pago solo distingue
    # PENDIENTE/APROBADO/PAGADO; "enviada al Admin" y "devuelta con novedad" viven en la
    # SolicitudAprobacion individual. (etiqueta, clase erp-badge, icono)
    REVISION_ESTADOS = {
        "BORRADOR": ("Borrador", "", "bi-pencil"),
        "EN_REVISION": (
            "Pendiente de aprobación del Admin",
            "erp-badge--pending",
            "bi-hourglass-split",
        ),
        "DEVUELTO": ("Devuelta con novedad", "erp-badge--danger", "bi-exclamation-triangle-fill"),
        "APROBADO": ("Aprobada: falta pagar", "erp-badge--info", "bi-hand-thumbs-up"),
        "PAGADO": ("Pagada", "erp-badge--ok", "bi-cash-coin"),
        "ANULADO": ("Anulada", "erp-badge--danger", "bi-x-octagon-fill"),
    }

    @staticmethod
    def revision_por_devengo(devengos) -> dict:
        """
        {devengo.id: {estado, etiqueta, clase, icono, comentario, fecha}} con el estado del ciclo
        de aprobacion de cada nomina individual: BORRADOR (sin enviar), EN_REVISION (solicitud
        PENDIENTE), DEVUELTO (la ultima solicitud fue devuelta: trae el comentario del Admin),
        APROBADO, PAGADO o ANULADO. Una sola consulta a approvals para todo el lote.
        """
        from apps.approvals.models import SolicitudAprobacion

        devengos = list(devengos)
        ultimas = {}
        if devengos:
            solicitudes = (
                SolicitudAprobacion.objects.filter(
                    tipo_documento=SolicitudAprobacion.TipoDocumento.PAGO_NOMINA_INDIVIDUAL,
                    objeto_uuid__in=[d.uuid for d in devengos],
                )
                .only(
                    "objeto_uuid",
                    "estado",
                    "comentario_devolucion",
                    "fecha_envio",
                    "fecha_decision",
                )
                .order_by("objeto_uuid", "-fecha_envio", "-id")
            )
            for s in solicitudes:
                ultimas.setdefault(s.objeto_uuid, s)

        resultado = {}
        for d in devengos:
            sol = ultimas.get(d.uuid)
            comentario, fecha = "", None
            if d.anulado:
                estado = "ANULADO"
            elif d.estado_pago in ("APROBADO", "PAGADO"):
                estado = d.estado_pago
            elif sol and sol.estado == SolicitudAprobacion.Estado.PENDIENTE:
                estado, fecha = "EN_REVISION", sol.fecha_envio
            elif sol and sol.estado == SolicitudAprobacion.Estado.DEVUELTA_CORRECCION:
                estado = "DEVUELTO"
                comentario, fecha = sol.comentario_devolucion, sol.fecha_decision
            else:
                estado = "BORRADOR"
            etiqueta, clase, icono = DevengoSelector.REVISION_ESTADOS[estado]
            resultado[d.id] = {
                "estado": estado,
                "etiqueta": etiqueta,
                "clase": clase,
                "icono": icono,
                "comentario": comentario,
                "fecha": fecha,
            }
        return resultado

    @staticmethod
    def get_ultima_for_empleado(empleado_id: int):
        """Retorna la ultima nomina vigente del empleado ."""
        return (
            Devengo.objects.filter(
                empleado_id=empleado_id,
                anulado=False,
            )
            .select_related("empleado", "contrato")
            .only(*DEVENGO_LIST_FIELDS, *_DEVENGO_LIST_TRAVERSALS)
            .order_by("-fecha_pago", "-periodo_mes")
            .first()
        )


class NominaSummarySelector:
    """Selector para resumenes analiticos de nomina."""

    @staticmethod
    def get_summary():
        """Calcula analitica para el panel superior (resumen de nomina)."""
        hoy = fecha_referencia()
        mes_actual = hoy.strftime("%Y-%m")

        # G5-02: "con nomina pagada" = colaboradores DISTINTOS con devengo PAGADO (con quincenas
        # un colaborador tiene varios devengos; uno en borrador o aprobado no cuenta como pagado).
        # Si el mes en curso no tiene nada pagado se muestra el ultimo mes con pagos y se marca.
        pagados = Devengo.objects.filter(anulado=False, estado_pago="PAGADO")
        mes_ref = mes_actual
        if not pagados.filter(periodo_mes=mes_actual).exists():
            ultimo = pagados.order_by("-periodo_mes").values_list("periodo_mes", flat=True).first()
            mes_ref = ultimo or mes_actual
        qs_mes = Devengo.objects.filter(periodo_mes=mes_actual, anulado=False).only(
            "id", "neto_pagar"
        )
        qs_pagado = pagados.filter(periodo_mes=mes_ref)

        totales = qs_pagado.aggregate(
            total_neto=Coalesce(Sum("neto_pagar"), Decimal("0.00")),
            count_pagos=Count("empleado_id", distinct=True),
        )

        # Nomina atrasada: ya no hay un periodo que cubra hasta hoy.
        ultimo_periodo = PeriodoNomina.objects.order_by("-fecha_fin").only("fecha_fin").first()
        atrasada = bool(ultimo_periodo and ultimo_periodo.fecha_fin < hoy)

        qs_emp = Empleado.objects.all().only("id", "estado")
        activos = qs_emp.filter(estado="ACTIVO").count()
        retirados = qs_emp.filter(estado="RETIRADO").count()
        total = qs_emp.count()

        return {
            "total_empleados": total,
            "empleados_activos": activos,
            "empleados_retirados": retirados,
            "total_nomina_mes": str(totales["total_neto"]),
            "empleados_pagados": totales["count_pagos"],
            "mes_referencia": mes_ref,
            "mes_referencia_es_ultimo_pagado": mes_ref != mes_actual,
            "nomina_atrasada": atrasada,
            "nomina_atrasada_detalle": (
                f"El ultimo periodo de nomina termino el {ultimo_periodo.fecha_fin:%d/%m/%Y}: "
                f"falta abrir el periodo en curso."
                if atrasada
                else ""
            ),
            # Distintos: con quincenas un empleado tiene varios devengos en el mes.
            "empleados_con_devengo": qs_mes.values("empleado_id").distinct().count(),
        }


PERIODO_NOMINA_LIST_FIELDS = (
    "id",
    "uuid",
    "periodo_mes",
    "fecha_inicio",
    "fecha_fin",
    "fecha_pago",
    "estado",
    "fecha_pago_real",
    "created_at",
)


class PeriodoNominaSelector:
    """Read-only selectors para PeriodoNomina."""

    @staticmethod
    def get_list(estado: str = None):
        """
        mision auditoria nomina "correccion arquitectonica" (2026-09-10),
        FASE 23: el historico (lista de periodos) debe mostrar Empleados y
        Total Neto de un vistazo, no solo tras entrar a cada periodo -- se
        anota via agregacion (una sola query, sin N+1 por fila de tabla).

        PLAN_REDISENO_UX_NOMINA (F2): agrega `pendientes_count` por fila --
        antes solo existia dentro de get_resumen() de un periodo individual,
        obligando a abrir cada periodo para saber a quien le falta liquidar.
        Los elegibles (empleado ACTIVO + contrato ACTIVO) son el mismo
        universo para todos los periodos de la empresa, asi que se resuelven
        con una unica subquery escalar (sin N+1 por fila).
        """
        qs = aplicar_ejercicio_mes(PeriodoNomina.objects.all(), "periodo_mes").only(
            *PERIODO_NOMINA_LIST_FIELDS
        )
        if estado:
            qs = qs.filter(estado=estado)

        elegibles_qs = (
            Empleado.objects.filter(estado="ACTIVO")
            .annotate(
                tiene_contrato_activo=Exists(
                    Contrato.objects.filter(
                        empleado_id=OuterRef("pk"),
                        activo=True,
                        estado="ACTIVO",
                    )
                )
            )
            .filter(tiene_contrato_activo=True)
            .order_by()
            .annotate(_grupo=Value(1))
            .values("_grupo")
            .annotate(total=Count("pk"))
            .values("total")
        )

        qs = qs.annotate(
            empleados_count=Count("devengos", filter=Q(devengos__anulado=False), distinct=True),
            total_neto_periodo=Coalesce(
                Sum("devengos__neto_pagar", filter=Q(devengos__anulado=False)), Decimal("0.00")
            ),
            elegibles_count=Coalesce(
                Subquery(elegibles_qs[:1], output_field=IntegerField()), Value(0)
            ),
        ).annotate(
            pendientes_count=Greatest(F("elegibles_count") - F("empleados_count"), Value(0)),
        )
        return qs.order_by("-periodo_mes", "-id")

    @staticmethod
    def get_detail(periodo_uuid):
        return (
            PeriodoNomina.objects.filter(uuid=periodo_uuid)
            .select_related("creado_por", "aprobado_por", "pagado_por")
            .get()
        )

    @staticmethod
    def get_by_id(periodo_id: int):
        """PK lookup solo para orquestacion interna (payloads ya validados)."""
        return PeriodoNomina.objects.filter(pk=periodo_id).get()

    @staticmethod
    def get_resumen(periodo_id: int) -> dict:
        """
        Resumen agregado para la pantalla de revision (FASE 9 de la mision
        nomina): total devengado, total deducciones, total neto, y conteo
        de empleados incluidos -- calculado SOLO sobre Devengo no anulados
        del periodo (Devengo sigue siendo la fuente de verdad del calculo
        individual, este selector solo agrega, nunca recalcula).

        WARNING [mision auditoria nomina FASE 6/9/15, 2026-09-10]: agrega
        'pendientes' (conteo, via EmpleadoSelector.get_empleados_pendientes_
        para_periodo()) -- antes esta pantalla no mostraba a quien le faltaba
        liquidar, que es exactamente lo que PeriodoNominaBusinessService.
        cerrar_periodo() ahora bloquea.
        """
        qs = Devengo.objects.filter(periodo_id=periodo_id, anulado=False).only(
            "id",
            "salario_base",
            "auxilio_transporte",
            "otros_devengos",
            "valor_horas_extras",
            "salud_empleado",
            "pension_empleado",
            "prestamos",
            "descuentos_operativos",
            "neto_pagar",
        )
        agregados = qs.aggregate(
            total_devengado=Coalesce(
                Sum("salario_base")
                + Sum("auxilio_transporte")
                + Sum("otros_devengos")
                + Sum("valor_horas_extras"),
                Decimal("0.00"),
            ),
            total_deducciones=Coalesce(
                Sum("salud_empleado")
                + Sum("pension_empleado")
                + Sum("prestamos")
                + Sum("descuentos_operativos"),
                Decimal("0.00"),
            ),
            total_neto=Coalesce(Sum("neto_pagar"), Decimal("0.00")),
            empleados_incluidos=Count("id"),
        )
        resultado = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in agregados.items()}

        # mision "Periodos de Nomina" seccion 15-19 (2026-09-11): costo real
        # de la empresa = devengado + aportes patronales (EPS/pension/ARL/
        # parafiscales), NUNCA solo el neto pagado al empleado. Import local
        # para evitar import circular (business_service ya importa este
        # modulo a nivel de archivo).
        from apps.empleados.services.business_service import NominaCalculationService

        desglose_aportes = {
            "eps_patronal": Decimal("0.00"),
            "pension_patronal": Decimal("0.00"),
            "arl_patronal": Decimal("0.00"),
            "caja_compensacion": Decimal("0.00"),
            "icbf": Decimal("0.00"),
            "sena": Decimal("0.00"),
        }
        total_aportes = Decimal("0.00")
        qs_aportes = (
            Devengo.objects.filter(periodo_id=periodo_id, anulado=False)
            .select_related("empleado", "contrato")
            .only(
                "id",
                "dias_laborados",
                "empleado__nivel_riesgo_arl",
                "contrato__tipo",
                "contrato__plantilla_snapshot",
            )
        )
        for devengo in qs_aportes:
            aportes = NominaCalculationService.calcular_aportes_patronales(
                ibc=NominaCalculationService.ibc_por_dias(devengo.dias_laborados),
                tipo_contrato=devengo.contrato.tipo,
                nivel_riesgo_arl=devengo.empleado.nivel_riesgo_arl,
                reglas=parametros_activos(devengo.contrato.tipo, devengo.contrato),
            )
            for k in desglose_aportes:
                desglose_aportes[k] += aportes[k]
            total_aportes += aportes["total_aportes_patronales"]

        resultado["aportes_patronales"] = {k: str(v) for k, v in desglose_aportes.items()}
        resultado["total_aportes_patronales"] = str(total_aportes)
        resultado["costo_total_empresa"] = str(
            Decimal(resultado["total_devengado"]) + total_aportes
        )

        periodo = PeriodoNomina.objects.filter(id=periodo_id).only("id").first()
        resultado["pendientes"] = (
            EmpleadoSelector.get_empleados_pendientes_para_periodo(periodo).count()
            if periodo
            else 0
        )
        # G5-01: el periodo avisa de nominas con fecha de pago posterior al retiro del colaborador.
        retirados = devengos_posteriores_al_retiro(Devengo.objects.filter(periodo_id=periodo_id))
        resultado["retirados_con_pago"] = len(retirados)
        resultado["retirados_con_pago_detalle"] = [
            f"{nombre}: retiro {retiro:%d/%m/%Y}, pago {pago:%d/%m/%Y}"
            for nombre, retiro, pago, _neto in retirados
        ]
        return resultado


def devengos_posteriores_al_retiro(devengos) -> list:
    """G5-01 / G7-02: devengos (no anulados) cuya fecha de pago es posterior al retiro del
    colaborador. Devuelve [(nombre, fecha_retiro, fecha_pago, neto), ...] ordenado por nombre."""
    filas = []
    for dev in devengos.filter(anulado=False, empleado__fecha_retiro__isnull=False).select_related(
        "empleado"
    ):
        if dev.fecha_pago and dev.fecha_pago > dev.empleado.fecha_retiro:
            filas.append(
                (
                    dev.empleado.nombre_completo,
                    dev.empleado.fecha_retiro,
                    dev.fecha_pago,
                    dev.neto_pagar or Decimal("0"),
                )
            )
    return sorted(filas, key=lambda f: (f[0], f[2]))


# Compatibilidad legacy - tuplas de campos por modelo
LIST_FIELDS = {
    "empleado": EMPLEADO_LIST_FIELDS,
    "contrato": CONTRATO_LIST_FIELDS,
    "devengo": DEVENGO_LIST_FIELDS,
}

DETAIL_FIELDS = {
    "empleado": EMPLEADO_DETAIL_FIELDS,
    "contrato": CONTRATO_DETAIL_FIELDS,
    "devengo": DEVENGO_DETAIL_FIELDS,
}
