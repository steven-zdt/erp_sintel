"""
Estado de cuenta en PDF de un cliente (Cartera, Fase 6).

Recibe las MISMAS filas que muestra la pantalla (salen de `FacturaCxCListSerializer` sobre el
selector de Cartera), de modo que cifras, saldos y fechas de ultimo pago no se recalculan aqui.
El documento es un informe interno de saldos: no es una factura electronica.
"""

from decimal import Decimal
from io import BytesIO

from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .cartera_mail_service import _cop, _fecha

CERO = Decimal("0.00")
# (etiqueta, minimo de dias de atraso, maximo); la primera cubre lo aun no vencido
TRAMOS = (
    ("Por vencer", None, 0),
    ("1 a 30 días", 1, 30),
    ("31 a 60 días", 31, 60),
    ("61 a 90 días", 61, 90),
    ("Más de 90 días", 91, None),
)


def _dec(valor) -> Decimal:
    return Decimal(str(valor or "0"))


def _iso_a_fecha(valor):
    from datetime import date

    if not valor:
        return None
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


class EstadoCuentaService:
    @staticmethod
    def resumen(filas: list[dict]) -> dict:
        """Totales y antiguedad de saldos. Los pagos 'no gestionados' no suman (el XML no dice si se pagaron)."""
        gestionadas = [f for f in filas if not f.get("pago_no_gestionado")]
        tramos = {t[0]: CERO for t in TRAMOS}
        for f in gestionadas:
            saldo = _dec(f.get("saldo"))
            if saldo <= 0:
                continue
            dias = int(f.get("dias_atraso") or 0)
            for etiqueta, minimo, maximo in TRAMOS:
                if (minimo is None or dias >= minimo) and (maximo is None or dias <= maximo):
                    tramos[etiqueta] += saldo
                    break
        saldo_total = sum((_dec(f.get("saldo")) for f in gestionadas), CERO)
        return {
            "facturado": sum((_dec(f.get("valor_total")) for f in gestionadas), CERO),
            "retenido": sum((_dec(f.get("valor_retenciones")) for f in gestionadas), CERO),
            "pagado": sum((_dec(f.get("valor_pagado")) for f in gestionadas), CERO),
            "saldo": saldo_total,
            "vencido": sum((v for k, v in tramos.items() if k != "Por vencer"), CERO),
            "tramos": tramos,
            "no_gestionadas": len(filas) - len(gestionadas),
        }

    @staticmethod
    def pdf(*, cliente, filas: list[dict], corte, incluir_pagadas: bool) -> bytes:
        from xhtml2pdf import pisa

        from apps.empresa.models import Empresa

        r = EstadoCuentaService.resumen(filas)
        contexto = {
            "empresa": Empresa.objects.first(),
            "cliente": cliente,
            "generado": timezone.localtime().strftime("%d/%m/%Y %H:%M"),
            "corte": _fecha(corte) if corte else "",
            "incluir_pagadas": incluir_pagadas,
            "r": {
                "facturado": _cop(r["facturado"]),
                "retenido": _cop(r["retenido"]),
                "pagado": _cop(r["pagado"]),
                "saldo": _cop(r["saldo"]),
                "vencido": _cop(r["vencido"]),
                "no_gestionadas": r["no_gestionadas"],
            },
            "tramos": [{"etiqueta": k, "valor": _cop(v)} for k, v in r["tramos"].items()],
            "filas": [
                {
                    "numero": f.get("numero_factura"),
                    "emision": _fecha(_iso_a_fecha(f.get("fecha_emision"))),
                    "vence": _fecha(_iso_a_fecha(f.get("fecha_vencimiento"))) or "—",
                    "dias": int(f.get("dias_atraso") or 0),
                    "total": _cop(f.get("valor_total")),
                    "retenido": _cop(f.get("valor_retenciones")),
                    "pagado": _cop(f.get("valor_pagado")),
                    "saldo": "—" if f.get("pago_no_gestionado") else _cop(f.get("saldo")),
                    "estado": f.get("estado_pago_display") or "",
                    "ultimo_pago": (
                        _fecha(_iso_a_fecha(f.get("fecha_ultimo_pago")))
                        + (" (aprox.)" if f.get("ultimo_pago_aproximado") else "")
                    )
                    if f.get("fecha_ultimo_pago")
                    else "—",
                }
                for f in filas
            ],
        }
        html = render_to_string("clientes/pdf/estado_cuenta.html", contexto)
        salida = BytesIO()
        estado = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), salida, encoding="UTF-8")
        if estado.err:
            raise ValidationError({"detail": ["No se pudo generar el estado de cuenta."]})
        return salida.getvalue()
