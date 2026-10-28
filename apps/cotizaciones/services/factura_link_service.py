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
        from apps.facturas.models import Factura

        qs = Factura.objects.filter(naturaleza="VENTA", cotizacion_uuid=None).exclude(
            estado="ANULADA"
        )
        if desde:
            qs = qs.filter(fecha_emision__date__gte=desde)
        if hasta:
            qs = qs.filter(fecha_emision__date__lte=hasta)
        return list(qs.order_by("fecha_emision", "id"))

    @staticmethod
    def _fecha(factura) -> date | None:
        f = factura.fecha_emision
        return f.date() if hasattr(f, "date") else f

    @classmethod
    def _evaluar(cls, cot: Cotizacion, fac) -> dict | None:
        """Como encaja `cot` con `fac`, o None si no pueden ser la misma operacion."""
        total = fac.total or CERO
        diff = abs((cot.total_con_impuestos or CERO) - total)
        if diff > max(TOLERANCIA_EXACTA, total * TOLERANCIA_PROBABLE):
            return None
        doc_cot, doc_fac = _documento_de(cot), fac.receptor_nit
        conocido = bool(_digitos(doc_cot))
        if conocido and not _mismo_documento(doc_cot, doc_fac):
            return None  # el cliente de la cotizacion es otro
        fecha_f, fecha_c = cls._fecha(fac), cot.fecha_emision
        dias = (fecha_f - fecha_c).days if fecha_f and fecha_c else 0
        if conocido and diff <= TOLERANCIA_EXACTA:
            nivel = "EXACTA"
        elif conocido or diff <= TOLERANCIA_EXACTA:
            nivel = (
                "PROBABLE"  # mismo cliente con diferencia, o mismo valor sin cliente identificable
            )
        else:
            nivel = "REVISAR"
        motivos = [
            "mismo valor" if diff <= TOLERANCIA_EXACTA else f"diferencia de ${diff:,.0f}",
            "mismo cliente" if conocido else "la cotización no tiene cliente identificable",
        ]
        if dias < 0:
            motivos.append(f"la cotización es {-dias} días posterior a la factura")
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
    def proponer(cls, desde: date | None = None, hasta: date | None = None) -> list[dict]:
        """Una propuesta por factura sin cotizacion; cada cotizacion se usa una sola vez."""
        libres = cls.cotizaciones_libres()
        usadas: set = set()
        propuestas = []
        for fac in cls.facturas_sin_cotizacion(desde, hasta):
            candidatas = [
                e
                for c in libres
                if c.uuid not in usadas and (e := cls._evaluar(c, fac)) is not None
            ]
            candidatas.sort(
                key=lambda e: (
                    -ORDEN_CONFIANZA[e["nivel"]],
                    e["diferencia"],
                    abs(e["dias"]),
                )
            )
            elegida = candidatas[0] if candidatas else None
            motivos = list(elegida["motivos"]) if elegida else []
            nivel = elegida["nivel"] if elegida else "SIN_COTIZACION"
            if elegida and len(candidatas) > 1:
                otra = candidatas[1]
                if (
                    otra["nivel"] == elegida["nivel"]
                    and abs(otra["diferencia"] - elegida["diferencia"]) <= TOLERANCIA_EXACTA
                    and abs(otra["dias"]) == abs(elegida["dias"])
                ):
                    nivel = "REVISAR"
                    motivos.append(f"hay {len(candidatas)} cotizaciones igual de parecidas")
            if elegida and nivel != "SIN_COTIZACION" and nivel != "REVISAR":
                usadas.add(elegida["cotizacion"].uuid)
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
    def vincular(cls, cotizacion: Cotizacion, factura, *, usuario=None, aprobar: bool = False):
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
        if _digitos(doc) and not _mismo_documento(doc, fac.receptor_nit):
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
        return fac

    @classmethod
    @transaction.atomic
    def desvincular(cls, factura):
        from apps.facturas.models import Factura

        fac = Factura.objects.select_for_update().get(pk=factura.pk)
        if not fac.cotizacion_uuid:
            raise ValidationError({"factura": ["La factura no tiene cotización asociada."]})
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
    ) -> dict:
        """Propone (y con `aplicar` ejecuta) las asociaciones de nivel >= `confianza_minima`."""
        minimo = ORDEN_CONFIANZA.get(confianza_minima, 3)
        propuestas = cls.proponer(desde, hasta)
        vinculadas, errores = 0, []
        if aplicar:
            for p in propuestas:
                if p["cotizacion"] is None or ORDEN_CONFIANZA.get(p["nivel"], 0) < minimo:
                    continue
                try:
                    cls.vincular(p["cotizacion"], p["factura"], usuario=usuario, aprobar=True)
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
            "errores": errores,
            "propuestas": cls.resumen(propuestas),
        }
