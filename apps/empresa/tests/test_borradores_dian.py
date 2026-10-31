"""
Borradores de formularios DIAN (`borrador-f2593`, `borrador-f350`): casilla por casilla para digitar en MUISCA.

La prueba central reproduce las casillas de los seis F-2593 de 2025 que SINTEL presento (PDF en `For_simple/`):
si el calculo del borrador no da exactamente lo que se presento, el borrador no sirve.
"""

from decimal import Decimal
from pathlib import Path

import pytest

from apps.empresa.models import DeclaracionDian, Sede
from apps.empresa.services.borradores_dian import (
    _mil,
    borrador_f350,
    borrador_f2593,
    calcular_f2593,
    rango_bimestre,
)
from apps.facturas.models import Factura
from services.declaraciones_dian import leer_f2593
from services.declaraciones_dian.f2593 import FILAS

CARPETA = Path(__file__).resolve().parents[3] / "For_simple"
PDFS = sorted(CARPETA.glob("*.pdf")) if CARPETA.exists() else []
requiere_pdfs = pytest.mark.skipif(
    len(PDFS) < 6, reason="F-2593 reales (For_simple) no disponibles"
)

URL_F2593 = "/api/v1/empresas/borrador-f2593/"
URL_F350 = "/api/v1/empresas/borrador-f350/"

# clave de entrada del borrador -> clave del lector del PDF
ENTRADA_DESDE_PDF = {
    "ingresos_brutos": "ingresos_brutos",
    "ingresos_no_constitutivos": "ingresos_no_constitutivos",
    "componente_ica": "anticipo_componente_ica",
    "aportes_pension": "aportes_pension_pagados",
    "excedente_aportes_anterior": "excedente_aportes_bimestre_anterior",
    "retenciones_previas": "retenciones_previas_al_simple",
    "excedente_anticipo_anterior": "excedente_anticipo_bimestre_anterior",
    "saldo_favor_simple_anterior": "saldo_favor_simple_anio_anterior",
    "intereses_anticipo": "intereses_anticipo",
    "pagos_anteriores_anticipo": "pagos_anteriores_anticipo",
    "iva_generado": "iva_generado",
    "iva_descontable": "iva_descontable",
    "saldo_favor_iva_anterior": "saldo_favor_iva_anio_anterior",
    "excedente_iva_anterior": "excedente_iva_bimestre_anterior",
    "reteiva_sufrida": "reteiva_practicada_a_la_empresa",
    "intereses_iva": "intereses_iva",
    "pagos_anteriores_iva": "pagos_anteriores_iva",
}


def _leidos():
    return [leer_f2593(p.read_bytes()) for p in PDFS]


# ------------------------------------------------------------------ calculo puro contra lo presentado
@requiere_pdfs
@pytest.mark.parametrize("indice", range(6))
def test_calculo_reproduce_cada_f2593_presentado(indice):
    r = _leidos()[indice]
    v = r["valores"]
    entradas = {k: v.get(pdf, "0") for k, pdf in ENTRADA_DESDE_PDF.items()}
    entradas["tarifa"] = r["tarifa"]
    c = calcular_f2593(entradas)

    esperado = {39 + fila: Decimal(v.get(clave, "0")) for fila, clave in FILAS.items()}
    esperado.update(
        {39 + int(k.split("_")[1]): Decimal(x) for k, x in r["filas_sin_nombre"].items()}
    )
    for casilla, valor in esperado.items():
        if casilla in c:
            assert c[casilla] == valor, f"{r['anio']}-B{r['periodo']} casilla {casilla}"
    # Las que el borrador calcula (no son entradas) quedaron todas comparadas.
    assert {41, 42, 44, 47, 48, 49, 53, 56, 57, 71, 74, 75, 76, 77, 79} <= set(esperado)


@requiere_pdfs
def test_arrastres_entre_bimestres_presentados():
    """Casilla 46 = 48 del bimestre anterior y 69 = 75 del anterior, en los seis de 2025."""
    leidos = sorted(_leidos(), key=lambda r: r["periodo"])
    for antes, despues in zip(leidos, leidos[1:], strict=False):
        va, vd = antes["valores"], despues["valores"]
        assert vd.get("excedente_aportes_bimestre_anterior", "0.00") == va["exceso_aportes_pension"]
        assert vd.get("excedente_iva_bimestre_anterior", "0.00") == va.get("excedente_iva", "0.00")


