"""
Borradores de formularios DIAN (`borrador-f2593`, `borrador-f350`): casilla por casilla para digitar en MUISCA.

La prueba central reproduce las casillas de los seis F-2593 de 2025 que SINTEL presento (PDF en `For_simple/`):
si el calculo del borrador no da exactamente lo que se presento, el borrador no sirve.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from apps.contabilidad.services.selectors import persona_por_nit, retenciones_declaracion_selector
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


def _datos_f350(por_concepto_persona, reteiva="0", dif_iva="0"):
    return {
        "practicadas": {
            "RETEFUENTE": {"por_concepto_persona": por_concepto_persona},
            "RETEIVA": {"base": Decimal("0"), "monto": Decimal(reteiva)},
        },
        "cuadre": [
            {"tipo": "RETEFUENTE", "cuenta": "2365", "diferencia": Decimal("0")},
            {"tipo": "RETEIVA", "cuenta": "2367", "diferencia": Decimal(dif_iva)},
        ],
    }


def _grupo(concepto, persona, base, monto, documentos=1):
    return {
        "concepto": concepto,
        "persona": persona,
        "documentos": documentos,
        "base": Decimal(base),
        "monto": Decimal(monto),
    }


@pytest.mark.django_db
def test_borrador_f350_reproduce_el_presentado_octubre_2024(monkeypatch):
    """F-350 3510611697553 (2024-10): compras a juridicas 36/49 y a naturales 86/102; 130 = 136 = 138 = 337.000."""
    datos = _datos_f350(
        [
            _grupo("COMPRAS", "JURIDICA", "10758000", "231000", documentos=3),
            _grupo("COMPRAS", "NATURAL", "2640000", "106000"),
        ]
    )
    monkeypatch.setattr(
        "apps.contabilidad.services.selectors.retenciones_declaracion_selector", lambda i, f: datos
    )
    c = _casillas(borrador_f350(2024, 10))
    assert (c[36]["valor"], c[49]["valor"]) == ("10758000", "231000")
    assert (c[86]["valor"], c[102]["valor"]) == ("2640000", "106000")
    assert all(c[n]["valor"] == "0" for n in (29, 42, 31, 44, 79, 95, 131, 134, 137))
    assert c[130]["valor"] == c[136]["valor"] == c[138]["valor"] == "337000"
    assert "3 retencion(es)" in c[49]["origen"]


@pytest.mark.django_db
def test_borrador_f350_redondea_iva_y_avisa_lo_que_no_ubica(monkeypatch):
    datos = _datos_f350(
        [
            _grupo("HONORARIOS", "JURIDICA", "3200400", "352044", documentos=2),
            _grupo("SIN_CLASIFICAR", "NATURAL", "1000000", "40000"),
            _grupo("SERVICIOS", None, "500000", "20000"),
        ],
        reteiva="47370",
        dif_iva="10",
    )
    monkeypatch.setattr(
        "apps.contabilidad.services.selectors.retenciones_declaracion_selector", lambda i, f: datos
    )
    b = borrador_f350(2026, 1)
    c = _casillas(b)
    assert (c[29]["valor"], c[42]["valor"]) == ("3200000", "352000")
    assert c[131]["valor"] == c[134]["valor"] == "47000"
    assert c[130]["valor"] == "352000"  # lo no ubicado no entra: se avisa
    assert b["total_a_pagar"] == c[138]["valor"] == "399000"
    texto = " ".join(b["avisos"])
    assert "sin concepto DIAN" in texto and "sin tercero" in texto and "2367 no cuadra" in texto


@pytest.mark.parametrize(
    ("nit", "persona"),
    [
        ("901123299", "JURIDICA"),
        ("9011232991", "JURIDICA"),
        ("800.123.456-7", "JURIDICA"),
        ("79123456", "NATURAL"),
        ("1023456789", "NATURAL"),
        ("", None),
        (None, None),
    ],
)
def test_persona_por_nit(nit, persona):
    assert persona_por_nit(nit) == persona


@pytest.mark.django_db
def test_selector_separa_juridicas_y_naturales_por_el_tercero_del_asiento():
    from apps.contabilidad.models import AsientoContable, MovimientoContable, Retencion

    for n, nit in ((1, "900111222"), (2, "79123456")):
        asiento = AsientoContable.objects.create(
            numero=f"PN-{n}",
            fecha="2026-05-06",
            descripcion="x",
            estado="APROBADO",
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=n,
        )
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo="236540", haber=Decimal("25"), tercero_nit=nit
        )
        Retencion.objects.create(
            tipo="RETEFUENTE",
            porcentaje=Decimal("2.5"),
            base=Decimal("1000"),
            monto=Decimal("25"),
            documento_origen_app="facturas",
            documento_origen_modelo="Factura",
            documento_origen_id=n,
            naturaleza="COMPRA",
            concepto="COMPRAS",
        )
    datos = retenciones_declaracion_selector(date(2026, 5, 1), date(2026, 5, 31))
    grupos = datos["practicadas"]["RETEFUENTE"]["por_concepto_persona"]
    assert [(g["concepto"], g["persona"], g["monto"]) for g in grupos] == [
        ("COMPRAS", "JURIDICA", Decimal("25")),
        ("COMPRAS", "NATURAL", Decimal("25")),
    ]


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
