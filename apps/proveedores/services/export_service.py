"""
ProveedorExportService -- exporta el listado de proveedores a CSV.

Mismo mirror que `apps/empleados/services/export_service.py` /
`apps/bancos/services/export_service.py`. Query directa y simple
(no reusa un selector de lista que traiga anotaciones de UI que el export
no necesita)."""

from __future__ import annotations

import csv
import io

from apps.core.tipos_suministro import nombres_suministro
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
    "Activo",
    "Tipos Suministro",
)


class ProveedorExportService:
    @staticmethod
    def generar_csv() -> str:
        proveedores = Proveedor.objects.all().only(
            "tipo_persona",
            "tipo_documento",
            "numero_documento",
            "razon_social",
            "nombre_comercial",
            "regimen_tributario",
            "email_contacto",
            "telefono_contacto",
            "direccion",
            "ciudad",
            "departamento",
            "plazo_pago_dias",
            "banco",
            "tipo_cuenta",
            "numero_cuenta",
            "activo",
            "tipos_suministro",
        )

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(_HEADERS)
        for p in proveedores:
            writer.writerow(
                [
                    p.tipo_persona,
                    p.tipo_documento,
                    p.numero_documento,
                    p.razon_social,
                    p.nombre_comercial,
                    p.regimen_tributario,
                    p.email_contacto,
                    p.telefono_contacto,
                    p.direccion,
                    p.ciudad,
                    p.departamento,
                    p.plazo_pago_dias,
                    p.banco,
                    p.tipo_cuenta,
                    p.numero_cuenta,
                    p.activo,
                    nombres_suministro(p.tipos_suministro),
                ]
            )
        return buffer.getvalue()