@requiere_pdfs
def test_tarifa_ica_12_por_mil_reproduce_bimestres_1_a_5():
    for r in _leidos():
        if r["periodo"] == 6:
            continue  # en el B6 se declaro menos ICA que 12 por mil: por eso la tarifa la decide el contador
        v = r["valores"]
        c = calcular_f2593(
            {
                "ingresos_brutos": v["ingresos_brutos"],
                "ingresos_no_constitutivos": v.get("ingresos_no_constitutivos", "0"),
                "tarifa": r["tarifa"],
                "tarifa_ica_por_mil": "12",
            }
        )
        assert c[43] == Decimal(v["anticipo_componente_ica"]), f"B{r['periodo']}"


def test_redondeo_al_mil_mas_cercano():
    assert _mil(Decimal("441984")) == Decimal("442000")
    assert _mil(Decimal("331488")) == Decimal("331000")
    assert _mil(Decimal("500")) == Decimal("1000")
    assert _mil(None) == Decimal("0")


def test_sin_ica_deja_vacias_las_casillas_que_dependen_de_el():
    c = calcular_f2593(
        {
            "ingresos_brutos": "10000000",
            "tarifa": "2",
            "iva_generado": "1900000",
            "iva_descontable": "400000",
        }
    )
    assert c[42] == Decimal("200000")
    assert all(c[k] is None for k in (43, 44, 47, 48, 49, 53, 56, 57, 76, 77))
    assert (c[71], c[74], c[79]) == (Decimal("1500000"), Decimal("1500000"), Decimal("1500000"))


def test_rango_bimestre():
    assert [str(x) for x in rango_bimestre(2026, 1)] == ["2026-01-01", "2026-02-28"]
    assert [str(x) for x in rango_bimestre(2026, 6)] == ["2026-11-01", "2026-12-31"]


# ------------------------------------------------------------------ servicio con datos del ERP
@pytest.fixture
def sede(db):
    return Sede.objects.create(nombre="Sede borradores")


def _declaracion(empresa, anio, periodo, valores):
    return DeclaracionDian.objects.create(
        empresa=empresa,
        formulario="F-2593",
        anio=anio,
        periodo=periodo,
        numero_formulario=f"2593-{anio}-{periodo}",
        tarifa=Decimal("2"),
        valores=valores,
        archivo=f"declaraciones/{anio}-{periodo}.pdf",
        sha256=f"{anio}{periodo}".ljust(64, "0"),
    )


def _venta(sede, n, subtotal, iva, fecha="2026-05-15T10:00:00Z"):
    return Factura.objects.create(
        sede=sede,
        numero=f"BR-{n}",
        prefijo="BR",
        consecutivo=n,
        tipo="FE",
        estado="ACEPTADA",
        naturaleza="VENTA",
        fecha_emision=fecha,
        emisor_nit="901123299",
        emisor_razon_social="SINTEL",
        receptor_nit="900111222",
        receptor_razon_social="CLIENTE",
        subtotal=Decimal(subtotal),
        impuestos=Decimal(iva),
        total=Decimal(subtotal) + Decimal(iva),
        cufe=f"CUFE-BR-{n}-" + "X" * 20,
    )


def _casillas(borrador):
    return {c["casilla"]: c for s in borrador["secciones"] for c in s["casillas"]}


@pytest.mark.django_db
def test_borrador_toma_ventas_y_arrastres_del_bimestre_anterior(empresa, sede):
    _declaracion(
        empresa, 2026, 2, {"exceso_aportes_pension": "5000000.00", "excedente_iva": "1000000.00"}
    )
    _venta(sede, 1, "50000000", "9500000")
    b = borrador_f2593(
        2026, 3, Decimal("2"), tarifa_ica_por_mil=Decimal("12"), aportes_pension=Decimal("900000")
    )
    c = _casillas(b)
    assert c[39]["valor"] == "50000000"
    assert c[42]["valor"] == "1000000"  # 50.000.000 x 2 %
    assert c[43]["valor"] == "600000"  # 50.000.000 x 12 por mil
    assert c[46]["valor"] == "5000000" and "bimestre 2" in c[46]["origen"]
    assert c[47]["valor"] == "400000"  # limitado al componente nacional
    assert c[49]["valor"] == "0"
    assert c[66]["valor"] == "9500000"
    assert c[69]["valor"] == "1000000"
    assert c[74]["valor"] == "8500000"
    assert b["total_a_pagar"] == "9100000"  # ICA 600.000 + IVA 8.500.000
    assert b["f2593_anterior"]["periodo"] == 2


