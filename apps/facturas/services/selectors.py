"""
FacturaSelectors — Consultas optimizadas (Zero Waste) para Facturas.

Responsabilidad única: Lectura y filtrado optimizado de datos.
No realiza mutaciones ni contiene lógica de negocio pesada.

Reglas SINTEL v3.5:
- Todos los métodos son @staticmethod.
- Uso estricto de .only() y select_related() para evitar N+1.
- SSoT para constantes de visualización (LIST_FIELDS, DETAIL_FIELDS).
"""

from decimal import Decimal
from typing import Any

from django.db.models import Count, DecimalField, Q, Sum
from django.db.models.functions import Coalesce
from django.http import HttpResponse

from apps.core.ejercicios import aplicar_ejercicio
from apps.facturas.models import Factura, FacturaAnexos

# --- Campos optimizados para alineación Serializers ↔ UI ---
# IMPORTANTE: estas constantes se usan en Meta.fields de serializers.
# NUNCA incluir notacion ORM de traversal (doble guion bajo ej: sede__nombre).
# Las traversals van INLINE en .only() dentro del selector, junto con select_related.
LIST_FIELDS = (
    "id",
    "uuid",
    "numero",
    "naturaleza",
    "origen",  # Facturas Hub FASE 7
    "source_system",  # Facturas Hub FASE 8
    "estado",
    "estado_pago",
    "dian_validation_desc",
    "fecha_emision",
    "fecha_vencimiento",
    "moneda",
    "subtotal",
    "impuestos",
    "total",
    "forma_pago",
    "medio_pago_codigo",
    "payment_due_date",
    "emisor_nit",
    "emisor_razon_social",
    "receptor_nit",
    "receptor_razon_social",
    "cliente_uuid",
    "proveedor_uuid",
    "cotizacion_uuid",
    "cotizacion_numero",
    "cufe",
    "qr_url",
    "sede_id",  # DT-SEDE-02: FK id (valido en Meta.fields y en .only())
    "modalidad_iva",  # IVA AIU (2026-11-18): insignia y filtro del listado
)

# Traversals ORM para .only() — NO incluir en LIST_FIELDS/DETAIL_FIELDS
# porque se usan directamente en serializer Meta.fields.
_SEDE_ONLY_TRAVERSALS = ("sede__nombre",)

DETAIL_FIELDS = (
    "id",
    "uuid",
    "numero",
    "prefijo",
    "consecutivo",
    "tipo",
    "estado",
    "estado_pago",
    "valor_pagado",  # PLAN_SSOT_PAGOS_FACTURACION.md Fase 3: botones Abonar/Pagar
    "naturaleza",
    "origen",  # Facturas Hub FASE 7
    "source_system",  # Facturas Hub FASE 8
    "categoria",
    "fecha_emision",
    "fecha_vencimiento",
    "emisor_nit",
    "emisor_razon_social",
    "emisor_direccion",
    "emisor_email",
    "emisor_telefono",
    "receptor_nit",
    "receptor_razon_social",
    "receptor_direccion",
    "receptor_email",
    "receptor_telefono",
    "moneda",
    "subtotal",
    "impuestos",
    "total",
    "forma_pago",
    "medio_pago_codigo",
    "payment_due_date",
    "cliente_uuid",
    "proveedor_uuid",
    "cotizacion_uuid",
    "cotizacion_numero",
    "cufe",
    "qr_url",
    "qr_code",
    # FST-375 (docs/.../PROMPT_IA_EDITORA_FACTURAS_VENTAS_FST375.md secc. 11):
    # datos de autorizacion DIAN -- ya existian en el modelo (poblados desde
    # el XML), pero el detalle nunca los exponia. Siempre solo lectura
    # (ver FacturaDetailSerializer.read_only_fields).
    "autorizacion_numero",
    "autorizacion_prefijo",
    "autorizacion_rango_desde",
    "autorizacion_rango_hasta",
    "autorizacion_vigencia_inicio",
    "autorizacion_vigencia_fin",
    "sede_id",  # DT-SEDE-02: FK id (valido en Meta.fields y en .only())
    "plantilla_snapshot",  # gobernanza: copia de las reglas con las que se cargo
    "created_at",
    "updated_at",
)

