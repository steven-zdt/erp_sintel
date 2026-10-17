"""
EmpleadoExportService -- exporta el listado de empleados a CSV.

PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_EXCEL_CSV_LOOP.md (LOOP 6). Solo lectura
-- query directa y simple (no reusa `EmpleadoSelector.get_list()` a
proposito: ese selector agrega anotaciones de Contrato/Devengo activo para
los botones de la UI de lista, que el export no necesita). Mismas columnas
que la plantilla de import (+ Estado), mismo mecanismo que
`apps/bancos/services/export_service.py` (csv.writer + io.StringIO).
"""

from __future__ import annotations

import csv
import io

from apps.empleados.models import Empleado

_HEADERS = (
    "Tipo Documento",
    "Numero Documento",
    "Primer Nombre",
    "Segundo Nombre",
    "Primer Apellido",
    "Segundo Apellido",
    "Email",
    "Telefono",
    "Fecha Ingreso",
    "EPS",
    "AFP",
    "ARL",
    "Nivel Riesgo ARL",
    "Sede",
    "Area",
    "Estado",
)


class EmpleadoExportService:
    @staticmethod
    def generar_csv() -> str:
        empleados = (
            Empleado.objects.all()
            .select_related("sede", "area")
            .only(
                "tipo_documento",
                "numero_documento",
                "primer_nombre",
                "segundo_nombre",
                "primer_apellido",
                "segundo_apellido",
                "email",
                "telefono",
                "fecha_ingreso",
                "eps",
                "afp",
                "arl",
                "nivel_riesgo_arl",
                "estado",
                "sede__nombre",
                "area__nombre",
            )
        )

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(_HEADERS)
        for empleado in empleados:
            writer.writerow(
                [
                    empleado.tipo_documento,
                    empleado.numero_documento,
                    empleado.primer_nombre,
                    empleado.segundo_nombre,
                    empleado.primer_apellido,
                    empleado.segundo_apellido,
                    empleado.email,
                    empleado.telefono,
                    empleado.fecha_ingreso.isoformat() if empleado.fecha_ingreso else "",
                    empleado.eps,
                    empleado.afp,
                    empleado.arl,
                    empleado.nivel_riesgo_arl,
                    empleado.sede.nombre if empleado.sede_id else "",
                    empleado.area.nombre if empleado.area_id else "",
                    empleado.estado,
                ]
            )
        return buffer.getvalue()
