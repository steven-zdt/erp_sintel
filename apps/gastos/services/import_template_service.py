"""
GastoImportTemplateService -- genera la plantilla .xlsx descargable para
la importacion masiva de gastos (Documentos Soporte).

Mismo mirror que `apps/empleados/services/import_template_service.py`
-- los codigos validos se leen en vivo del catalogo real, nunca
hardcodeados aqui.
"""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from apps.gastos.choices.categoria_contable import CATEGORIA_CONTABLE_CHOICES

_HEADERS = (
    "Proveedor NIT",
    "Numero Resolucion",
    "Fecha",
    "Subtotal",
    "Numero Documento Proveedor",
    "Categoria Contable",
    "Descripcion",
    "Sede",
    "Facturable",
)

_EJEMPLO = (
    "900298074",
    "",
    "2026-01-15",
    "150000",
    "FV-0001",
    "PAPELERIA_UTILES",
    "Compra de papeleria para oficina",
    "",
    "NO",
)


class GastoImportTemplateService:
    @staticmethod
    def generar_xlsx() -> bytes:
        wb = Workbook()

        ws = wb.active
        ws.title = "Gastos"
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="2E6E4E", end_color="2E6E4E", fill_type="solid")
        ws.append(_HEADERS)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
        ws.append(_EJEMPLO)
        for i, _h in enumerate(_HEADERS, start=1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = 24

        hoja_notas = wb.create_sheet("Notas")
        hoja_notas.append(["'Proveedor NIT' debe ser un Proveedor ya existente -- no se autocrea."])
        hoja_notas.append(
            [
                "'Numero Resolucion' es opcional -- si lo deja vacio, se usa la Resolución DIAN vigente de la empresa (debe existir y ser única)."
            ]
        )
        hoja_notas.append(
            [
                "Las retenciones (Retefuente/ReteICA/ReteIVA) se calculan automáticamente desde la configuración del Proveedor -- no se incluyen en esta plantilla."
            ]
        )
        hoja_notas.append([])
        hoja_notas.append(["Categoria Contable (columna 'Categoria Contable', opcional)"])
        for codigo, nombre in CATEGORIA_CONTABLE_CHOICES:
            hoja_notas.append([codigo, nombre])
        hoja_notas.column_dimensions["A"].width = 90
        hoja_notas.column_dimensions["B"].width = 35

        buffer = io.BytesIO()
        wb.save(buffer)
        return buffer.getvalue()