NOTA_CREDITO_ONLY_FIELDS = (
    "nota_credito__id",
    "nota_credito__uuid",
    "nota_credito__numero",
    "nota_credito__fecha_emision",
    "nota_credito__total",
    "nota_credito__motivo",
)

# Reverse OneToOne (OrdenCompra.factura_asociada, related_name=
# "orden_compra_origen") -- misma logica Bridge que compras/services/
# business_service.py: solo .only()/select_related() con el nombre de la
# relacion, sin importar el modelo OrdenCompra en este modulo.
ORDEN_COMPRA_ONLY_FIELDS = (
    "orden_compra_origen__id",
    "orden_compra_origen__uuid",
    "orden_compra_origen__consecutivo",
)

ANEXO_KEYS = {"ubl_xml", "application_response_xml"}
MAX_INLINE_BYTES = 2_000_000  # 2MB


class FacturaSelectors:
    """
    Selectores para la aplicación Facturas.
    """

    @staticmethod
    def qs_list(search: str | None = None, sede_ids=None):
        """
        QuerySet optimizado para listado (v3.5 Zero Waste).

        [OSF Fase F7] `sede_ids=None` (default) no restringe por sede -
        comportamiento identico al de antes de esta fase. Cuando se pasa
        (perfil con alcance SEDE/AREA), usa filter_by_scope_null_safe()
        (no filter_by_scope()): el 100% de las Facturas reales tiene
        sede=NULL hoy (verificado empiricamente en F7, el campo era
        puramente informativo) - un registro sin sede queda visible para
        todos los alcances, para no ocultar datos existentes al activar el
        filtrado. `Factura` no tiene campo `area` - nunca se filtra por el.
        """
        qs = Factura.objects.select_related("nota_credito", "sede").only(
            *LIST_FIELDS,
            *NOTA_CREDITO_ONLY_FIELDS,
            *_SEDE_ONLY_TRAVERSALS,
        )
        if sede_ids is not None:
            qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))
        if search:
            qs = qs.filter(
                Q(numero__icontains=search)
                | Q(cufe__icontains=search)
                | Q(receptor_razon_social__icontains=search)
                | Q(emisor_razon_social__icontains=search)
            )
        return aplicar_ejercicio(qs, "fecha_emision").order_by("-fecha_emision", "-id")

    @staticmethod
    def qs_detail(sede_ids=None):
        """
        QuerySet optimizado para detalle.

        [OSF Fase F11] `sede_ids=None` (default) no restringe - mismo
        criterio NULL-safe de F7 (qs_list). Antes de esta fase, `retrieve`
        (y el resto de acciones a nivel de objeto en FacturaViewSet) solo
        filtraban por `empresa_id`, nunca por alcance organizacional - un
        perfil con alcance=SEDE podia ver/editar/eliminar por UUID directo
        una Factura de otra sede aunque el listado (F7) ya se la ocultara.
        """
        # `orden_compra_origen` es el reverse accessor de compras.OrdenCompra:
        # solo existe cuando `compras` esta instalada (PLAN 2.1).
        relaciones = ["nota_credito", "sede"]
        only_fields = [*DETAIL_FIELDS, *NOTA_CREDITO_ONLY_FIELDS, *_SEDE_ONLY_TRAVERSALS]
        relaciones.append("orden_compra_origen")
        only_fields.extend(ORDEN_COMPRA_ONLY_FIELDS)
        qs = (
            Factura.objects.select_related(*relaciones)
            .prefetch_related("impuestos_desglosados")
            .only(*only_fields)
        )
        if sede_ids is not None:
            qs = qs.filter(Q(sede_id__isnull=True) | Q(sede_id__in=sede_ids))
        return qs

    @staticmethod
    def qs_pendientes_sincronizacion_venta(search: str | None = None):
        """
        PLAN_SINCRONIZACION_FACTURAS_VENTAS (FASE 4): Facturas de naturaleza
        VENTA, tipo FE (nunca NC/ND -- una nota no genera Venta propia),
        que TODAVIA no tienen ninguna Venta vinculada (`venta_origen`,
        reverse accessor del OneToOneField `Venta.factura_asociada`).

        La exclusion de vinculadas se hace aqui, en BD (`venta_origen__isnull`),
        NUNCA solo en el frontend -- regla explicita del plan (FASE 4/25).
        Es la base del panel de sincronizacion que decide que Ventas crear.
        Sin `ventas` instalada (PLAN 2.1) no existe el reverse accessor y
        ninguna factura puede estar vinculada todavia.
        """
        filtros = {"naturaleza": Factura.Naturaleza.VENTA, "tipo": Factura.TipoFactura.FE}
        filtros["venta_origen__isnull"] = True
        qs = Factura.objects.filter(**filtros).only(*LIST_FIELDS)
        if search:
            qs = qs.filter(
                Q(numero__icontains=search)
                | Q(cufe__icontains=search)
                | Q(receptor_razon_social__icontains=search)
                | Q(receptor_nit__icontains=search)
            )
        return qs.order_by("-fecha_emision", "-id")

    @staticmethod
    def qs_centros_costo():
        """
        QuerySet ligero para selección de centros de costo (v3.5 Zero Waste).
        Retorna los campos mínimos necesarios para el dropdown.
        """
        qs = Factura.objects.only("id", "uuid", "numero", "receptor_razon_social")
        return qs.order_by("-fecha_emision", "-id")

    @staticmethod
    def get_summary() -> dict[str, Any]:
        """
        Calcula resumen neto de facturación (Facturas - Notas Crédito).

        # WARNING: v3.7.1: Se corrige lógica para incluir facturas con NC
        y restar el total de la NC para obtener el valor neto real.
        """
        from apps.facturas.models import NotaCredito

        # Una factura ANULADA (p. ej. por una nota credito total) no cuenta ni en cantidad ni en
        # valor, y su nota tampoco: restarla dejaria el neto en negativo.
        base_filter = ~Q(estado=Factura.Estado.ANULADA)
        nc_filter = ~Q(factura__estado=Factura.Estado.ANULADA)
        anuladas = dict(
            aplicar_ejercicio(
                Factura.objects.filter(estado=Factura.Estado.ANULADA), "fecha_emision"
            )
            .order_by()
            .values_list("naturaleza")
            .annotate(n=Count("id"))
        )
        # 1. Agregación de Facturas (Bruto)
        ventas_f = aplicar_ejercicio(
            Factura.objects.filter(base_filter, naturaleza=Factura.Naturaleza.VENTA),
            "fecha_emision",
        ).aggregate(
            sub=Coalesce(Sum("subtotal", output_field=DecimalField()), Decimal("0.00")),
            imp=Coalesce(Sum("impuestos", output_field=DecimalField()), Decimal("0.00")),
            tot=Coalesce(Sum("total", output_field=DecimalField()), Decimal("0.00")),
            qty=Count("id"),
        )

        compras_f = aplicar_ejercicio(
            Factura.objects.filter(base_filter, naturaleza=Factura.Naturaleza.COMPRA),
            "fecha_emision",
        ).aggregate(
            sub=Coalesce(Sum("subtotal", output_field=DecimalField()), Decimal("0.00")),
            imp=Coalesce(Sum("impuestos", output_field=DecimalField()), Decimal("0.00")),
            tot=Coalesce(Sum("total", output_field=DecimalField()), Decimal("0.00")),
            qty=Count("id"),
        )

        # 2. Agregación de Notas Crédito (Reversiones)
        ventas_nc = aplicar_ejercicio(
            NotaCredito.objects.filter(nc_filter, factura__naturaleza=Factura.Naturaleza.VENTA),
            "fecha_emision",
        ).aggregate(
            sub=Coalesce(Sum("subtotal", output_field=DecimalField()), Decimal("0.00")),
            imp=Coalesce(Sum("impuestos", output_field=DecimalField()), Decimal("0.00")),
            tot=Coalesce(Sum("total", output_field=DecimalField()), Decimal("0.00")),
        )

        compras_nc = aplicar_ejercicio(
            NotaCredito.objects.filter(nc_filter, factura__naturaleza=Factura.Naturaleza.COMPRA),
            "fecha_emision",
        ).aggregate(
            sub=Coalesce(Sum("subtotal", output_field=DecimalField()), Decimal("0.00")),
            imp=Coalesce(Sum("impuestos", output_field=DecimalField()), Decimal("0.00")),
            tot=Coalesce(Sum("total", output_field=DecimalField()), Decimal("0.00")),
        )

        # 3. Desglose por estado de pago (PLAN_SSOT_PAGOS_FACTURACION.md, Fase 0): cantidad y
        # valor bruto (Factura.total, sin descontar NC -- igual que lo que ve cada fila de la
        # tabla) por cada estado, mas el saldo pendiente general. Sin NC_FILTER porque es por
        # Factura, no por naturaleza agregada; misma base_filter (sin ANULADA).
        por_estado = {
            (nat, edo): {"cantidad": n, "valor": v}
            for nat, edo, n, v in aplicar_ejercicio(
                # G4-01: una nota credito no es una factura por pagar ni pagada.
                Factura.objects.filter(base_filter).exclude(tipo=Factura.TipoFactura.NC),
                "fecha_emision",
            )
            .order_by()
            .values_list("naturaleza", "estado_pago")
            .annotate(
                n=Count("id"),
                v=Coalesce(Sum("total", output_field=DecimalField()), Decimal("0.00")),
            )
        }

        def _desglose_ventas_como_cartera() -> dict[str, Any]:
            """G3-02: las ventas se desglosan con la MISMA base que Cartera (sin notas credito
            ni anuladas; saldo real de lo pendiente, no el total de la factura)."""
            from apps.clientes.services.selectors import CarteraSelector  # import diferido

            k = CarteraSelector.get_cartera_kpis_facturas_venta()
            pagadas = k["total_count"] - k["pendiente_count"]
            estados = {
                Factura.EstadoPago.NO_PAGADA: {
                    "cantidad": k["sin_pago_count"],
                    "valor": Decimal(k["sin_pago_monto"]).quantize(Decimal("0.01")),
                },
                Factura.EstadoPago.PAGO_PARCIAL: {
                    "cantidad": k["parcial_count"],
                    "valor": Decimal(k["parcial_monto"]).quantize(Decimal("0.01")),
                },
                Factura.EstadoPago.PAGADA: {
                    "cantidad": pagadas,
                    "valor": Decimal(k["pagado_monto"]).quantize(Decimal("0.01")),
                },
            }
            return {
                "por_estado_pago": estados,
                "saldo_pendiente": Decimal(k["pendiente_monto"]).quantize(Decimal("0.01")),
            }

        def _desglose_pago(naturaleza: str) -> dict[str, Any]:
            if naturaleza == Factura.Naturaleza.VENTA:
                return _desglose_ventas_como_cartera()
            estados = {}
            saldo_pendiente = Decimal("0.00")
            for edo in Factura.EstadoPago.values:
                fila = por_estado.get((naturaleza, edo), {"cantidad": 0, "valor": Decimal("0.00")})
                estados[edo] = fila
                if edo != Factura.EstadoPago.PAGADA:
                    saldo_pendiente += fila["valor"]
            return {"por_estado_pago": estados, "saldo_pendiente": saldo_pendiente}

        return {
            "ventas": {
                "subtotal_neto": ventas_f["sub"] - ventas_nc["sub"],
                "impuestos_neto": ventas_f["imp"] - ventas_nc["imp"],
                "total_neto": ventas_f["tot"] - ventas_nc["tot"],
                "cantidad": ventas_f["qty"],
                "anuladas": anuladas.get(Factura.Naturaleza.VENTA, 0),
                **_desglose_pago(Factura.Naturaleza.VENTA),
            },
            "compras": {
                "subtotal_neto": compras_f["sub"] - compras_nc["sub"],
                "impuestos_neto": compras_f["imp"] - compras_nc["imp"],
                "total_neto": compras_f["tot"] - compras_nc["tot"],
                "cantidad": compras_f["qty"],
                "anuladas": anuladas.get(Factura.Naturaleza.COMPRA, 0),
                **_desglose_pago(Factura.Naturaleza.COMPRA),
            },
        }

    @staticmethod
    def obtener_anexo_xml(factura: Factura, tipo: str) -> tuple[HttpResponse | dict[str, Any], int]:
        """
        Obtiene anexo XML de una factura.
        """
        try:
            anexos = FacturaAnexos.objects.get(factura=factura)
        except FacturaAnexos.DoesNotExist:
            return {"error": "no_anexos", "message": "No hay anexos disponibles."}, 204

        if tipo == "ubl":
            xml_content = anexos.ubl_xml
            filename = f"factura_{factura.numero}_ubl.xml"
        elif tipo == "app":
            xml_content = anexos.application_response_xml
            filename = f"factura_{factura.numero}_app_response.xml"
        else:
            return {"error": "invalid_type", "message": "Tipo inválido."}, 400

        if not xml_content:
            return {"error": "no_xml", "message": "No hay XML disponible."}, 204

        xml_bytes = xml_content.encode("utf-8") if isinstance(xml_content, str) else xml_content

        if len(xml_bytes) > MAX_INLINE_BYTES:
            response = HttpResponse(xml_bytes, content_type="application/xml")
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            response["X-Content-Type-Options"] = "nosniff"
            return response, 200
        else:
            response = HttpResponse(xml_bytes, content_type="application/xml")
            response["X-Content-Type-Options"] = "nosniff"
            return response, 200


