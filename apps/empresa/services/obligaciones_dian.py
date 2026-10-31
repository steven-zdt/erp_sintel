"""
Obligaciones ante la DIAN de la empresa, derivadas de las responsabilidades del RUT (casilla 53).

Solo formularios e impuestos a declarar: el IVA (responsabilidad 48) queda fuera por decision del usuario
(2026-10-27). Los vencimientos los fija cada ano el decreto de plazos segun el ultimo digito del NIT: no se
inventan fechas aqui; se devuelve el digito y el periodo a declarar para que se consulten en el decreto o en MUISCA.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from django.apps import apps as django_apps

from apps.empresa.models import Empresa

RESPONSABILIDADES_EXCLUIDAS = {
    "48": "IVA: fuera del alcance acordado (solo formularios e impuestos a declarar)."
}

MESES = (
    "ene",
    "feb",
    "mar",
    "abr",
    "may",
    "jun",
    "jul",
    "ago",
    "sep",
    "oct",
    "nov",
    "dic",
)


@dataclass(frozen=True)
class Obligacion:
    formulario: str
    nombre: str
    periodicidad: str  # MENSUAL | BIMESTRAL | ANUAL | EVENTO | CONTINUA
    responsabilidades: tuple[str, ...]  # codigos RUT que la originan (cualquiera basta)
    cuentas: tuple[str, ...] = ()  # prefijos del PUC que la alimentan
    detalle: str = ""


CATALOGO: tuple[Obligacion, ...] = (
    Obligacion(
        "F-350",
        "Declaracion mensual de retenciones en la fuente (renta y retencion de IVA)",
        "MENSUAL",
        ("07", "09"),
        ("2365", "2367"),
        "Las retenciones del periodo deben cuadrar con las cuentas 2365 y 2367 del PUC. Se paga con el recibo F-490.",
    ),
    Obligacion(
        "F-2593",
        "Recibo oficial de pago del anticipo bimestral del Regimen Simple",
        "BIMESTRAL",
        ("47",),
        ("2404", "1355"),
    ),
    Obligacion(
        "F-260",
        "Declaracion anual consolidada del Regimen Simple de Tributacion",
        "ANUAL",
        ("47",),
        ("2404", "1355"),
    ),
    Obligacion(
        "F-110",
        "Declaracion de renta de personas juridicas",
        "ANUAL",
        ("05",),
        ("2404", "1355"),
        "Solo si la empresa no esta en el Regimen Simple.",
    ),
    Obligacion(
        "EXOGENA",
        "Informacion exogena (formatos segun la resolucion del ano)",
        "ANUAL",
        ("14",),
        (),
        "Auxiliar por tercero del año en Contabilidad: ingresos, costos y gastos, retenciones y saldos.",
    ),
    Obligacion(
        "RUB",
        "Registro unico de beneficiarios finales: actualizar cuando cambie la composicion",
        "EVENTO",
        ("55",),
    ),
    Obligacion(
        "FACT-ELECTRONICA",
        "Facturacion electronica: facturas, notas, documento soporte y nomina electronica",
        "CONTINUA",
        ("52",),
    ),
    Obligacion(
        "CONTABILIDAD",
        "Libros y soportes contables",
        "CONTINUA",
        ("42",),
    ),
)


def _codigos(empresa: Empresa) -> set[str]:
    return {c for c in re.split(r"[,\s]+", empresa.responsabilidades_rut or "") if c}


def periodo_a_declarar(periodicidad: str, hoy: date) -> dict[str, Any] | None:
    """Ultimo periodo ya terminado para esa periodicidad. EVENTO y CONTINUA no tienen periodo."""
    if periodicidad == "MENSUAL":
        anio, mes = (hoy.year, hoy.month - 1) if hoy.month > 1 else (hoy.year - 1, 12)
        return {"etiqueta": f"{anio}-{mes:02d}", "meses": [f"{anio}-{mes:02d}"]}
    if periodicidad == "BIMESTRAL":
        bimestre_actual = (hoy.month - 1) // 2 + 1
        anio, bimestre = (
            (hoy.year, bimestre_actual - 1) if bimestre_actual > 1 else (hoy.year - 1, 6)
        )
        m1, m2 = 2 * bimestre - 1, 2 * bimestre
        return {
            "etiqueta": f"{anio}-B{bimestre} ({MESES[m1 - 1]}-{MESES[m2 - 1]})",
            "meses": [f"{anio}-{m1:02d}", f"{anio}-{m2:02d}"],
            "anio": anio,
            "bimestre": bimestre,
        }
    if periodicidad == "ANUAL":
        return {"etiqueta": str(hoy.year - 1), "meses": []}
    return None


def _contabilidad_lista(obligacion: Obligacion, periodo: dict[str, Any] | None) -> dict[str, Any]:
    """Estado de la contabilidad para esa obligacion: cuentas del PUC y periodos contables cerrados."""
    Cuenta = django_apps.get_model("contabilidad", "CuentaContable")
    Periodo = django_apps.get_model("contabilidad", "PeriodoContable")
    faltan = [
        c for c in obligacion.cuentas if not Cuenta.objects.filter(codigo__startswith=c).exists()
    ]
    abiertos: list[str] = []
    for mes in (periodo or {}).get("meses", []):
        estado = Periodo.objects.filter(periodo=mes).values_list("estado", flat=True).first()
        if estado != "CERRADO":
            abiertos.append(mes)
    return {
        "cuentas_faltantes": faltan,
        "periodos_contables_sin_cerrar": abiertos,
        "listo": not faltan and not abiertos,
    }


def _presentada(obligacion: Obligacion, periodo: dict[str, Any] | None) -> dict[str, Any] | None:
    """Declaracion cargada en el ERP para el periodo a declarar (hoy solo el F-2593)."""
    if obligacion.formulario != "F-2593" or not periodo or "bimestre" not in periodo:
        return None
    Declaracion = django_apps.get_model("empresa", "DeclaracionDian")
    d = (
        Declaracion.objects.filter(
            formulario="F-2593", anio=periodo["anio"], periodo=periodo["bimestre"]
        )
        .order_by("-fecha_pago", "-created_at")
        .first()
    )
    if d is None:
        return None
    return {
        "uuid": str(d.uuid),
        "numero_formulario": d.numero_formulario,
        "fecha_pago": d.fecha_pago.isoformat() if d.fecha_pago else None,
    }


def bimestres_f2593(hasta: dict[str, Any]) -> dict[str, Any]:
    """
    Todos los bimestres del Simple desde el B1 del primer ano con un F-2593 cargado (o del ano del periodo a
    declarar si no hay ninguno) hasta el ultimo bimestre terminado, cada uno PRESENTADO (PDF cargado en
    "Declaraciones presentadas") o PENDIENTE. Los pendientes se calculan con el borrador del F-2593; el ERP no
    presenta nada: el contador lo digita en MUISCA y despues se carga el PDF.
    """
    Declaracion = django_apps.get_model("empresa", "DeclaracionDian")
    cargadas = {
        (d.anio, d.periodo): d
        for d in Declaracion.objects.filter(formulario="F-2593").order_by(
            "fecha_pago", "created_at"
        )
    }
    primer_anio = min([a for a, _p in cargadas] + [hasta["anio"]])
    filas = []
    for anio in range(primer_anio, hasta["anio"] + 1):
        ultimo = hasta["bimestre"] if anio == hasta["anio"] else 6
        for b in range(1, ultimo + 1):
            d = cargadas.get((anio, b))
            filas.append(
                {
                    "anio": anio,
                    "bimestre": b,
                    "etiqueta": f"{anio}-B{b} ({MESES[2 * b - 2]}-{MESES[2 * b - 1]})",
                    "estado": "PRESENTADO" if d else "PENDIENTE",
                    "numero_formulario": d.numero_formulario if d else None,
                    "fecha_pago": d.fecha_pago.isoformat() if d and d.fecha_pago else None,
                }
            )
    ultima = max(cargadas.items(), default=None)
    return {
        "bimestres": filas,
        "pendientes": sum(1 for f in filas if f["estado"] == "PENDIENTE"),
        "ultima_tarifa": f"{ultima[1].tarifa}" if ultima and ultima[1].tarifa is not None else None,
    }


def obligaciones_dian(empresa: Empresa, hoy: date | None = None) -> dict[str, Any]:
    hoy = hoy or date.today()
    codigos = _codigos(empresa)
    simple = "47" in codigos or empresa.regimen_tributario == "SIMPLE"
    items = []
    atendidos: set[str] = set()
    for ob in CATALOGO:
        origen = [c for c in ob.responsabilidades if c in codigos]
        if ob.formulario == "F-110" and simple:
            continue  # Simple y renta ordinaria son excluyentes
        if not origen:
            continue
        atendidos.update(origen)
        periodo = periodo_a_declarar(ob.periodicidad, hoy)
        presentada = _presentada(ob, periodo)
        historial = (
            bimestres_f2593(periodo)
            if ob.formulario == "F-2593" and periodo and "bimestre" in periodo
            else None
        )
        items.append(
            {
                "historial": historial,
                "formulario": ob.formulario,
                "nombre": ob.nombre,
                "periodicidad": ob.periodicidad,
                "responsabilidades_rut": origen,
                "periodo_a_declarar": periodo["etiqueta"] if periodo else None,
                "vencimiento": None,
                "presentada": presentada,
                "contabilidad": _contabilidad_lista(ob, periodo) if ob.cuentas else None,
                "detalle": ob.detalle,
            }
        )
    return {
        "empresa": empresa.razon_social,
        "nit": f"{empresa.nit}-{empresa.dv}",
        "ultimo_digito_nit": (empresa.nit or "")[-1:],
        "vencimiento_fuente": (
            "Decreto de plazos vigente (segun el ultimo digito del NIT) o el calendario del portal MUISCA."
        ),
        "responsabilidades_rut": sorted(codigos),
        "obligaciones": items,
        "excluidas": {c: m for c, m in RESPONSABILIDADES_EXCLUIDAS.items() if c in codigos},
        "sin_regla": sorted(codigos - atendidos - set(RESPONSABILIDADES_EXCLUIDAS)),
    }
