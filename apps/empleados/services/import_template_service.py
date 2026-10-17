"""
EmpleadoImportTemplateService -- genera la plantilla .xlsx descargable para
la importacion masiva de empleados (PLAN_IMPORTAR_EXPORTAR_EMPLEADOS_
EXCEL_CSV_LOOP.md, LOOP 2.4/5).

Los codigos validos de EPS/AFP/ARL/Nivel de riesgo se listan en una hoja
aparte, SIEMPRE leidos en vivo desde `choices.py` -- nunca hardcodeados en
este archivo, para que si el catalogo cambia la plantilla cambie sola
(mismo criterio del plan, seccion 2.4).
"""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from apps.empleados.choices import AFP_CHOICES, ARL_CHOICES, EPS_CHOICES, RIESGO_ARL_CHOICES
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
)

_EJEMPLO = (
    "CC",
    "1234567890",
    "Juan",
    "",
    "Perez",
    "Gomez",
    "juan.perez@ejemplo.com",
    "3001234567",
    "2026-01-15",
    "EPS004",
    "AFP002",
    "ARL002",
    "I",
    "",
    "",
)


class EmpleadoImportTemplateService:
    @staticmethod
    def generar_xlsx() -> bytes:
        wb = Workbook()

        ws = wb.active
        ws.title = "Empleados"
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="2E6E4E", end_color="2E6E4E", fill_type="solid")
        ws.append(_HEADERS)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
        ws.append(_EJEMPLO)
        for i, _ in enumerate(_HEADERS, start=1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = 20

        hoja_codigos = wb.create_sheet("Codigos Validos")
        hoja_codigos.append(["Tipo Documento (columna 'Tipo Documento')"])
        for codigo, nombre in Empleado.TIPO_DOC:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["EPS (columna 'EPS')"])
        for codigo, nombre in EPS_CHOICES:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["AFP (columna 'AFP')"])
        for codigo, nombre in AFP_CHOICES:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["ARL (columna 'ARL')"])
        for codigo, nombre in ARL_CHOICES:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["Nivel Riesgo ARL (columna 'Nivel Riesgo ARL', opcional, default I)"])
        for codigo, nombre in RIESGO_ARL_CHOICES:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.column_dimensions["A"].width = 45
        hoja_codigos.column_dimensions["B"].width = 35

        buffer = io.BytesIO()
        wb.save(buffer)
        return buffer.getvalue()
