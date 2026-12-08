"""
ProveedorImportTemplateService -- genera la plantilla .xlsx descargable
para la importacion masiva de proveedores.

Mismo mirror que `apps/empleados/services/import_template_service.py`
-- los codigos validos se leen en vivo de los `TextChoices`/listas del
propio `models.py`, nunca hardcodeados aqui.
"""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from apps.core.tipos_suministro import TIPOS_SUMINISTRO
from apps.proveedores.models import Proveedor

_HEADERS = (
    "Tipo Persona",
    "Tipo Documento",
    "Numero Documento",
    "Razon Social",
    "Nombre Comercial",
    "Regimen Tributario",
    "Email Contacto",
    "Telefono Contacto",
    "Direccion",
    "Ciudad",
    "Departamento",
    "Plazo Pago Dias",
    "Banco",
    "Tipo Cuenta",
    "Numero Cuenta",
    "Tipos Suministro",
)

_EJEMPLO = (
    "JURIDICA",
    "NIT",
    "900123456",
    "Distribuciones Ejemplo SAS",
    "",
    "ORDINARIO",
    "contacto@ejemplo.com",
    "3001234567",
    "Calle 10 # 20-30",
    "Bogota",
    "Bogota D.C.",
    "30",
    "",
    "",
    "",
    "Materiales | Equipos",
)


class ProveedorImportTemplateService:
    @staticmethod
    def generar_xlsx() -> bytes:
        wb = Workbook()

        ws = wb.active
        ws.title = "Proveedores"
        header_font = Font(bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="2E6E4E", end_color="2E6E4E", fill_type="solid")
        ws.append(_HEADERS)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
        ws.append(_EJEMPLO[: len(_HEADERS)])
        for i, _h in enumerate(_HEADERS, start=1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = 22

        hoja_codigos = wb.create_sheet("Codigos Validos")
        hoja_codigos.append(["Tipo Persona (columna 'Tipo Persona')"])
        for codigo, nombre in Proveedor.TIPO_PERSONA:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["Tipo Documento (columna 'Tipo Documento')"])
        for codigo, nombre in Proveedor.TIPO_DOCUMENTO:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["Regimen Tributario (columna 'Regimen Tributario')"])
        for codigo, nombre in Proveedor.REGIMEN:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["Tipo Cuenta (columna 'Tipo Cuenta', opcional)"])
        for codigo, nombre in Proveedor.TIPO_CUENTA_BANCARIA:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.append([])
        hoja_codigos.append(["Tipos Suministro (opcional; varios separados por «|»)"])
        for codigo, nombre in TIPOS_SUMINISTRO:
            hoja_codigos.append([codigo, nombre])
        hoja_codigos.column_dimensions["A"].width = 45
        hoja_codigos.column_dimensions["B"].width = 35

        buffer = io.BytesIO()
        wb.save(buffer)
        return buffer.getvalue()
