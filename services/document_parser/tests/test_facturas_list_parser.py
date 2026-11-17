"""
Tests unitarios del parser de listados DIAN para Facturas
(PLAN_FACTURAS_IMPORTACION_LISTADOS_DIAN LOOP 3 + LOOP 12).

No requieren base de datos -- son funciones puras sobre bytes.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pytest

from services.document_parser.facturas.dian_list_contract import (
    build_column_mapping,
    normalize_header,
    normalize_row,
    parse_dian_amount,
    parse_dian_date,
)
from services.document_parser.facturas.list_parser import (
    InvoiceListParseError,
    detect_list_format,
    list_excel_sheets,
    parse_invoice_list,
)

pd = pytest.importorskip("pandas")


# ──────────────────────────────────────────────────────────────────────────
# Helpers de fixtures (generados en memoria, no se commitean binarios)
# ──────────────────────────────────────────────────────────────────────────

CSV_HEADERS = [
    "Tipo de Documento",
    "Numero de Documento",
    "Fecha de Emision",
    "NIT Emisor",
    "Emisor",
    "NIT Receptor",
    "Receptor",
    "Importe Total",
    "Estado",
    "CUFE",
]


def _csv_rows(n: int) -> list[list[str]]:
    rows = []
    for i in range(1, n + 1):
        rows.append(
            [
                "Factura Electronica",
                f"FV-{i:04d}",
                "15/01/2026",
                "901123299",
                "SINTEL SAS",
                "900298074",
                "CLIENTE SAS",
                "1.500.000,00",
                "Aceptado",
                f"cufe-{i:04d}",
            ]
        )
    return rows


def _build_csv_bytes(n: int, delimiter: str = ",", bom: bool = False) -> bytes:
    # Usar csv.writer (no join manual) -- el importe formato colombiano
    # ("1.500.000,00") lleva una coma embebida que join() rompe en CSV
    # delimitado por coma; csv.writer la encierra en comillas correctamente,
    # igual que lo haria un export real.
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter)
    writer.writerow(CSV_HEADERS)
    for row in _csv_rows(n):
        writer.writerow(row)
    data = buf.getvalue().encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    return data


def _build_xlsx_bytes(n: int, sheets: dict[str, int] | None = None) -> bytes:
    buf = io.BytesIO()
    sheets = sheets or {"Hoja1": n}
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for sheet_name, count in sheets.items():
            df = pd.DataFrame(_csv_rows(count), columns=CSV_HEADERS)
            df.to_excel(writer, sheet_name=sheet_name, index=False)
    return buf.getvalue()


def _build_xls_bytes(n: int) -> bytes:
    xlwt = pytest.importorskip("xlwt")
    buf = io.BytesIO()
    wb = xlwt.Workbook()
    ws = wb.add_sheet("Hoja1")
    for col, header in enumerate(CSV_HEADERS):
        ws.write(0, col, header)
    for row_idx, row in enumerate(_csv_rows(n), start=1):
        for col, value in enumerate(row):
            ws.write(row_idx, col, value)
    wb.save(buf)
    return buf.getvalue()


# ──────────────────────────────────────────────────────────────────────────
# dian_list_contract.py
# ──────────────────────────────────────────────────────────────────────────


def test_normalize_header_strips_accents_and_spaces():
    assert normalize_header("Número de Documento") == "numero_de_documento"
    assert normalize_header("NIT Emisor") == "nit_emisor"


def test_build_column_mapping_recognizes_known_aliases():
    mapping = build_column_mapping(CSV_HEADERS)
    assert mapping["Numero de Documento"] == "document_number"
    assert mapping["NIT Emisor"] == "emitter_nit"
    assert mapping["NIT Receptor"] == "receiver_nit"
    assert mapping["CUFE"] == "cufe"


def test_build_column_mapping_ignores_unknown_columns():
    headers = ["Columna Rara Sin Sentido", "NIT Emisor"]
    mapping = build_column_mapping(headers)
    assert "Columna Rara Sin Sentido" not in mapping
    assert mapping["NIT Emisor"] == "emitter_nit"


def test_build_column_mapping_partial_only_maps_known_fields():
    """CSV con columnas parcialmente mapeadas: lo desconocido queda fuera, no se inventa."""
    headers = ["NIT Emisor", "Columna X", "Columna Y"]
    mapping = build_column_mapping(headers)
    assert mapping == {"NIT Emisor": "emitter_nit"}


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("15/01/2026", date(2026, 1, 15)),
        ("2026-01-15", date(2026, 1, 15)),
        ("2026/01/15", date(2026, 1, 15)),
        ("", None),
        (None, None),
        ("fecha-invalida", None),
    ],
)
def test_parse_dian_date(raw, expected):
    assert parse_dian_date(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1.500.000,00", Decimal("1500000.00")),  # formato colombiano
        ("1,500,000.00", Decimal("1500000.00")),  # formato internacional
        ("100.5", Decimal("100.5")),
        ("582992", Decimal("582992")),
        ("", None),
        (None, None),
    ],
)
def test_parse_dian_amount(raw, expected):
    assert parse_dian_amount(raw) == expected


def test_normalize_row_preserves_nit_with_hyphen_as_text():
    mapping = {"NIT Emisor": "emitter_nit"}
    row = normalize_row({"NIT Emisor": "901-123-299"}, mapping, row_number=1)
    assert row["emitter_nit"] == "901-123-299"


def test_normalize_row_preserves_leading_zeros_in_document_number():
    mapping = {"Numero de Documento": "document_number"}
    row = normalize_row({"Numero de Documento": "00123"}, mapping, row_number=1)
    assert row["document_number"] == "00123"


def test_normalize_row_missing_fields_are_none_not_invented():
    row = normalize_row({}, {}, row_number=1)
    for field in ("document_number", "emitter_nit", "cufe", "total"):
        assert row[field] is None


def test_normalize_row_splits_events_list():
    mapping = {"Eventos": "events"}
    row = normalize_row({"Eventos": "Enviado; Recibido; Aceptado"}, mapping, row_number=1)
    assert row["events"] == ["Enviado", "Recibido", "Aceptado"]


# ──────────────────────────────────────────────────────────────────────────
# list_parser.py — CSV
# ──────────────────────────────────────────────────────────────────────────


def test_detect_list_format_by_extension():
    assert detect_list_format("listado.csv", b"a,b\n1,2") == "csv"
    assert detect_list_format("listado.xlsx", b"PK\x03\x04...") == "xlsx"


def test_parse_csv_single_row():
    result = parse_invoice_list(_build_csv_bytes(1), filename="listado.csv")
    assert result["format"] == "csv"
    assert result["row_count"] == 1
    assert result["rows"][0]["document_number"] == "FV-0001"
    assert result["rows"][0]["cufe"] == "cufe-0001"
    assert result["rows"][0]["total"] == Decimal("1500000.00")
    assert result["rows"][0]["issue_date"] == date(2026, 1, 15)


def test_parse_csv_ten_rows_exact_count():
    result = parse_invoice_list(_build_csv_bytes(10), filename="listado.csv")
    assert result["row_count"] == 10
    assert len(result["rows"]) == 10
    assert result["rows"][-1]["document_number"] == "FV-0010"


def test_parse_csv_thousand_rows_exact_count():
    result = parse_invoice_list(_build_csv_bytes(1000), filename="listado.csv")
    assert result["row_count"] == 1000


def test_parse_csv_near_max_rows_limit():
    max_rows = 50
    result = parse_invoice_list(
        _build_csv_bytes(max_rows), filename="listado.csv", max_rows=max_rows
    )
    assert result["row_count"] == max_rows

    with pytest.raises(InvoiceListParseError, match="supera el limite"):
        parse_invoice_list(
            _build_csv_bytes(max_rows + 1), filename="listado.csv", max_rows=max_rows
        )


def test_parse_csv_with_bom():
    result = parse_invoice_list(_build_csv_bytes(3, bom=True), filename="listado.csv")
    assert result["row_count"] == 3
    # El BOM no debe quedar pegado al primer encabezado.
    assert "Tipo de Documento" in result["columns"]


def test_parse_csv_with_semicolon_delimiter():
    result = parse_invoice_list(_build_csv_bytes(5, delimiter=";"), filename="listado.csv")
    assert result["row_count"] == 5
    assert result["rows"][0]["emitter_nit"] == "901123299"


def test_parse_csv_with_comma_delimiter():
    result = parse_invoice_list(_build_csv_bytes(5, delimiter=","), filename="listado.csv")
    assert result["row_count"] == 5


def test_parse_csv_empty_raises():
    with pytest.raises(InvoiceListParseError):
        parse_invoice_list(b"", filename="listado.csv")

    with pytest.raises(InvoiceListParseError):
        parse_invoice_list(b"   \n  ", filename="listado.csv")


def test_parse_csv_unknown_columns_still_parses_known_ones():
    content = b"Columna Rara,NIT Emisor\nvalor1,901123299\n"
    result = parse_invoice_list(content, filename="listado.csv")
    assert result["row_count"] == 1
    assert result["rows"][0]["emitter_nit"] == "901123299"
    assert "no_columns_mapped" not in result["warnings"]


def test_parse_csv_drops_only_fully_blank_rows():
    """LOOP 3 gate: filas de entrada == filas parseadas, salvo vacias."""
    content = (
        b"NIT Emisor,Emisor\n"
        b"901123299,SINTEL\n"
        b",\n"  # fila completamente vacia -- se descarta
        b"900298074,CLIENTE\n"
    )
    result = parse_invoice_list(content, filename="listado.csv")
    assert result["row_count"] == 2


# ──────────────────────────────────────────────────────────────────────────
# list_parser.py — Excel (XLSX / XLS)
# ──────────────────────────────────────────────────────────────────────────


def test_parse_xlsx_valid():
    result = parse_invoice_list(_build_xlsx_bytes(7), filename="listado.xlsx")
    assert result["format"] == "xlsx"
    assert result["row_count"] == 7
    assert result["sheet"] == "Hoja1"
    assert result["rows"][0]["document_number"] == "FV-0001"


def test_parse_xls_valid():
    result = parse_invoice_list(_build_xls_bytes(4), filename="listado.xls")
    assert result["format"] == "xls"
    assert result["row_count"] == 4
    assert result["rows"][0]["emitter_nit"] == "901123299"


def test_parse_xlsx_multiple_sheets_selects_requested_sheet():
    content = _build_xlsx_bytes(0, sheets={"Enviados": 3, "Recibidos": 5})
    sheets = list_excel_sheets(content, filename="listado.xlsx")
    assert sheets == ["Enviados", "Recibidos"]

    result = parse_invoice_list(content, filename="listado.xlsx", sheet_name="Recibidos")
    assert result["row_count"] == 5
    assert result["sheet"] == "Recibidos"


def test_parse_xlsx_empty_sheet_raises_or_warns():
    content = _build_xlsx_bytes(0)
    result = parse_invoice_list(content, filename="listado.xlsx")
    assert result["row_count"] == 0
    assert "sheet_empty_after_dropna" in result["warnings"]


def test_parse_xls_uses_xlrd_not_openpyxl():
    """
    PLAN H7: .xls (OLE2 binario) no debe intentar leerse con openpyxl.
    Si el engine fuera incorrecto, _build_xls_bytes() (escrito con xlwt,
    formato OLE2 real) fallaria al parsear.
    """
    result = parse_invoice_list(_build_xls_bytes(2), filename="reporte.xls")
    assert result["row_count"] == 2


# ──────────────────────────────────────────────────────────────────────────
# Reporte oficial "Documentos recibidos/enviados": columna combinada CUFE/CUDE
# (AUDITORIA_CONTABILIDAD_DIAN_2026.md H7). Antes NO se mapeaba -> la conciliacion
# caia a numero+NIT y no detectaba bien las compras faltantes.
# ──────────────────────────────────────────────────────────────────────────


def test_columna_combinada_cufe_cude_se_mapea():
    headers = ["Tipo de documento", "CUFE/CUDE", "Folio", "NIT Emisor", "Total"]
    assert build_column_mapping(headers)["CUFE/CUDE"] == "cufe"


def test_combinada_factura_va_a_cufe():
    mapping = build_column_mapping(["Tipo de documento", "CUFE/CUDE", "NIT Emisor"])
    row = normalize_row(
        {
            "Tipo de documento": "Factura electrónica",
            "CUFE/CUDE": "ABC123FE",
            "NIT Emisor": "900480569",
        },
        mapping,
        row_number=1,
    )
    assert row["cufe"] == "ABC123FE"
    assert row["cude"] is None


def test_combinada_nota_credito_va_a_cude():
    mapping = build_column_mapping(["Tipo de documento", "CUFE/CUDE", "NIT Emisor"])
    row = normalize_row(
        {
            "Tipo de documento": "Nota de crédito electrónica",
            "CUFE/CUDE": "XYZ789NC",
            "NIT Emisor": "901349813",
        },
        mapping,
        row_number=2,
    )
    assert row["cude"] == "XYZ789NC"
    assert row["cufe"] is None


def test_combinada_nota_debito_sigue_en_cufe():
    mapping = build_column_mapping(["Tipo de documento", "CUFE/CUDE"])
    row = normalize_row(
        {"Tipo de documento": "Nota de débito electrónica", "CUFE/CUDE": "NDCODE"},
        mapping,
        row_number=3,
    )
    assert row["cufe"] == "NDCODE"
    assert row["cude"] is None


def test_columna_iva_se_captura():
    mapping = build_column_mapping(["Folio", "IVA", "Total"])
    assert mapping["IVA"] == "iva"
    row = normalize_row({"Folio": "1", "IVA": "5071.23", "Total": "62502"}, mapping, row_number=1)
    assert row["iva"] == Decimal("5071.23")
    assert row["total"] == Decimal("62502")


def test_sin_columna_iva_queda_none():
    mapping = build_column_mapping(["Folio", "Total"])
    row = normalize_row({"Folio": "1", "Total": "100"}, mapping, row_number=1)
    assert row["iva"] is None
