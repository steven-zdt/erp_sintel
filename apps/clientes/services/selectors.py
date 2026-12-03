from decimal import Decimal

from django.db.models import Case, Count, DecimalField, IntegerField, Q, Sum, When

from apps.core.ejercicios import aplicar_ejercicio

from ..models import Cliente, ContactoCliente
from .vencimiento import anotar_vencimiento

LIST_FIELDS = (
    "id",
    "uuid",
    "tipo_persona",
    "tipo_documento",
    "numero_documento",
    "razon_social",
    "nombre_comercial",
    "regimen_tributario",
    "es_retenedor",
    "aplica_retefuente",
    "retefuente_porcentaje",
    "aplica_reteica",
    "reteica_porcentaje",
    "aplica_reteiva",
    "reteiva_porcentaje",
    "email",
    "telefono",
    "ciudad",
    "activo",
)

DETAIL_FIELDS = (
    "id",
    "tipo_persona",
    "tipo_documento",
    "numero_documento",
    "razon_social",
    "nombre_comercial",
    "regimen_tributario",
    "es_retenedor",
    "aplica_retefuente",
    "retefuente_porcentaje",
    "aplica_reteica",
    "reteica_porcentaje",
    "aplica_reteiva",
    "reteiva_porcentaje",
    "email",
    "telefono",
    "direccion",
    "ciudad",
    "activo",
    "observaciones",
    "dias_credito",
)

CONTACT_FIELDS = (
    "id",
    "cliente_id",
    "nombre_completo",
    "cargo",
    "email",
    "telefono",
    "activo",
    "is_principal",
    "es_representante_legal",
    "es_contacto_comercial",
)

_CLIENTE_TRAVERSALS = (
    "cliente__id",
    "cliente__razon_social",
)


class ClienteSelector:
    """Read-only optimized queries for Clientes."""

    @staticmethod
    def get_cliente_list(search: str = None, filters: dict = None):
        """Returns optimized queryset for list view with optional server-side filters."""
        qs = Cliente.objects.all().only(*LIST_FIELDS).order_by("razon_social")
        if search:
            qs = qs.filter(
                Q(razon_social__icontains=search)
                | Q(numero_documento__icontains=search)
                | Q(email__icontains=search)
                | Q(nombre_comercial__icontains=search)
            )
        if filters:
            tipo_persona = filters.get("tipo_persona")
            if tipo_persona:
                qs = qs.filter(tipo_persona=tipo_persona)
            es_retenedor = filters.get("es_retenedor")
            if es_retenedor is not None:
                qs = qs.filter(es_retenedor=es_retenedor)
            activo = filters.get("activo")
            if activo is not None:
                qs = qs.filter(activo=activo)
        return qs

    @staticmethod
    def get_kpis() -> dict:
        """Returns aggregate KPI counts in a single DB query."""
        return Cliente.objects.all().aggregate(
            total=Count("id"),
            activos=Count(Case(When(activo=True, then=1), output_field=IntegerField())),
            inactivos=Count(Case(When(activo=False, then=1), output_field=IntegerField())),
            juridicas=Count(
                Case(When(tipo_persona="JURIDICA", then=1), output_field=IntegerField())
            ),
            naturales=Count(
                Case(When(tipo_persona="NATURAL", then=1), output_field=IntegerField())
            ),
            retenedores=Count(Case(When(es_retenedor=True, then=1), output_field=IntegerField())),
        )

    @staticmethod
    def get_por_cobrar() -> dict:
        """Cartera pendiente: monto, clientes con deuda y cuanto de eso ya vencio.

        G2-01 (2026-11-07): misma fuente que los KPIs de la pestana Cartera
        (`CarteraSelector.get_cartera_kpis_facturas_venta`, base
        `ventas_cobrables()`): respeta el periodo de trabajo y nunca cuenta
        una nota credito como deuda aunque exista una fila fisica de Cartera.
        """
        kpis = CarteraSelector.get_cartera_kpis_facturas_venta()
        return {
            "monto": Decimal(kpis["pendiente_monto"]),
            "clientes": kpis["clientes_con_deuda"],
            "vencido": Decimal(kpis["vencido_monto"]),
        }

    @staticmethod
    def get_cliente_detail(pk: int):
        """Returns single cliente instance."""
        return Cliente.objects.filter(pk=pk).only(*DETAIL_FIELDS).first()

    @staticmethod
    def existe_documento(
        tipo_documento: str,
        numero_documento: str,
        exclude_uuid: str | None = None,
    ) -> bool:
        """
        Defensa-en-profundidad pre-DB: verifica si ya existe un Cliente con
        la clave compuesta (tipo_documento, numero_documento).

        - Normaliza el numero_documento antes de comparar.
        - exclude_uuid: UUID del registro actual al actualizar (evita falso positivo contra si mismo).
        - Zero Waste: solo carga 'id' mediante .only('id').exists().
        """
        import re

        num_norm = re.sub(r"[\s\.\-]", "", str(numero_documento or "")).upper()
        if not num_norm:
            return False
        qs = Cliente.objects.filter(
            tipo_documento=tipo_documento,
            numero_documento=num_norm,
        )
        if exclude_uuid:
            qs = qs.exclude(uuid=str(exclude_uuid))
        return qs.only("id").exists()

    @staticmethod
    def get_cliente_by_documento(tipo_documento: str, numero_documento: str):
        """Returns one cliente by legal document."""
        return (
            Cliente.objects.filter(
                tipo_documento=tipo_documento,
                numero_documento=numero_documento,
            )
            .only(
                "id",
                "uuid",
                "tipo_documento",
                "numero_documento",
                "razon_social",
                "nombre_comercial",
                "email",
                "telefono",
                "activo",
            )
            .first()
        )


