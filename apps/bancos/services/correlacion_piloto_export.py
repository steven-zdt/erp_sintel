"""Fase 7: reporte Excel del piloto (back-test a ciegas) para etiquetar con el responsable financiero."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook

from apps.bancos.services.auditoria_cobros_export import FECHA, PESOS, _tabla

RESULTADO = {
    "ACIERTO": "Acierto",
    "ERROR": "Error (propone otra cosa)",
    "OMISION": "Omision (no propone)",
    "POR_ETIQUETAR": "Por etiquetar",
    "SIN_PROPUESTA": "Sin propuesta ni aplicacion",
}


def exportar_xlsx(datos: dict) -> bytes:
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Resumen"
    _tabla(
        hoja,
        [
            "Periodo",
            "Abonos",
            "Aciertos",
            "Errores",
            "Omisiones",
            "Por etiquetar",
            "Sin propuesta",
            "Precision",
            "Cobertura",
        ],
        [
            [
                f"{m['anio']}-{m['mes']:02d}" if "anio" in m else "TOTAL",
                m["abonos"],
                m["ACIERTO"],
                m["ERROR"],
                m["OMISION"],
                m["POR_ETIQUETAR"],
                m["SIN_PROPUESTA"],
                m["precision"],
                m["cobertura"],
            ]
            for m in [*datos["meses"], datos["total"]]
        ],
        formatos={8: "0.0%", 9: "0.0%"},
        anchos=[12, 10, 10, 10, 11, 13, 14, 11, 11],
    )
    hoja.append([])
    hoja.append(["Version de reglas", datos["reglas_version"]])
    hoja.append(["Combinacion unica sin soporte", "Si" if datos.get("combinacion_unica") else "No"])
    detalle = libro.create_sheet("Movimientos")
    _tabla(
        detalle,
        [
            "Periodo",
            "Fecha",
            "Descripcion",
            "Valor",
            "Resultado",
            "Estado del motor",
            "Cliente segun el motor",
            "Propuesta del motor",
            "Aplicado por la persona",
            "Con soporte",
            "Observacion",
            "Etiqueta del responsable",
        ],
        [
            [
                f["periodo"],
                date.fromisoformat(f["movimiento"]["fecha"]),
                f["movimiento"]["descripcion"],
                float(Decimal(f["movimiento"]["valor"])),
                RESULTADO.get(f["resultado"], f["resultado"]),
                f["estado_motor"],
                f["cliente_motor"] or "",
                f["propuesta"],
                f["aplicado"],
                "Si" if f["con_soporte"] else "No",
                f["observacion"],
                "",
            ]
            for f in datos["filas"]
        ],
        formatos={2: FECHA, 4: PESOS},
        anchos=[10, 12, 40, 15, 22, 22, 32, 36, 36, 10, 60, 24],
    )
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