@pytest.mark.django_db
def test_bimestre_1_toma_el_bimestre_6_del_anio_anterior(empresa):
    _declaracion(empresa, 2025, 6, {"exceso_aportes_pension": "7136000.00"})
    b = borrador_f2593(2026, 1, Decimal("2"), tarifa_ica_por_mil=Decimal("12"))
    assert _casillas(b)[46]["valor"] == "7136000"
    assert b["f2593_anterior"] == {"anio": 2025, "periodo": 6, "numero_formulario": "2593-2025-6"}


@pytest.mark.django_db
def test_sin_formulario_anterior_avisa_y_deja_arrastres_en_cero(empresa):
    b = borrador_f2593(2026, 4, Decimal("2"))
    c = _casillas(b)
    assert c[46]["valor"] == "0" and c[69]["valor"] == "0"
    assert c[43]["valor"] is None and b["total_a_pagar"] is None
    texto = " ".join(b["avisos"])
    assert "arrastres" in texto and "tarifa ICA" in texto


@pytest.mark.django_db
def test_borrador_f350_agrupa_por_concepto_y_redondea(monkeypatch):
    datos = {
        "practicadas": {
            "RETEFUENTE": {
                "por_concepto": [
                    {
                        "concepto": "HONORARIOS",
                        "documentos": 2,
                        "base": Decimal("3200400"),
                        "monto": Decimal("352044"),
                    },
                    {
                        "concepto": "SIN_CLASIFICAR",
                        "documentos": 1,
                        "base": Decimal("1000000"),
                        "monto": Decimal("40000"),
                    },
                ],
                "sin_clasificar": 1,
            },
            "RETEIVA": {"base": Decimal("315800"), "monto": Decimal("47370")},
        },
        "cuadre": [
            {"tipo": "RETEFUENTE", "cuenta": "2365", "diferencia": Decimal("0")},
            {"tipo": "RETEIVA", "cuenta": "2367", "diferencia": Decimal("10")},
        ],
    }
    monkeypatch.setattr(
        "apps.contabilidad.services.selectors.retenciones_declaracion_selector", lambda i, f: datos
    )
    b = borrador_f350(2026, 1)
    assert [(f["concepto"], f["base"], f["retencion"]) for f in b["renta"]] == [
        ("Honorarios", "3200000", "352000"),
        ("Sin clasificar", "1000000", "40000"),
    ]
    assert b["iva"] == {"base": "316000", "retencion": "47000"}
    assert b["total_retenciones"] == "439000"
    texto = " ".join(b["avisos"])
    assert (
        "sin concepto DIAN" in texto
        and "2367 no cuadra" in texto
        and "Sin numero de casilla" in texto
    )


# ------------------------------------------------------------------ API
@pytest.mark.django_db
def test_api_permisos_y_validacion(api_admin, api_operador, api_visor):
    params = {"anio": 2026, "bimestre": 3, "tarifa_simple": "2"}
    assert api_visor.get(URL_F2593, params).status_code == 403
    assert api_operador.get(URL_F2593, params).status_code == 200
    sin_tarifa = api_admin.get(URL_F2593, {"anio": 2026, "bimestre": 3})
    assert sin_tarifa.status_code in (400, 422)
    assert "tarifa del Simple" in str(sin_tarifa.data)
    assert api_admin.get(URL_F2593, {**params, "bimestre": 7}).status_code in (400, 422)
    assert api_visor.get(URL_F350, {"periodo": "2026-01"}).status_code == 403
    assert api_operador.get(URL_F350, {"periodo": "2026-01"}).status_code == 200
    assert api_admin.get(URL_F350, {"periodo": "2026-13"}).status_code in (400, 422)