class ContactoSelector:
    """Read-only optimized queries for Contactos de Cliente."""

    @staticmethod
    def get_contacto_list(cliente_id: int = None):
        """Returns optimized queryset for contacts."""
        qs = (
            ContactoCliente.objects.all()
            .select_related("cliente")
            .only(
                *CONTACT_FIELDS,
                *_CLIENTE_TRAVERSALS,
            )
            .order_by("-is_principal", "nombre_completo")
        )
        if cliente_id:
            qs = qs.filter(cliente_id=cliente_id)
        return qs


CARTERA_FIELDS = (
    "id",
    "uuid",
    "cliente_id",
    "numero_factura",
    "factura_uuid",
    "fecha_emision",
    "fecha_vencimiento",
    "valor_total",
    "valor_pagado",
    "saldo",
    "estado_pago",
    "observaciones",
)

_CARTERA_CLIENTE_TRAVERSALS = (
    "cliente__id",
    "cliente__uuid",
    "cliente__razon_social",
)


class CarteraSelector:
    """Read-only optimized queries for Cartera."""

    @staticmethod
    def get_notas(cartera_id: int):
        """Historial append-only de CarteraNota, mas reciente primero."""
        from ..models import CarteraNota

        return (
            CarteraNota.objects.filter(cartera_id=cartera_id)
            .select_related("usuario", "usuario__user")
            .only(
                "id",
                "uuid",
                "cartera_id",
                "tipo",
                "texto",
                "created_at",
                "usuario__id",
                "usuario__user__first_name",
                "usuario__user__last_name",
                "usuario__user__email",
            )
            .order_by("-created_at")
        )

    @staticmethod
    def get_cartera_list(cliente_id: int = None, estado_pago: str = None, search: str = None):
        """Returns optimized queryset for cartera list view."""
        from ..models import Cartera

        qs = (
            aplicar_ejercicio(Cartera.objects.all(), "fecha_emision")
            .select_related("cliente")
            .only(*CARTERA_FIELDS, *_CARTERA_CLIENTE_TRAVERSALS)
            .order_by("fecha_vencimiento", "numero_factura")
        )
        if cliente_id:
            qs = qs.filter(cliente_id=cliente_id)
        if estado_pago:
            qs = qs.filter(estado_pago=estado_pago)
        if search:
            qs = qs.filter(
                Q(numero_factura__icontains=search) | Q(cliente__razon_social__icontains=search)
            )
        return qs

    @staticmethod
    def get_cartera_detail(uuid):
        """Returns single cartera instance by uuid."""
        from ..models import Cartera

        return (
            Cartera.objects.filter(uuid=uuid)
            .select_related("cliente")
            .only(*CARTERA_FIELDS, *_CARTERA_CLIENTE_TRAVERSALS)
            .first()
        )

    @staticmethod
    def ventas_cobrables():
        """
        Facturas de venta que pueden ser una cuenta por cobrar: ni las notas credito (reducen la
        deuda, no la crean), ni las anuladas o rechazadas (no son un documento valido). Es la unica
        base del listado y de los KPIs de Cartera.
        """
        from apps.facturas.models import Factura

        # Periodo de trabajo de la peticion; fuera de una peticion, solo lo posterior al corte.
        return aplicar_ejercicio(
            Factura.objects.filter(naturaleza=Factura.Naturaleza.VENTA)
            .exclude(tipo=Factura.TipoFactura.NC)
            .exclude(estado__in=(Factura.Estado.ANULADA, Factura.Estado.RECHAZADA)),
            "fecha_emision",
            sin_contexto="corte",
        )

    @staticmethod
    def posibles_duplicados() -> list[dict]:
        """
        Grupos de facturas de la Cartera que parecen la misma: igual numero normalizado, o mismo
        cliente, total y fecha de emision. Solo lectura: avisa para que el operador revise.
        """
        from collections import defaultdict

        from django.utils import timezone

        from apps.facturas.services.duplicados import clave_numero

        filas = list(
            CarteraSelector.ventas_cobrables().values(
                "uuid", "numero", "receptor_nit", "total", "fecha_emision"
            )
        )
        grupos = defaultdict(list)
        for f in filas:
            grupos[("numero", clave_numero(f["numero"]))].append(f)
            dia = timezone.localtime(f["fecha_emision"]).date()
            grupos[("cliente_total_fecha", f["receptor_nit"], f["total"], dia)].append(f)
        return [
            {
                "criterio": clave[0],
                "facturas": [{"uuid": str(f["uuid"]), "numero": f["numero"]} for f in miembros],
            }
            for clave, miembros in grupos.items()
            if len(miembros) > 1
        ]

    @staticmethod
    def qs_list_facturas_venta(
        cliente_uuid=None,
        estado_pago: str = None,
        search: str = None,
        solo_vencidas: bool = False,
        solo_pendientes: bool = False,
        vence_desde=None,
        vence_hasta=None,
        ordering: str = None,
        emitidas_hasta=None,
    ):
        """
        Listado de facturas de VENTA (fuente de verdad para la pestaÃ±a Cartera).

        Plan de Cartera (Fase 3): `vence_desde`/`vence_hasta` acotan el vencimiento efectivo;
        `ordering` admite vencimiento, saldo (total), cliente y emision, con `-` para invertir.
        Sin `ordering`: lo pendiente primero (las vencidas con mas mora arriba), luego lo pagado.
        Mapeo de estados: Factura.NO_PAGADA -> SIN_PAGO, PAGO_PARCIAL -> PARCIAL.

        `solo_vencidas` (mision "Clientes + Cartera" seccion 40, 2026-09-11):
        filtra a facturas pendientes (no PAGADA) con `payment_due_date` en
        el pasado -- mismo criterio que `get_cartera_kpis_facturas_venta()`.
        """
        from django.db.models import (
            Case,
            CharField,
            IntegerField,
            OuterRef,
            Q,
            Subquery,
            Value,
            When,
        )
        from django.utils import timezone as tz

        from ..models import Cartera

        FACTURA_LIST_FIELDS = (
            "id",
            "uuid",
            "numero",
            "receptor_nit",
            "receptor_razon_social",
            "cliente_uuid",
            "total",
            "estado_pago",
            "fecha_emision",
            "payment_due_date",
        )

        qs = anotar_vencimiento(CarteraSelector.ventas_cobrables().only(*FACTURA_LIST_FIELDS))

        if cliente_uuid:
            qs = qs.filter(cliente_uuid=cliente_uuid)

        # REGRESION (2026-09-12, hallazgo C-1): registrar_abono() -- la unica
        # via autorizada de pago -- solo escribe Cartera.estado_pago, nunca
        # Factura.estado_pago. Filtrar/contar solo por Factura.estado_pago
        # hace que una factura pagada 100% via abono manual nunca aparezca
        # como PAGADA (ni salga de SIN_PAGO/PARCIAL/vencidas). Igual que
        # sin_pago_count/parcial_count (mas abajo), se anota el estado REAL
        # de Cartera cuando existe fila, con fallback a Factura.estado_pago
        # solo si esa factura nunca ha tenido un abono.
        cartera_estado_sq = Cartera.objects.filter(
            factura_uuid=OuterRef("uuid"),
        ).values("estado_pago")[:1]
        qs = qs.annotate(
            cartera_estado=Subquery(cartera_estado_sq, output_field=CharField(max_length=15)),
        )

        if estado_pago:
            mapa_inverso = {"SIN_PAGO": "NO_PAGADA", "PARCIAL": "PAGO_PARCIAL", "PAGADA": "PAGADA"}
            factura_estado_mapeado = mapa_inverso.get(estado_pago, estado_pago)
            qs = qs.filter(
                Q(cartera_estado=estado_pago)
                | Q(cartera_estado__isnull=True, estado_pago=factura_estado_mapeado)
            )

        if solo_pendientes:
            # Lo pagado sale de Cartera: manda la obligacion y, sin ella, el estado de la factura
            qs = qs.filter(
                Q(cartera_estado__in=("SIN_PAGO", "PARCIAL"))
                | Q(cartera_estado__isnull=True, estado_pago__in=("NO_PAGADA", "PAGO_PARCIAL"))
            )

        if solo_vencidas:
            qs = qs.filter(vence__lt=tz.localdate()).filter(
                Q(cartera_estado__in=("SIN_PAGO", "PARCIAL"))
                | Q(cartera_estado__isnull=True, estado_pago__in=("NO_PAGADA", "PAGO_PARCIAL"))
            )

        if search:
            qs = qs.filter(
                Q(numero__icontains=search)
                | Q(receptor_razon_social__icontains=search)
                | Q(receptor_nit__icontains=search)
            )

        if emitidas_hasta:
            qs = qs.filter(fecha_emision__date__lte=emitidas_hasta)
        if vence_desde:
            qs = qs.filter(vence__gte=vence_desde)
        if vence_hasta:
            qs = qs.filter(vence__lte=vence_hasta)

        orden_campos = {
            "vencimiento": "vence",
            "saldo": "total",
            "cliente": "receptor_razon_social",
            "emision": "fecha_emision",
        }
        if ordering:
            campo = orden_campos.get(ordering.lstrip("-"))
            if campo:
                prefijo = "-" if ordering.startswith("-") else ""
                return qs.order_by(f"{prefijo}{campo}", "-fecha_emision", "-id")

        pendiente = Case(
            When(
                Q(cartera_estado__in=("SIN_PAGO", "PARCIAL"))
                | Q(cartera_estado__isnull=True, estado_pago__in=("NO_PAGADA", "PAGO_PARCIAL")),
                then=Value(0),
            ),
            default=Value(1),
            output_field=IntegerField(),
        )
        return qs.annotate(_pendiente=pendiente).order_by(
            "_pendiente", "vence", "-fecha_emision", "-id"
        )

    @staticmethod
    def get_cartera_map_by_factura_uuids(factura_uuids: list) -> dict:
        """
        Bulk lookup (sin N+1) de Cartera por factura_uuid -- SSoT real de
        abonos (CarteraBusinessService.registrar_abono()). Usado para que
        el listado/KPIs de Cartera (Pull Model sobre Factura.VENTA) reflejen
        el monto REAL pagado cuando existe una Cartera para esa factura, en
        vez de inferirlo del enum Factura.estado_pago de 3 valores (que no
        distingue CUANTO se ha pagado de un pago parcial). Ver auditoria
        "Clientes + Cartera" 2026-09-11, AUDITORIA_FLUJO_CLIENTES.md.

        Returns dict keyed by str(factura_uuid):
          {'valor_pagado': Decimal, 'saldo': Decimal, 'estado_pago': str}
        """
        from django.db.models import Exists, Max, OuterRef, Q, Subquery

        from ..models import Cartera, PagoCliente, SoportePagoCartera

        if not factura_uuids:
            return {}
        # Grupo del ultimo pago vigente que tiene soporte (comprobante del correo confirmado)
        soporte_sq = (
            PagoCliente.objects.filter(cartera=OuterRef("pk"), monto__gt=0, estado="CONFIRMADO")
            .filter(Exists(SoportePagoCartera.objects.filter(grupo=OuterRef("grupo"))))
            .order_by("-fecha", "-id")
            .values("grupo")[:1]
        )
        # Fecha del ultimo pago confirmado y aun vigente (un reverso la quita). Los cobros
        # HISTORICOS no traen fecha real del comprobante: se marcan como aproximados.
        vigente = Q(cobros__monto__gt=0, cobros__estado="CONFIRMADO")
        rows = Cartera.objects.filter(factura_uuid__in=factura_uuids).annotate(
            soporte_grupo=Subquery(soporte_sq),
            ultimo_pago=Max("cobros__fecha", filter=vigente),
            ultimo_pago_historico=Max(
                "cobros__fecha", filter=vigente & Q(cobros__origen="HISTORICO")
            ),
        )
        return {
            str(r.factura_uuid): {
                "uuid": r.uuid,
                "valor_pagado": r.valor_pagado,
                "valor_retenciones": r.valor_retenciones,
                "saldo": r.saldo,
                "estado_pago": r.estado_pago,
                "fecha_ultimo_pago": r.ultimo_pago,
                "soporte_grupo": r.soporte_grupo,
                "ultimo_pago_aproximado": bool(r.ultimo_pago)
                and r.ultimo_pago == r.ultimo_pago_historico,
            }
            for r in rows
        }

    @staticmethod
    def get_cartera_kpis_facturas_venta() -> dict:
        """
        KPIs calculados sobre Factura.naturaleza=VENTA, con el saldo/estado
        REAL de Cartera cuando existe (Subquery, sin N+1) en vez del `total`
        completo / enum de 3 valores de la factura -- misma correccion que
        get_cartera_map_by_factura_uuids() pero para el agregado. Sin
        Cartera asociada, se usa el fallback anterior (factura nunca tocada
        por Cartera todavia).

        Mision "Clientes + Cartera" seccion 70 (2026-09-11): antes solo
        exponia pendiente/pagado: agrega desglose SIN_PAGO/PARCIAL/vencidas
        que la UI (centro de control) necesita mostrar por separado.
        """
        from decimal import Decimal

        from django.db.models import CharField, OuterRef, Subquery
        from django.db.models.functions import Coalesce
        from django.utils import timezone as tz

        from ..models import Cartera

        PENDIENTE = ("NO_PAGADA", "PAGO_PARCIAL")
        hoy = tz.localdate()

        cartera_saldo_sq = Cartera.objects.filter(
            factura_uuid=OuterRef("uuid"),
        ).values("saldo")[:1]
        cartera_estado_sq = Cartera.objects.filter(
            factura_uuid=OuterRef("uuid"),
        ).values("estado_pago")[:1]

        qs = anotar_vencimiento(CarteraSelector.ventas_cobrables()).annotate(
            cartera_saldo=Subquery(
                cartera_saldo_sq, output_field=DecimalField(max_digits=18, decimal_places=2)
            ),
            cartera_estado=Subquery(cartera_estado_sq, output_field=CharField(max_length=15)),
        )
        # REGRESION (2026-09-12, hallazgo C-1): pendiente_count/pagado_monto/
        # vencidas_count estaban gateados solo por Factura.estado_pago, que
        # registrar_abono() (la unica via autorizada de pago) nunca escribe.
        # Una factura pagada 100% solo via abono manual quedaba contada para
        # siempre como pendiente/vencida y su monto nunca entraba a
        # pagado_monto. Mismo patron de fallback que sin_pago_count/
        # parcial_count: preferir cartera_estado cuando existe fila Cartera.
        agg = qs.aggregate(
            pendiente_monto=Coalesce(
                Sum(
                    Case(
                        When(cartera_estado__in=("SIN_PAGO", "PARCIAL"), then="cartera_saldo"),
                        When(cartera_estado__isnull=True, estado_pago__in=PENDIENTE, then="total"),
                        output_field=DecimalField(max_digits=18, decimal_places=2),
                    )
                ),
                Decimal("0"),
            ),
            pendiente_count=Count(
                Case(
                    When(cartera_estado__in=("SIN_PAGO", "PARCIAL"), then=1),
                    When(cartera_estado__isnull=True, estado_pago__in=PENDIENTE, then=1),
                    output_field=IntegerField(),
                )
            ),
            pagado_monto=Coalesce(
                Sum(
                    Case(
                        When(cartera_estado="PAGADA", then="total"),
                        When(cartera_estado__isnull=True, estado_pago="PAGADA", then="total"),
                        output_field=DecimalField(max_digits=15, decimal_places=2),
                    )
                ),
                Decimal("0"),
            ),
            sin_pago_monto=Coalesce(
                Sum(
                    Case(
                        When(cartera_estado="SIN_PAGO", then="cartera_saldo"),
                        When(cartera_estado__isnull=True, estado_pago="NO_PAGADA", then="total"),
                        output_field=DecimalField(max_digits=18, decimal_places=2),
                    )
                ),
                Decimal("0"),
            ),
            parcial_monto=Coalesce(
                Sum(
                    Case(
                        When(cartera_estado="PARCIAL", then="cartera_saldo"),
                        When(cartera_estado__isnull=True, estado_pago="PAGO_PARCIAL", then="total"),
                        output_field=DecimalField(max_digits=18, decimal_places=2),
                    )
                ),
                Decimal("0"),
            ),
            total_count=Count("id"),
            sin_pago_count=Count(
                Case(
                    When(cartera_estado="SIN_PAGO", then=1),
                    When(cartera_estado__isnull=True, estado_pago="NO_PAGADA", then=1),
                    output_field=IntegerField(),
                )
            ),
            parcial_count=Count(
                Case(
                    When(cartera_estado="PARCIAL", then=1),
                    When(cartera_estado__isnull=True, estado_pago="PAGO_PARCIAL", then=1),
                    output_field=IntegerField(),
                )
            ),
            # Cuanto dinero hay en esas facturas vencidas (el mismo criterio que vencidas_count,
            # con el saldo real de Cartera cuando existe y el total de la factura si no).
            vencido_monto=Coalesce(
                Sum(
                    Case(
                        When(
                            cartera_estado__in=("SIN_PAGO", "PARCIAL"),
                            vence__lt=hoy,
                            then="cartera_saldo",
                        ),
                        When(
                            cartera_estado__isnull=True,
                            estado_pago__in=PENDIENTE,
                            vence__lt=hoy,
                            then="total",
                        ),
                        output_field=DecimalField(max_digits=18, decimal_places=2),
                    )
                ),
                Decimal("0"),
            ),
            clientes_con_deuda=Count(
                Case(
                    When(cartera_estado__in=("SIN_PAGO", "PARCIAL"), then="receptor_nit"),
                    When(
                        cartera_estado__isnull=True,
                        estado_pago__in=PENDIENTE,
                        then="receptor_nit",
                    ),
                ),
                distinct=True,
            ),
            vencidas_count=Count(
                Case(
                    When(
                        cartera_estado__in=("SIN_PAGO", "PARCIAL"),
                        vence__lt=hoy,
                        then=1,
                    ),
                    When(
                        cartera_estado__isnull=True,
                        estado_pago__in=PENDIENTE,
                        vence__lt=hoy,
                        then=1,
                    ),
                    output_field=IntegerField(),
                )
            ),
        )
        return {
            "pendiente_monto": str(agg["pendiente_monto"]),
            "pendiente_count": agg["pendiente_count"],
            "pagado_monto": str(agg["pagado_monto"]),
            "total_count": agg["total_count"],
            "sin_pago_count": agg["sin_pago_count"],
            "sin_pago_monto": str(agg["sin_pago_monto"]),
            "parcial_monto": str(agg["parcial_monto"]),
            "parcial_count": agg["parcial_count"],
            "vencidas_count": agg["vencidas_count"],
            "vencido_monto": str(agg["vencido_monto"]),
            "clientes_con_deuda": agg["clientes_con_deuda"],
            "posibles_duplicados": len(CarteraSelector.posibles_duplicados()),
        }

    # REM P3-05 (docs/remediation/REM-P3-05.md): get_cartera_kpis() (KPIs
    # agregados sobre el modelo Cartera) fue eliminado -- DEAD_CONFIRMED,
    # cero consumidores reales (grep repo-wide, solo su propia definicion).
    # El SSoT real y activo es get_cartera_kpis_facturas_venta() (arriba),
    # ya usado por clientes/api/viewsets.py:786. El modelo Cartera en si
    # sigue vivo y en uso real (CRUD de abonos, serializers, JS, templates,
    # tests) -- solo este metodo de KPIs agregados estaba huerfano, no se
    # tocÃ³ el resto de Cartera.