class CotizacionBridge:
    """
    Selector dinamico para resolver Cotizaciones vinculadas a Facturas.
    Integración con apps.cotizaciones sin acoplamiento circular.
    """

    @staticmethod
    def obtener_cotizacion_por_uuid(
        cotizacion_uuid: str,
        sede_ids=None,
    ) -> dict | None:
        """
        Resuelve Cotizacion a partir de uuid vinculado en Factura.
        Usa CotizacionSelector.get_detail_by_uuid() del servicio cotizaciones.

        Params:
          cotizacion_uuid: UUID de la cotizacion (viene de Factura.cotizacion_uuid)
          sede_ids: [OSF Fase F9] opcional, conjunto de sedes permitidas segun
            el OrganizationalScope de quien hace la peticion. Si se pasa
            (perfil con alcance SEDE/AREA), una Cotizacion cuya sede no este
            en el conjunto se trata como "no encontrada" (mismo criterio
            NULL-safe de F7: `Cotizacion.sede=None` SI es visible - el 100%
            de las Cotizaciones reales no tiene sede asignada hoy). `None`
            (default) no restringe - comportamiento identico al de antes de
            esta fase.

        Returns:
          dict con datos de Cotizacion o None si no existe (o no esta en el
          alcance organizacional del solicitante).
        """
        if not cotizacion_uuid:
            return None

        try:
            from apps.cotizaciones.services.selectors import CotizacionSelector

            cotizacion = CotizacionSelector.get_detail_by_uuid(uuid=cotizacion_uuid).first()

            if not cotizacion:
                return None

            # [OSF Fase F9] la cotizacion existe,
            # pero puede estar fuera del alcance organizacional de quien
            # pregunta - se trata igual que "no existe" (mismo criterio DSV
            # que las demas verificaciones de este bridge).
            if (
                sede_ids is not None
                and cotizacion.sede_id is not None
                and cotizacion.sede_id not in sede_ids
            ):
                return None

            return {
                "uuid": str(cotizacion.uuid),
                "numero_cotizacion": cotizacion.numero_cotizacion,
                "estado": cotizacion.estado,
                "fecha_emision": cotizacion.fecha_emision.isoformat()
                if cotizacion.fecha_emision
                else None,
                "fecha_vencimiento": cotizacion.fecha_vencimiento.isoformat()
                if cotizacion.fecha_vencimiento
                else None,
                "total_con_impuestos": float(cotizacion.total_con_impuestos)
                if cotizacion.total_con_impuestos
                else 0.0,
                "cliente_razon_social": cotizacion.destinatario_nombre or None,
            }
        except Exception as e:
            from logging import getLogger

            logger = getLogger(__name__)
            logger.warning(f"Error resolviendo cotizacion {cotizacion_uuid}: {e}")
            return None

    @staticmethod
    def exists_by_uuid(cotizacion_uuid: str, sede_ids=None) -> bool:
        """Valida existencia de cotizacion por UUID (y, si se pasa `sede_ids`,
        que este dentro del alcance organizacional del solicitante - F9)."""
        return CotizacionBridge.obtener_cotizacion_por_uuid(cotizacion_uuid, sede_ids) is not None


