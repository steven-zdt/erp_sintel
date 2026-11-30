"""
Ciclo comercial: cotizacion -> factura de venta.

La factura de venta (ya cargada desde el XML/correo) se asocia a la cotizacion que la origino,
principalmente por el VALOR (total con impuestos de la cotizacion vs total de la factura), confirmado
por el cliente (NIT) y la fecha. El vinculo queda en `Factura.cotizacion_uuid`/`cotizacion_numero`
(el mismo que usan Facturas y Ventas) y la cotizacion pasa a APROBADA: si ya se facturo, el cliente la acepto.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.cotizaciones.models import Cotizacion

CERO = Decimal("0")
TOLERANCIA_EXACTA = Decimal(
    "5.00"
)  # pesos de diferencia (redondeo de IVA entre cotizacion y factura)
TOLERANCIA_PROBABLE = Decimal("0.02")  # 2 % del valor de la factura
ESTADOS_NO_VINCULABLES = (Cotizacion.Estado.RECHAZADA, Cotizacion.Estado.ARCHIVADA)
ORDEN_CONFIANZA = {"EXACTA": 3, "PROBABLE": 2, "REVISAR": 1}


def _digitos(valor) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def _mismo_documento(a: str, b: str) -> bool:
    """Compara NIT/cedula ignorando puntos, guiones y el digito de verificacion pegado."""
    a, b = _digitos(a), _digitos(b)
    if not a or not b:
        return False
    return a == b or a[:-1] == b or a == b[:-1]


def _documento_de(cotizacion: Cotizacion) -> str:
    if cotizacion.cliente_id:
        return cotizacion.cliente.numero_documento
    return cotizacion.tercero_documento


class CotizacionFacturaService:
    # ------------------------------------------------------------------ lectura
    @staticmethod
    def _facturas_con_cotizacion() -> set:
        from apps.facturas.models import Factura

        return set(
            Factura.objects.exclude(cotizacion_uuid=None).values_list("cotizacion_uuid", flat=True)
        )

    @classmethod
    def cotizaciones_libres(cls):
        """Cotizaciones que aun no tienen factura y siguen vivas."""
        return list(
            Cotizacion.objects.exclude(estado__in=ESTADOS_NO_VINCULABLES)
            .exclude(uuid__in=cls._facturas_con_cotizacion())
            .select_related("cliente")
            .order_by("fecha_emision", "id")
        )

    @staticmethod
    def facturas_sin_cotizacion(desde: date | None = None, hasta: date | None = None):
        from apps.facturas.models import Factura, NotaCredito

        qs = (
            Factura.objects.filter(naturaleza="VENTA", cotizacion_uuid=None)
            .exclude(estado="ANULADA")
            # Una nota credito cargada tambien como "factura" no se factura: no lleva cotizacion.
            .exclude(numero__in=NotaCredito.objects.values("numero"))
        )
        if desde:
            qs = qs.filter(fecha_emision__date__gte=desde)
        if hasta:
            qs = qs.filter(fecha_emision__date__lte=hasta)
        return list(qs.order_by("fecha_emision", "id"))

    @classmethod
    def facturas_disponibles(cls, cotizacion: Cotizacion) -> list[dict]:
        """Facturas de venta que una persona puede asociar a esta cotizacion: sin cotizacion y, si la
        cotizacion identifica al cliente, solo las suyas. Primero las de valor mas parecido."""
        doc = _documento_de(cotizacion)
        filas = []
        for fac in cls.facturas_sin_cotizacion():
            if _digitos(doc) and not _mismo_documento(doc, fac.receptor_nit):
                continue
            diferencia = (fac.total or CERO) - (cotizacion.total_con_impuestos or CERO)
            filas.append(
                {
                    "uuid": str(fac.uuid),
                    "numero": fac.numero,
                    "fecha": cls._fecha(fac),
                    "cliente": fac.receptor_razon_social,
                    "total": fac.total,
                    "diferencia": abs(diferencia),
                    "signo": "-" if diferencia < 0 else "+",
                    "igual": abs(diferencia) <= TOLERANCIA_EXACTA,
                }
            )
        filas.sort(key=lambda f: (f["diferencia"], -(f["fecha"].toordinal() if f["fecha"] else 0)))
        return filas

    @staticmethod
    def _fecha(factura) -> date | None:
        f = factura.fecha_emision
        return f.date() if hasattr(f, "date") else f

    @classmethod
    def _evaluar(
        cls,
        cot: Cotizacion,
        fac,
        *,
        tolerancia: Decimal = TOLERANCIA_PROBABLE,
        precio_primero: bool = False,
    ) -> dict | None:
        """
        Como encaja `cot` con `fac`, o None si no pueden ser la misma operacion.

        `precio_primero`: el valor manda. Se acepta la cotizacion aunque tenga otro cliente cargado
        (si el valor coincide, el cliente de la cotizacion se corrige con el de la factura) y no se
        castiga que la fecha de la cotizacion sea posterior a la de la factura.
        """
        total = fac.total or CERO
        diff = abs((cot.total_con_impuestos or CERO) - total)
        if diff > max(TOLERANCIA_EXACTA, total * tolerancia):
            return None
        doc_cot, doc_fac = _documento_de(cot), fac.receptor_nit
        conocido = bool(_digitos(doc_cot))
        mismo = conocido and _mismo_documento(doc_cot, doc_fac)
        otro_cliente = conocido and not mismo
        if otro_cliente and not (precio_primero and diff <= TOLERANCIA_EXACTA):
            return None  # el cliente de la cotizacion es otro
        fecha_f, fecha_c = cls._fecha(fac), cot.fecha_emision
        dias = (fecha_f - fecha_c).days if fecha_f and fecha_c else 0
        if mismo and diff <= TOLERANCIA_EXACTA:
            nivel = "EXACTA"
        elif mismo or otro_cliente or diff <= TOLERANCIA_EXACTA or precio_primero:
            nivel = "PROBABLE"
        else:
            nivel = "REVISAR"
        motivos = [
            "mismo valor" if diff <= TOLERANCIA_EXACTA else f"diferencia de ${diff:,.0f}",
            "mismo cliente"
            if mismo
            else "la cotización tiene otro cliente (se corrige con el de la factura)"
            if otro_cliente
            else "la cotización no tiene cliente identificable",
        ]
        if dias < 0:
            motivos.append(f"la cotización es {-dias} días posterior a la factura")
            if not precio_primero:
                nivel = "REVISAR"
        return {
            "cotizacion": cot,
            "diferencia": diff,
            "dias": dias,
            "nivel": nivel,
            "motivos": motivos,
        }

    # ---------------------------------------------------------------- propuesta
    @classmethod
    def proponer(
        cls,
        desde: date | None = None,
        hasta: date | None = None,
        *,
        tolerancia: Decimal = TOLERANCIA_PROBABLE,
        precio_primero: bool = False,
    ) -> list[dict]:
        """
        Una propuesta por factura sin cotizacion. El emparejamiento es GLOBAL: se asignan primero los
        pares que mejor encajan (mayor coincidencia, menor diferencia) y cada cotizacion se usa una
        sola vez; lo dudoso queda como REVISAR sin consumir cotizaciones.
        """
        libres = cls.cotizaciones_libres()
        facturas = cls.facturas_sin_cotizacion(desde, hasta)
        evaluados = {
            fac.pk: [
                e
                for c in libres
                if (e := cls._evaluar(c, fac, tolerancia=tolerancia, precio_primero=precio_primero))
            ]
            for fac in facturas
        }

        def clave(par):
            e = par[1]
            return (-ORDEN_CONFIANZA[e["nivel"]], e["diferencia"], abs(e["dias"]), par[0].pk)

        pares = sorted(
            ((fac, e) for fac in facturas for e in evaluados[fac.pk] if e["nivel"] != "REVISAR"),
            key=clave,
        )
        asignadas: dict[int, dict] = {}
        usadas: set = set()
        for fac, e in pares:
            if fac.pk in asignadas or e["cotizacion"].uuid in usadas:
                continue
            asignadas[fac.pk] = e
            usadas.add(e["cotizacion"].uuid)

        propuestas = []
        for fac in facturas:
            candidatas = evaluados[fac.pk]
            elegida = asignadas.get(fac.pk)
            if elegida is None:
                libres_f = [e for e in candidatas if e["cotizacion"].uuid not in usadas]
                libres_f.sort(key=lambda e: (e["diferencia"], abs(e["dias"])))
                elegida = libres_f[0] if libres_f else None
                nivel = "REVISAR" if elegida else "SIN_COTIZACION"
            else:
                nivel = elegida["nivel"]
            motivos = list(elegida["motivos"]) if elegida else []
            if elegida and nivel != "REVISAR" and not precio_primero:
                otras = [
                    e
                    for e in candidatas
                    if e is not elegida
                    and e["nivel"] == elegida["nivel"]
                    and abs(e["diferencia"] - elegida["diferencia"]) <= TOLERANCIA_EXACTA
                    and abs(e["dias"]) == abs(elegida["dias"])
                ]
                if otras:
                    nivel = "REVISAR"
                    asignadas.pop(fac.pk, None)
                    motivos.append(f"hay {len(otras) + 1} cotizaciones igual de parecidas")
            propuestas.append(
                {
                    "factura": fac,
                    "cotizacion": elegida["cotizacion"] if elegida else None,
                    "nivel": nivel,
                    "diferencia": elegida["diferencia"] if elegida else None,
                    "motivos": motivos,
                    "candidatas": len(candidatas),
                }
            )
        return propuestas

    @staticmethod
    def resumen(propuestas: list[dict]) -> list[dict]:
        """Forma JSON de las propuestas (sin objetos del ORM)."""
        filas = []
        for p in propuestas:
            f, c = p["factura"], p["cotizacion"]
            filas.append(
                {
                    "factura": {
                        "uuid": str(f.uuid),
                        "numero": f.numero,
                        "fecha": str(CotizacionFacturaService._fecha(f)),
                        "cliente": f.receptor_razon_social,
                        "total": str(f.total),
                    },
                    "cotizacion": (
                        {
                            "uuid": str(c.uuid),
                            "numero": c.numero_cotizacion,
                            "estado": c.estado,
                            "fecha": str(c.fecha_emision),
                            "cliente": c.destinatario_nombre,
                            "total": str(c.total_con_impuestos),
                        }
                        if c
                        else None
                    ),
                    "nivel": p["nivel"],
                    "diferencia": str(p["diferencia"]) if p["diferencia"] is not None else None,
                    "motivos": p["motivos"],
                }
            )
        return filas

    # ------------------------------------------------------------------ escritura
    @classmethod
    @transaction.atomic
    def vincular(
        cls,
        cotizacion: Cotizacion,
        factura,
        *,
        usuario=None,
        aprobar: bool = False,
        corregir_cliente: bool = False,
    ):
        """
        Asocia la factura a la cotizacion. Por defecto la cotizacion debe estar APROBADA; con
        `aprobar=True` (vinculacion masiva de lo ya facturado) se aprueba al vincular, porque una
        factura emitida es la aceptacion del cliente.
        """
        from apps.cotizaciones.services.business_service import CotizacionService
        from apps.facturas.models import Factura

        cot = (
            Cotizacion.objects.select_for_update(of=("self",))
            .select_related("cliente")
            .get(pk=cotizacion.pk)
        )
        fac = Factura.objects.select_for_update().get(pk=factura.pk)

        if fac.naturaleza != "VENTA" or fac.estado == "ANULADA":
            raise ValidationError(
                {"factura": ["Solo una factura de venta vigente se asocia a una cotización."]}
            )
        if fac.cotizacion_uuid and fac.cotizacion_uuid != cot.uuid:
            raise ValidationError(
                {
                    "factura": [
                        f"La factura {fac.numero} ya está asociada a la cotización {fac.cotizacion_numero}."
                    ]
                }
            )
        if cot.estado in ESTADOS_NO_VINCULABLES:
            raise ValidationError(
                {"cotizacion": [f"Una cotización {cot.estado.lower()} no se factura."]}
            )
        if Factura.objects.filter(cotizacion_uuid=cot.uuid).exclude(pk=fac.pk).exists():
            raise ValidationError(
                {"cotizacion": ["Esta cotización ya tiene una factura asociada."]}
            )
        doc = _documento_de(cot)
        if not corregir_cliente and _digitos(doc) and not _mismo_documento(doc, fac.receptor_nit):
            raise ValidationError(
                {"factura": ["El cliente de la factura no es el de la cotización."]}
            )
        if cot.estado != Cotizacion.Estado.APROBADA:
            if not aprobar:
                raise ValidationError(
                    {
                        "cotizacion": [
                            "Solo una cotización aprobada se asocia a una factura. Apruébala primero."
                        ]
                    }
                )
            motivo = f"Aprobada al asociar la factura {fac.numero}"
            if cot.estado == Cotizacion.Estado.BORRADOR:
                CotizacionService.cambiar_estado(
                    cot, Cotizacion.Estado.ENVIADA, usuario=usuario, motivo=motivo
                )
            CotizacionService.cambiar_estado(
                cot, Cotizacion.Estado.APROBADA, usuario=usuario, motivo=motivo
            )

        fac.cotizacion_uuid = cot.uuid
        fac.cotizacion_numero = cot.numero_cotizacion
        fac.save(update_fields=["cotizacion_uuid", "cotizacion_numero", "updated_at"])
        # La venta de esa factura queda cruzada con la misma cotizacion.
        from apps.ventas.services.crud_service import VentaCRUDService

        VentaCRUDService.heredar_cotizacion(fac)
        fac.cambio_en_cotizacion = cls.completar_datos(cot, fac, corregir=corregir_cliente)
        return fac

    @staticmethod
    def completar_datos(cot: Cotizacion, fac, *, corregir: bool = False) -> str:
        """
        La cotizacion toma el cliente de su factura: el Cliente registrado con ese NIT o, si no existe,
        el nombre y documento del receptor. Solo pisa un cliente ya cargado con `corregir=True`.
        Devuelve que cambio ('' si nada).
        """
        from apps.clientes.models import Cliente

        doc = _digitos(fac.receptor_nit)
        if not doc:
            return ""
        if cot.cliente_id and _mismo_documento(cot.cliente.numero_documento, doc):
            return ""
        if (cot.cliente_id or _digitos(cot.tercero_documento)) and not corregir:
            if cot.cliente_id or not _mismo_documento(cot.tercero_documento, doc):
                return ""
        antes = cot.destinatario_nombre or "sin cliente"
        cliente = (
            Cliente.objects.filter(numero_documento__in={doc, doc[:-1]}).order_by("-activo").first()
        )
        campos = ["updated_at"]
        if cliente:
            cot.cliente = cliente
            campos.append("cliente")
            despues = cliente.razon_social
        else:
            cot.tercero_nombre = (fac.receptor_razon_social or "")[:200]
            cot.tercero_documento = (fac.receptor_nit or "")[:30]
            campos += ["tercero_nombre", "tercero_documento"]
            despues = cot.tercero_nombre
        if cot.cliente_id and not cliente:
            cot.cliente = None
            campos.append("cliente")
        cot.save(update_fields=campos)
        return f"{cot.numero_cotizacion}: {antes} -> {despues}"

    @classmethod
    @transaction.atomic
    def crear_desde_factura(cls, factura, *, usuario=None):
        """
        Para una factura de venta sin cotizacion: crea la cotizacion que le falta, con las lineas, el
        IVA y el valor de la factura y el cliente de su receptor, la asocia y la deja APROBADA.
        La cotizacion queda en BORRADOR->ENVIADA->APROBADA con el historial 'Creada desde la factura X'.
        """
        from apps.clientes.models import Cliente
        from apps.cotizaciones.services.business_service import CotizacionService
        from apps.facturas.models import Factura

        fac = Factura.objects.select_for_update().get(pk=factura.pk)
        if fac.naturaleza != "VENTA" or fac.estado == "ANULADA":
            raise ValidationError(
                {"factura": ["Solo una factura de venta vigente puede originar una cotización."]}
            )
        if fac.cotizacion_uuid:
            raise ValidationError({"factura": [f"La factura {fac.numero} ya tiene cotización."]})

        doc = _digitos(fac.receptor_nit)
        cliente = (
            Cliente.objects.filter(numero_documento__in={doc, doc[:-1]}).order_by("-activo").first()
            if doc
            else None
        )
        subtotal = fac.subtotal or CERO
        iva = (fac.impuestos / subtotal * 100).quantize(Decimal("0.01")) if subtotal else CERO
        items = [
            {
                "tipo_item": "PRODUCTO",
                "descripcion": (i.descripcion or f"Según factura {fac.numero}")[:500],
                "unidad": "UND",
                "cantidad": i.cantidad or Decimal("1"),
                "costo_unitario": i.valor_unitario or CERO,
                "porcentaje_utilidad": CERO,
                "orden": n,
            }
            for n, i in enumerate(fac.items.all(), start=1)
        ] or [
            {
                "tipo_item": "SERVICIO",
                "descripcion": f"Según factura {fac.numero}",
                "unidad": "UND",
                "cantidad": Decimal("1"),
                "costo_unitario": subtotal or (fac.total or CERO),
                "porcentaje_utilidad": CERO,
                "orden": 1,
            }
        ]
        datos = {
            "cliente": cliente,
            "tercero_nombre": "" if cliente else (fac.receptor_razon_social or "")[:200],
            "tercero_documento": "" if cliente else (fac.receptor_nit or "")[:30],
            "fecha_emision": cls._fecha(fac),
            "iva_porcentaje": iva,
            "items": items,
        }
        cot = CotizacionService.crear_preforma(datos)
        if abs((cot.total_con_impuestos or CERO) - (fac.total or CERO)) > TOLERANCIA_EXACTA:
            # lineas de la factura con descuentos/retenciones que no reconstruyen el total: manda la factura
            cot.total_con_impuestos = fac.total
            cot.save(update_fields=["total_con_impuestos", "updated_at"])
        # mismo formato de numero que las demas cotizaciones (COT-0148), si no choca con una existente
        if (
            cot.codigo_unico
            and not Cotizacion.objects.filter(
                configuracion=cot.configuracion, numero_cotizacion=cot.codigo_unico
            )
            .exclude(pk=cot.pk)
            .exists()
        ):
            cot.numero_cotizacion = cot.codigo_unico
            cot.save(update_fields=["numero_cotizacion", "updated_at"])
        cls.vincular(cot, fac, usuario=usuario, aprobar=True, corregir_cliente=True)
        cot.refresh_from_db()
        return cot

    @classmethod
    @transaction.atomic
    def desvincular(cls, factura):
        from apps.facturas.models import Factura

        fac = Factura.objects.select_for_update().get(pk=factura.pk)
        if not fac.cotizacion_uuid:
            raise ValidationError({"factura": ["La factura no tiene cotización asociada."]})
        from apps.ventas.services.crud_service import VentaCRUDService

        VentaCRUDService.soltar_cotizacion(fac)
        fac.cotizacion_uuid = None
        fac.cotizacion_numero = None
        fac.save(update_fields=["cotizacion_uuid", "cotizacion_numero", "updated_at"])
        return fac

    @classmethod
    def vincular_por_valor(
        cls,
        *,
        aplicar: bool,
        confianza_minima: str = "EXACTA",
        desde: date | None = None,
        hasta: date | None = None,
        usuario=None,
        tolerancia: Decimal = TOLERANCIA_PROBABLE,
        precio_primero: bool = False,
    ) -> dict:
        """
        Propone (y con `aplicar` ejecuta) las asociaciones de nivel >= `confianza_minima`.
        `precio_primero`: el valor manda sobre el cliente y la fecha de la cotizacion (que pueden estar
        mal cargados); al asociar, la cotizacion toma el cliente de la factura.
        """
        minimo = ORDEN_CONFIANZA.get(confianza_minima, 3)
        propuestas = cls.proponer(
            desde, hasta, tolerancia=tolerancia, precio_primero=precio_primero
        )
        vinculadas, errores, clientes_completados = 0, [], []
        if aplicar:
            for p in propuestas:
                if p["cotizacion"] is None or ORDEN_CONFIANZA.get(p["nivel"], 0) < minimo:
                    continue
                try:
                    fac = cls.vincular(
                        p["cotizacion"],
                        p["factura"],
                        usuario=usuario,
                        aprobar=True,
                        corregir_cliente=precio_primero,
                    )
                    if fac.cambio_en_cotizacion:
                        clientes_completados.append(fac.cambio_en_cotizacion)
                    vinculadas += 1
                    p["aplicada"] = True
                except ValidationError as exc:
                    errores.append({"factura": p["factura"].numero, "error": str(exc.detail)})
        conteo: dict[str, int] = {}
        for p in propuestas:
            conteo[p["nivel"]] = conteo.get(p["nivel"], 0) + 1
        return {
            "aplicado": aplicar,
            "facturas_revisadas": len(propuestas),
            "por_nivel": conteo,
            "vinculadas": vinculadas,
            "clientes_completados": clientes_completados,
            "errores": errores,
            "propuestas": cls.resumen(propuestas),
        }