CUENTA_BANCARIA_FIELDS = (
    "id",
    "uuid",
    "cliente_id",
    "banco",
    "tipo_cuenta",
    "numero_cuenta",
    "numero_cuenta_normalizado",
    "titular",
    "activo",
    "observaciones",
)


_CUENTA_BANCARIA_CLIENTE_TRAVERSALS = (
    "cliente__id",
    "cliente__uuid",
    "cliente__razon_social",
    "cliente__nombre_comercial",
)


class ClienteCuentaBancariaSelector:
    """Read-only optimized queries for ClienteCuentaBancaria (LOOP 7, PLAN_BANCOS)."""

    @staticmethod
    def get_cuentas_list(cliente_id: int = None):
        """Returns optimized queryset of bank accounts, optionally scoped to one client."""
        from ..models import ClienteCuentaBancaria

        qs = (
            ClienteCuentaBancaria.objects.all()
            .select_related("cliente")
            .only(*CUENTA_BANCARIA_FIELDS, *_CUENTA_BANCARIA_CLIENTE_TRAVERSALS)
            .order_by("cliente", "-activo")
        )
        if cliente_id:
            qs = qs.filter(cliente_id=cliente_id)
        return qs

    @staticmethod
    def buscar_por_numero(numero_cuenta: str):
        """
        Resuelve un Cliente a partir de un numero de cuenta reportado en un
        extracto bancario (BAN-P1-01 / matching_service._cruzar_cuenta_exacta).
        Normaliza igual que el modelo (solo digitos) antes de comparar --
        nunca comparar numero_cuenta crudo, el formato varia por banco.
        """
        import re

        from ..models import ClienteCuentaBancaria

        num_norm = re.sub(r"\D", "", str(numero_cuenta or ""))
        if not num_norm:
            return None
        return (
            ClienteCuentaBancaria.objects.filter(
                numero_cuenta_normalizado=num_norm,
                activo=True,
            )
            .select_related("cliente")
            .only(*CUENTA_BANCARIA_FIELDS, *_CUENTA_BANCARIA_CLIENTE_TRAVERSALS)
            .first()
        )