class ClienteBridge:
    """Bridge de lectura hacia Clientes para resolver cliente_uuid sin snapshots."""

    @staticmethod
    def obtener_cliente_por_uuid(cliente_uuid: str) -> dict | None:
        """Retorna informacion minima del cliente vinculado."""
        if not cliente_uuid:
            return None

        try:
            from apps.clientes.models import Cliente

            qs = Cliente.objects.only(
                "id",
                "uuid",
                "numero_documento",
                "razon_social",
                "nombre_comercial",
                "email",
                "telefono",
            )

            cliente = qs.filter(uuid=cliente_uuid).first()
            if not cliente:
                return None

            return {
                "uuid": str(cliente.uuid),
                "numero_documento": cliente.numero_documento,
                "razon_social": cliente.razon_social,
                "nombre_comercial": cliente.nombre_comercial,
                "email": cliente.email,
                "telefono": cliente.telefono,
                "contacto_comercial": ClienteBridge.contacto_comercial(cliente),
                "label": cliente.razon_social or cliente.numero_documento,
            }
        except Exception:
            return None

    @staticmethod
    def contacto_comercial(cliente) -> dict | None:
        """Contacto comercial activo del cliente (nombre y correo); None si no tiene."""
        contacto = cliente.contacto_comercial
        if not contacto:
            return None
        return {"nombre": contacto.nombre_completo, "email": contacto.email}

    @staticmethod
    def exists_by_uuid(cliente_uuid: str) -> bool:
        """Valida existencia del cliente por UUID."""
        return ClienteBridge.obtener_cliente_por_uuid(cliente_uuid) is not None


