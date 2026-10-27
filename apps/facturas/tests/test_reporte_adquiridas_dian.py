"""
Fase 1 del conector DIAN: reporte «Facturas electrónicas adquiridas por año» (preámbulo informativo antes de la
tabla), rechazo de reportes de otro NIT y facturas de listado sin desglose (no se contabilizan; la liquidación avisa).
"""

import io
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import Workbook

from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.empresa.models import Sede
from apps.empresa.services.liquidacion_dian import liquidacion_periodo
from apps.facturas.models import Factura, FacturaImportBatch
from apps.facturas.services.import_batch_business_service import (
    FacturaImportBusinessService,
    FacturaImportError,
)
from services.document_parser.facturas.list_parser import parse_invoice_list

CUFE_1 = "a1" * 48
CUFE_2 = "b2" * 48
ENCABEZADO = [
    "Identificación Emisor Factura",
    "Nombre Emisor Factura",
    "Fecha Emisión",
    "Valor Facturado",
    "Valor Notas Crédito",
    "Valor Notas Débito",
    "Valor Factura / Afectada con Notas Débito - Crédito",
    "Valor Susceptible Beneficio",
    "Medios De Pago",
    "Num_factura_venta",
    "CUFE (Codigo Único De Factura Electrónica)",
]


def _reporte(nit: str = "901123299", nombre: str = "SINTEL TECNOLOGY SAS") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["Nombre", "Informe de Facturas electrónicas adquiridas por año"])
    ws.append(["Corte", "Esta información se generó con fecha de corte 31 de enero de 2026"])
    ws.append(["Año Gravable", "2025"])
    ws.append(["NIT", nit])
    ws.append(["Nombre o razón social", nombre])
    ws.append([])
    ws.append(["Esta es una herramienta de consulta con datos de facturación electrónica"])
    ws.append([])
    ws.append(ENCABEZADO)
    ws.append(
        [
            "860502609",
            "DHL EXPRESS",
            "2025-12-26",
            184153,
            0,
            0,
            184153,
            0,
            "Efectivo",
            "CRA1",
            CUFE_1,
        ]
    )
    ws.append(
        [
            "800007813",
            "VANTI S.A. ESP",
            "2025-08-19",
            59633,
            0,
            0,
            59633,
            59633,
            "Electrónicos",
            "F15B1",
            CUFE_2,
        ]
    )
    ws.append([])
    ws.append(["2 Facturas procesadas disponibles tomadas desde el Sistema de Facturación DIAN"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ parser
def test_el_parser_encuentra_el_encabezado_despues_del_preambulo():
    r = parse_invoice_list(_reporte(), filename="report.xlsx")
    assert r["row_count"] == 2
    assert "header_row_detected:9" in r["warnings"]
    assert any(w.startswith("footer_rows_skipped") for w in r["warnings"])
    primera = r["rows"][0]
    assert primera["document_number"] == "CRA1"
    assert primera["emitter_nit"] == "860502609"
    assert primera["total"] == Decimal("184153")
    assert primera["cufe"] == CUFE_1
    assert primera["issue_date"] == date(2025, 12, 26)
    # el reporte de adquiridas no trae al adquirente en las filas: es el titular del reporte
    assert primera["receiver_nit"] == "901123299"
    assert r["titular_nit"] == "901123299"
    assert r["preambulo"]["ano_gravable"] == "2025"


def test_un_listado_sin_preambulo_se_lee_como_siempre():
    wb = Workbook()
    ws = wb.active
    ws.append(["Numero", "NIT Emisor", "NIT Receptor", "Total", "CUFE"])
    ws.append(["F-1", "900111222", "901123299", 1000, CUFE_1])
    buf = io.BytesIO()
    wb.save(buf)
    r = parse_invoice_list(buf.getvalue(), filename="listado.xlsx")
    assert r["row_count"] == 1
    assert r["titular_nit"] is None
    assert not any(w.startswith("header_row_detected") for w in r["warnings"])
    assert r["rows"][0]["receiver_nit"] == "901123299"


# ------------------------------------------------------------------ importador
@pytest.fixture
def sintel(empresa):
    empresa.nit, empresa.dv = "901123299", "1"
    empresa.save()
    return empresa


@pytest.mark.django_db
def test_preview_acepta_el_reporte_de_la_empresa(sintel):
    batch, reutilizado = FacturaImportBusinessService.preview_batch(
        filename="report.xlsx", content=_reporte(), max_rows=100
    )
    assert reutilizado is False
    assert batch.rows_total == 2
    assert batch.metadata["preambulo"]["ano_gravable"] == "2025"
    assert batch.metadata["receiver_nits"] == ["901123299"]


@pytest.mark.django_db
def test_preview_rechaza_el_reporte_de_otro_nit(sintel):
    with pytest.raises(FacturaImportError, match="NIT 80812739"):
        FacturaImportBusinessService.preview_batch(
            filename="otro.xlsx",
            content=_reporte(nit="80812739", nombre="OTRA PERSONA"),
            max_rows=100,
        )
    batch = FacturaImportBatch.objects.get()
    assert batch.status == FacturaImportBatch.Status.FAILED
    assert batch.metadata["error"] == "reporte_de_otro_nit"
    assert Factura.objects.count() == 0


# ------------------------------------------------------------------ facturas de listado sin desglose
def _factura_de_listado(sede, n):
    return Factura.objects.create(
        sede=sede,
        numero=f"LS-{n}",
        prefijo="LS",
        consecutivo=n,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="COMPRA",
        source_system=Factura.SourceSystem.DIAN_LISTADO,
        fecha_emision="2026-07-15T10:00:00Z",
        emisor_nit="900111222",
        emisor_razon_social="PROVEEDOR",
        receptor_nit="901123299",
        receptor_razon_social="SINTEL",
        subtotal=Decimal("0"),
        impuestos=Decimal("0"),
        total=Decimal("119000"),
        cufe=f"CUFE-LS-{n}-" + "X" * 20,
    )


@pytest.mark.django_db
def test_la_factura_de_listado_sin_desglose_no_se_contabiliza_y_la_liquidacion_avisa(sintel):
    sede = Sede.objects.create(nombre="Sede listado")
    _factura_de_listado(sede, 1)

    assert ExtractorFacturas().extraer_pendientes() == []

    r = liquidacion_periodo(date(2026, 7, 1), date(2026, 8, 31))
    assert r["compras"]["sin_desglose"] == 1
    assert any("sin desglose" in a for a in r["avisos"])
    assert r["compras"]["base_neta"] == Decimal("0.00")
