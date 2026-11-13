"""
Reporte exportable de la Fase 6 (Excel): resumen, movimientos sin soporte, soportes sin movimiento y
discrepancias, con los filtros con que se genero. Reutiliza el formato de tablas del informe de auditoria
de cobros (`auditoria_cobros_export._tabla`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook

from apps.bancos.services.auditoria_cobros_export import FECHA, PESOS, _tabla

ESTADO_CONCILIACION = {
    "CONCILIADO": "Conciliado",
    "PARCIAL": "Aplicado en parte",
    "PENDIENTE": "Pendiente",
}


def _d(valor):
    return float(Decimal(str(valor))) if valor not in (None, "") else None


def _f(valor):
    return date.fromisoformat(str(valor)[:10]) if valor else None


def _mov(m: dict | None) -> list:
    if not m:
        return [None, "", "", "", "", None, None, ""]
    return [
        _f(m["fecha"]),
        m["cuenta"],
        m["extracto"],
        m["descripcion"],
        m["documento"],
        _d(m["valor"]),
        _d(m["disponible"]),
        ESTADO_CONCILIACION.get(m["estado_conciliacion"], m["estado_conciliacion"]),
    ]


def exportar_xlsx(datos: dict, empresa_nombre: str = "") -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Resumen"
    r, f = datos["resumen"], datos["filtros"]
    filas = [
        ["Empresa", empresa_nombre],
        ["Desde", f["desde"] or "(sin limite)"],
        ["Hasta", f["hasta"] or "(sin limite)"],
        ["Cuenta", f["cuenta"] or "Todas"],
        ["Cliente", f["cliente"] or "Todos"],
        ["Estado", f["estado"] or "Todos"],
        ["Version de reglas", datos["reglas_version"]],
        ["Movimientos sin soporte", r["movimientos_sin_soporte"]],
        ["Valor por aplicar de esos movimientos", _d(r["valor_movimientos_sin_soporte"])],
        ["Soportes del correo sin movimiento", r["soportes_sin_movimiento"]],
        ["Discrepancias", r["discrepancias"]],
        *[[f"  {tipo}", n] for tipo, n in sorted(r["discrepancias_por_tipo"].items())],
        ["Abonos que no son cobros (intereses, reversos)", r["abonos_no_cobro"]],
    ]
    _tabla(hoja, ["Concepto", "Valor"], filas, anchos=[48, 40])
    hoja["B10"].number_format = PESOS

    encab_mov = [
        "Fecha", "Cuenta", "Extracto", "Descripcion del banco", "Documento", "Valor",
        "Por aplicar", "Conciliacion bancaria",
    ]  # fmt: skip
    _tabla(
        libro.create_sheet("Movimientos sin soporte"),
        [*encab_mov, "Lectura del sistema", "Cliente", "Observacion"],
        [
            [*_mov(m), m["lectura"], (m["cliente"] or {}).get("nombre", ""), m["observacion"]]
            for m in datos["movimientos_sin_soporte"]
        ],
        formatos={1: FECHA, 6: PESOS, 7: PESOS},
        anchos=[12, 24, 10, 40, 14, 16, 16, 18, 26, 30, 60],
    )
    _tabla(
        libro.create_sheet("Soportes sin movimiento"),
        [
            "Fecha de pago",
            "Recibido",
            "Valor",
            "Remitente",
            "Asunto",
            "Pagador",
            "Referencia",
            "Estado",
        ],
        [
            [
                _f(s.get("fecha_pago")),
                _f(s.get("recibido_en")),
                _d(s.get("valor")),
                s.get("remitente", ""),
                s.get("asunto", ""),
                s.get("pagador", ""),
                s.get("referencia", ""),
                s.get("estado", ""),
            ]
            for s in datos["soportes_sin_movimiento"]
        ],
        formatos={1: FECHA, 2: FECHA, 3: PESOS},
        anchos=[12, 12, 16, 30, 44, 28, 18, 12],
    )
    _tabla(
        libro.create_sheet("Discrepancias"),
        ["Tipo", "Severidad", "Detalle", *encab_mov],
        [
            [d["tipo"], d["severidad"], d["detalle"], *_mov(d.get("movimiento"))]
            for d in datos["discrepancias"]
        ],
        formatos={4: FECHA, 9: PESOS, 10: PESOS},
        anchos=[26, 10, 70, 12, 24, 10, 40, 14, 16, 16, 18],
    )
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