class ProveedorBridge:
    """Bridge de lectura hacia Proveedores para resolver proveedor_uuid sin snapshots."""

    @staticmethod
    def obtener_proveedor_por_uuid(proveedor_uuid: str) -> dict | None:
        """Retorna informacion minima del proveedor vinculado."""
        if not proveedor_uuid:
            return None

        try:
            from apps.proveedores.models import Proveedor

            qs = Proveedor.objects.only(
                "id",
                "uuid",
                "numero_documento",
                "digito_verificacion",
                "razon_social",
                "nombre_comercial",
                "email_contacto",
                "telefono_contacto",
            )

            proveedor = qs.filter(uuid=proveedor_uuid).first()
            if not proveedor:
                return None

            numero = proveedor.numero_documento
            if proveedor.digito_verificacion:
                numero = f"{numero}-{proveedor.digito_verificacion}"

            return {
                "uuid": str(proveedor.uuid),
                "numero_documento": numero,
                "razon_social": proveedor.razon_social,
                "nombre_comercial": proveedor.nombre_comercial,
                "email": proveedor.email_contacto,
                "telefono": proveedor.telefono_contacto,
                "label": proveedor.razon_social or numero,
            }
        except Exception:
            return None

    @staticmethod
    def exists_by_uuid(proveedor_uuid: str) -> bool:
        """Valida existencia del proveedor por UUID."""
        return ProveedorBridge.obtener_proveedor_por_uuid(proveedor_uuid) is not None


