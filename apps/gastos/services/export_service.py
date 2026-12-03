"""
GastoExportService -- exporta el listado de gastos (Documentos Soporte)
a CSV.

Mismo mirror que `apps/empleados/services/export_service.py`."""

from __future__ import annotations

import csv
import io

from apps.core.ejercicios import aplicar_ejercicio
from apps.gastos.models import DocumentoSoporte

_HEADERS = (
    "Consecutivo",
    "Resolucion",
    "Proveedor NIT",
    "Proveedor Razon Social",
    "Fecha",
    "Subtotal",
    "Total",
    "Numero Documento Proveedor",
    "Categoria Contable",
    "Sede",
    "Facturable",
    "Anulado",
)


class GastoExportService:
    @staticmethod
    def generar_csv() -> str:
        # El archivo "Exportar los gastos" descarga la lista que se ve en pantalla: respeta el
        # periodo de trabajo (mismo filtro que `DocumentoSelector.get_list`); `todos` = sin filtro.
        documentos = (
            aplicar_ejercicio(DocumentoSoporte.objects.all(), "fecha")
            .select_related("proveedor", "resolucion_dian", "sede")
            .only(
                "consecutivo",
                "resolucion_dian__numero_resolucion",
                "proveedor__numero_documento",
                "proveedor__razon_social",
                "fecha",
                "subtotal",
                "total",
                "numero_documento_proveedor",
                "categoria_contable",
                "sede__nombre",
                "facturable",
                "anulado",
            )
        )

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(_HEADERS)
        for d in documentos:
            writer.writerow(
                [
                    d.consecutivo,
                    d.resolucion_dian.numero_resolucion if d.resolucion_dian_id else "",
                    d.proveedor.numero_documento,
                    d.proveedor.razon_social,
                    d.fecha.isoformat() if d.fecha else "",
                    d.subtotal,
                    d.total,
                    d.numero_documento_proveedor or "",
                    d.categoria_contable or "",
                    d.sede.nombre if d.sede_id else "",
                    "SI" if d.facturable else "NO",
                    "SI" if d.anulado else "NO",
                ]
            )
        return buffer.getvalue()