class InventarioItemBridge:
    """
    Selector dinamico para resolver items de inventario (Productos/Servicios)
    desde el modulo de facturacion sin acoplamiento circular.
    """

    @staticmethod
    def buscar_catalogo(search: str = "") -> list[dict[str, Any]]:
        """
        Busca productos y servicios en el catalogo de inventario.
        Usa .only() para rendimiento maximo y union manual para evitar N+1.
        """
        from apps.inventario.models import Producto, Servicio

        # Busqueda de Productos
        prod_qs = Producto.objects.all()
        if search:
            prod_qs = prod_qs.filter(Q(codigo__icontains=search) | Q(nombre__icontains=search))
        productos = prod_qs.only("uuid", "codigo", "nombre", "precio_venta").order_by("nombre")[:50]

        # Busqueda de Servicios
        serv_qs = Servicio.objects.all()
        if search:
            serv_qs = serv_qs.filter(Q(codigo__icontains=search) | Q(nombre__icontains=search))
        servicios = serv_qs.only("uuid", "codigo", "nombre", "precio_venta").order_by("nombre")[:50]

        catalogo = []
        for p in productos:
            catalogo.append(
                {
                    "uuid": str(p.uuid),
                    "codigo": p.codigo,
                    "nombre": p.nombre,
                    "precio_venta": float(p.precio_venta) if p.precio_venta else 0.0,
                    "tipo": "PRODUCTO",
                }
            )
        for s in servicios:
            catalogo.append(
                {
                    "uuid": str(s.uuid),
                    "codigo": s.codigo,
                    "nombre": s.nombre,
                    "precio_venta": float(s.precio_venta) if s.precio_venta else 0.0,
                    "tipo": "SERVICIO",
                }
            )

        # Ordenar catalogo final por nombre
        catalogo.sort(key=lambda x: x["nombre"])
        return catalogo

    @staticmethod
    def resolver_item(item_uuid: Any, item_tipo: str) -> dict[str, Any] | None:
        """
        Resuelve un item especifico de inventario (Producto o Servicio) por su UUID.
        """
        from apps.inventario.models import Producto, Servicio

        if item_tipo == "PRODUCTO":
            try:
                p = Producto.objects.only("uuid", "codigo", "nombre", "precio_venta").get(
                    uuid=item_uuid
                )
                return {
                    "uuid": str(p.uuid),
                    "codigo": p.codigo,
                    "nombre": p.nombre,
                    "precio_venta": float(p.precio_venta) if p.precio_venta else 0.0,
                    "tipo": "PRODUCTO",
                }
            except Producto.DoesNotExist:
                return None
        elif item_tipo == "SERVICIO":
            try:
                s = Servicio.objects.only("uuid", "codigo", "nombre", "precio_venta").get(
                    uuid=item_uuid
                )
                return {
                    "uuid": str(s.uuid),
                    "codigo": s.codigo,
                    "nombre": s.nombre,
                    "precio_venta": float(s.precio_venta) if s.precio_venta else 0.0,
                    "tipo": "SERVICIO",
                }
            except Servicio.DoesNotExist:
                return None
        return None


# Nota (reestructuracion arquitectonica v4.0.0 F2): `BancosBridge` (leia
# TransaccionBancaria desde Facturas, Pull Model v3.11.0/ADR-001) se
# removio -- era la direccion de dependencia inversa a la deseada (Bancos
# debe leer Facturas via FacturaInterAppAPI, nunca al reves). Su unico
# consumidor era `Factura.total_pagado_bancos`/`saldo_pendiente`
# (models.py), tambien removidos. 0 otros consumidores (verificado por
# grep repo-wide antes de remover).
