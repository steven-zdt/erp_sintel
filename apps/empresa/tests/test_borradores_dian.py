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
from apps.empresa.services import borradores_dian
from apps.empresa.services.borradores_dian import (
    _mil,
    borrador_f350,
    borrador_f2593,
    calcular_f2593,
    rango_bimestre,
    tarifa_sugerida,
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
def test_bimestre_1_no_arrastra_el_bimestre_6_del_anio_anterior(empresa):
    """Instructivo oficial del 2593: 46, 51 y 69 vienen del bimestre anterior DEL MISMO ANO (MUISCA bloquea la 46 en
    0 en el B1 de 2026). Antes el ERP traia el exceso de pension del B6 del ano anterior."""
    _declaracion(
        empresa, 2025, 6, {"exceso_aportes_pension": "7136000.00", "excedente_iva": "500000.00"}
    )
    b = borrador_f2593(2026, 1, Decimal("2"), tarifa_ica_por_mil=Decimal("12"))
    c = _casillas(b)
    assert c[46]["valor"] == "0" and c[51]["valor"] == "0" and c[69]["valor"] == "0"
    assert b["f2593_anterior"] is None
    assert any("Bimestre 1" in a and "68" in a for a in b["avisos"])


@pytest.mark.django_db
def test_sin_formulario_anterior_avisa_y_deja_arrastres_en_cero(empresa, monkeypatch):
    # sin tarifa ICA del ano ni F-2593 presentado: el ICA no se adivina
    monkeypatch.setattr(borradores_dian, "TARIFA_ICA_REPORTADA_POR_ANIO", {})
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
    # Sin tarifa ya no se rechaza: se sugiere la del tramo de ingresos en UVT (rotulada, la confirma el contador).
    sin_tarifa = api_admin.get(URL_F2593, {"anio": 2026, "bimestre": 3})
    assert sin_tarifa.status_code == 200
    c36 = _casillas(sin_tarifa.data)[36]
    assert c36["valor"] == "1.6" and c36["origen"].startswith("Sugerida")
    assert api_admin.get(URL_F2593, {**params, "bimestre": 7}).status_code in (400, 422)
    assert api_visor.get(URL_F350, {"periodo": "2026-01"}).status_code == 403
    assert api_operador.get(URL_F350, {"periodo": "2026-01"}).status_code == 200
    assert api_admin.get(URL_F350, {"periodo": "2026-13"}).status_code in (400, 422)


# ------------------------------------------------------------------ alineacion con los F-2593 de 2025 (2026-11-18)
# (anio, ingresos brutos, tarifa que liquido MUISCA) de los seis F-2593 de 2025.
DECLARADOS_2025 = [
    (37724000, "1.6"),
    (98434000, "2.0"),
    (4366000, "1.6"),
    (71969000, "2.0"),
    (86014000, "2.0"),
    (51818000, "2.0"),
]


@pytest.mark.parametrize("ingresos,tarifa", DECLARADOS_2025)
def test_tarifa_sugerida_coincide_con_la_declarada_en_2025(ingresos, tarifa):
    assert tarifa_sugerida(2025, Decimal(ingresos))["tarifa"] == Decimal(tarifa)


def test_tarifa_sugerida_no_adivina_fuera_de_lo_observado():
    assert tarifa_sugerida(2026, Decimal("140000000")) is None  # > 2.500 UVT: tramo no visto
    assert tarifa_sugerida(2024, Decimal("10000000")) is None  # ano sin UVT registrada
    s = tarifa_sugerida(2026, Decimal("52374000"))  # justo 1.000 UVT 2026: tramo de 2,0 %
    assert s["tarifa"] == Decimal("2.0") and s["hasta_pesos"] == Decimal("130935000")


def test_bimestre_6_se_reproduce_con_la_exclusion_de_ica_de_la_hoja_2():
    """B6 2025: casilla 40 en 0 pero 22.671.000 excluidos solo del ICA (casilla 88): ICA 350.000, no 622.000."""
    c = calcular_f2593(
        {
            "ingresos_brutos": "51818000",
            "ingresos_excluidos_ica": "22671000",
            "tarifa": "2",
            "tarifa_ica_por_mil": "12",
            "aportes_pension": "912000",
            "excedente_aportes_anterior": "6910000",
            "iva_generado": "5538000",
            "iva_descontable": "3889000",
            "reteiva_sufrida": "903000",
        }
    )
    assert (c[84], c[88], c[90]) == (Decimal("51818000"), Decimal("22671000"), Decimal("29147000"))
    assert (c[42], c[43], c[44]) == (Decimal("1036000"), Decimal("350000"), Decimal("686000"))
    assert (c[47], c[48], c[49]) == (Decimal("686000"), Decimal("7136000"), Decimal("0"))
    assert (c[71], c[74], c[76], c[79]) == (
        Decimal("746000"),
        Decimal("746000"),
        Decimal("350000"),
        Decimal("746000"),
    )


def test_sin_exclusion_de_ica_la_base_es_la_casilla_40():
    c = calcular_f2593(
        {
            "ingresos_brutos": "37724000",
            "ingresos_no_constitutivos": "10100000",
            "tarifa": "1.6",
            "tarifa_ica_por_mil": "12",
        }
    )
    assert c[88] == Decimal("10100000") and c[43] == Decimal("331000")  # B1 2025


def test_sin_tarifa_no_calcula_el_anticipo_pero_si_el_iva():
    c = calcular_f2593(
        {"ingresos_brutos": "1000000", "tarifa_ica_por_mil": "12", "iva_generado": "190000"}
    )
    assert c[36] is None and c[42] is None and c[44] is None
    assert c[43] == Decimal("12000") and c[74] == Decimal("190000")


@requiere_pdfs
def test_lector_lee_la_hoja_2_y_las_casillas_77_a_79():
    for r in _leidos():
        ica, v = r["ica"], r["valores"]
        assert Decimal(ica["ingresos_brutos_municipio"]) == Decimal(v["ingresos_brutos"])
        assert Decimal(ica["componente_ica"]) == Decimal(v["anticipo_componente_ica"])
        assert v["valor_a_pagar_iva"] == v["total_pagar_iva"]
        assert v["valor_a_pagar_anticipo"] == v["total_pagar_anticipo"]
        assert not r["filas_sin_nombre"] and not r["advertencias"], r["periodo"]
    b6 = next(r for r in _leidos() if r["periodo"] == 6)
    assert b6["ica"]["excluidos_no_gravados"] == "22671000.00"


@requiere_pdfs
@pytest.mark.parametrize("indice", range(6))
def test_seis_f2593_reproducen_con_tarifa_ica_y_hoja_2(indice):
    """Con la tarifa ICA (no el componente digitado) y la exclusion de la hoja 2, TODAS las casillas cuadran."""
    r = sorted(_leidos(), key=lambda x: x["periodo"])[indice]
    v, ica = r["valores"], r["ica"]
    entradas = {k: v.get(clave) for k, clave in ENTRADA_DESDE_PDF.items() if k != "componente_ica"}
    entradas.update(
        {
            "tarifa": r["tarifa"],
            "tarifa_ica_por_mil": ica["tarifa_por_mil"],
            "ingresos_excluidos_ica": ica["excluidos_no_gravados"],
        }
    )
    c = calcular_f2593(entradas)
    assert c[90] == Decimal(ica["ingresos_gravables"])
    for n, clave in borradores_dian.CLAVE_PRESENTADO.items():
        assert c[n] == Decimal(v[clave]), f"B{r['periodo']} casilla {n}"


@pytest.mark.django_db
def test_arrastre_calculado_si_falta_el_bimestre_anterior(empresa):
    """2026 B2 sin el B1 presentado: se calcula el B1. Por el instructivo oficial, el B1 NO arrastra nada del 2025 B6
    (casillas 46, 51 y 69 solo del mismo ano), aunque el B6 diga 7.136.000 de exceso de pension."""
    d = _declaracion(
        empresa, 2025, 6, {"exceso_aportes_pension": "7136000.00", "excedente_iva": "0.00"}
    )
    d.detalle = {"ica": {"tarifa_por_mil": "12"}}
    d.save()
    b = borrador_f2593(2026, 2)
    c = _casillas(b)
    assert b["arrastres"]["fuente"] == "CALCULADO"
    assert c[46]["valor"] == "0" and "CALCULADO" in c[46]["origen"]
    b1 = borrador_f2593(2026, 1)
    c1 = _casillas(b1)
    assert b1["arrastres"]["fuente"] == "PRIMER_BIMESTRE"
    assert c1[46]["valor"] == "0" and "mismo ano" in c1[46]["origen"]
    # 2026: la tarifa ICA es la que Bogota reporto a la DIAN (16 por mil), no la del ultimo F-2593 de 2025 (12)
    assert c[36]["valor"] == "1.6" and c[43]["origen"].startswith("90 x 16 por mil")
    assert "_arrastres_valores" not in b


@pytest.mark.django_db
def test_pension_sugerida_desde_nomina_y_palancas(empresa, monkeypatch):
    _declaracion(empresa, 2026, 2, {"exceso_aportes_pension": "0.00"})
    monkeypatch.setattr(
        borradores_dian,
        "aportes_pension_sugeridos",
        lambda anio, bim: {
            "valor": Decimal("2400000"),
            "porcentaje": Decimal("12"),
            "base": Decimal("20000000"),
            "nominas": 4,
        },
    )
    b = borrador_f2593(2026, 3, tarifa_ica_por_mil=Decimal("12"))
    c = _casillas(b)
    assert c[45]["valor"] == "2400000" and c[45]["origen"].startswith("Sugerido desde nomina")
    temas = [p["tema"] for p in b["palancas"]]
    assert "Pension del empleador" in temas and "Tarifa SIMPLE" in temas
    # Si el contador informa la casilla 45, se respeta y no se sugiere.
    b2 = borrador_f2593(
        2026, 3, tarifa_ica_por_mil=Decimal("12"), aportes_pension=Decimal("100000")
    )
    assert _casillas(b2)[45]["valor"] == "100000" and b2["sugerencias"]["aportes_pension"] is None


@pytest.mark.django_db
def test_comparacion_con_lo_presentado(empresa, sede):
    _venta(sede, 7, "10000000", "1900000", fecha="2026-05-10T10:00:00Z")
    _declaracion(empresa, 2026, 3, {"ingresos_brutos": "12000000.00", "iva_generado": "1900000.00"})
    b = borrador_f2593(2026, 3, Decimal("1.6"), tarifa_ica_por_mil=Decimal("12"))
    filas = {f["casilla"]: f for f in b["comparacion_presentado"]}
    assert filas[39]["erp"] == "10000000" and filas[39]["diferencia"] == "-2000000"
    assert filas[66]["diferencia"] == "0"


def test_api_liquidacion_periodo_trae_el_f2593_del_bimestre(api_admin, api_visor, empresa):
    url = "/api/v1/empresas/liquidacion-periodo/"
    bim = api_admin.get(url, {"fecha_inicio": "2026-05-01", "fecha_fin": "2026-06-30"})
    assert bim.status_code == 200
    sb = bim.data["simple_bimestral"]
    assert sb["formulario"] == "F-2593" and sb["periodo"] == 3 and "palancas" in sb
    assert bim.data["simple"]["tarifa_sugerida"] == "1.6"
    mes = api_admin.get(url, {"fecha_inicio": "2026-05-01", "fecha_fin": "2026-05-31"})
    assert mes.status_code == 200 and mes.data["simple_bimestral"] is None
    con_datos = api_admin.get(
        url,
        {
            "fecha_inicio": "2026-05-01",
            "fecha_fin": "2026-06-30",
            "ingresos_excluidos_ica": "1000",
            "aportes_pension": "5000",
        },
    )
    c = _casillas(con_datos.data["simple_bimestral"])
    assert c[88]["origen"].startswith("Dato del contador") and c[45]["valor"] == "5000"
    assert api_admin.get(
        url, {"fecha_inicio": "2026-05-01", "fecha_fin": "2026-06-30", "aportes_pension": "-1"}
    ).status_code in (400, 422)
    assert (
        api_visor.get(url, {"fecha_inicio": "2026-05-01", "fecha_fin": "2026-06-30"}).status_code
        == 403
    )


@pytest.mark.django_db
def test_ica_2026_usa_la_tarifa_reportada_por_bogota(empresa, sede):
    """2026 B1 de SINTEL en MUISCA: CIIU 8020 en Bogota = 16 por mil -> ICA 254.000 sobre 15.870.000."""
    d = _declaracion(empresa, 2025, 6, {"exceso_aportes_pension": "0.00", "excedente_iva": "0.00"})
    d.detalle = {"ica": {"tarifa_por_mil": "12"}}
    d.save()
    _venta(sede, 9, "15870000", "2326000", fecha="2026-01-20T10:00:00Z")
    c = _casillas(borrador_f2593(2026, 1))
    assert c[43]["valor"] == "254000"  # = MUISCA casilla 95/43
    assert c[44]["valor"] == "0"  # el ICA es todo el anticipo al 1,6 %
    assert "reporto a la DIAN para 2026" in c[43]["origen"]
    # el contador sigue mandando sobre la tarifa del ano
    c2 = _casillas(borrador_f2593(2026, 1, tarifa_ica_por_mil=Decimal("12")))
    assert c2[43]["valor"] == "190000"


# ── ICA por municipio de prestacion + datos del contador (2026-11-20) ──────────────────────────
@pytest.mark.django_db
def test_hoja2_reparte_el_ica_por_municipio_y_usa_la_pension_del_contador(empresa, sede):
    from apps.empresa.models import DatoContadorF2593

    _venta(sede, 21, "16431000", "0", fecha="2026-05-10T10:00:00Z")  # Bogota (sin municipio)
    chia = _venta(sede, 22, "10090000", "0", fecha="2026-05-11T10:00:00Z")
    Factura.objects.filter(pk=chia.pk).update(municipio_prestacion="25175")
    DatoContadorF2593.objects.create(
        empresa=empresa, anio=2026, periodo=3, aportes_pension=Decimal("1260654"), fuente="PILA"
    )
    # sin la tarifa de Chia el ICA no se calcula (no se adivina) y se avisa
    b = borrador_f2593(2026, 3, Decimal("1.6"))
    c = _casillas(b)
    assert c[43]["valor"] is None and b["total_a_pagar"] is None
    assert any("Falta la tarifa ICA de Chia" in a for a in b["avisos"])
    assert c[45]["valor"] == "1261000" and "PILA" in c[45]["origen"]
    # con la tarifa de Chia (dato del contador) se reparte: Bogota 16 por mil + Chia 7 por mil
    DatoContadorF2593.objects.filter(anio=2026, periodo=3).update(tarifas_ica={"25175": "7"})
    b = borrador_f2593(2026, 3, Decimal("1.6"))
    c = {
        x["casilla"]: x
        for sec in b["secciones"]
        if not sec["titulo"].startswith("Hoja 2")
        for x in sec["casillas"]
    }
    assert c[42]["valor"] == "424000"  # 26.521.000 x 1,6 %
    assert (
        c[43]["valor"] == "334000"
    )  # 16.431.000 x 16 por mil (263.000) + 10.090.000 x 7 por mil (71.000)
    assert c[44]["valor"] == "90000"  # componente nacional...
    assert c[56]["valor"] == "0"  # ...cubierto por la pension
    assert (
        c[84]["valor"] == "16431000" and c[90]["valor"] == "16431000"
    )  # Bogota solo con lo de Bogota
    hoja2 = next(s for s in b["secciones"] if s["titulo"].startswith("Hoja 2"))
    assert any("Chia" in x["concepto"] and x["valor"] == "71000" for x in hoja2["casillas"])


# ── Bloqueos y trazabilidad (plan DIAN 1.1-1.3, 2026-11-20) ────────────────────────────────────
@pytest.mark.django_db
def test_bloqueos_por_hueco_de_numeracion_revisar_y_arrastre_distinto(empresa, sede):
    v1 = _venta(sede, 394, "1000000", "190000", fecha="2026-10-15T10:00:00Z")
    Factura.objects.filter(pk=v1.pk).update(numero="FST394")
    v2 = _venta(sede, 397, "1000000", "190000", fecha="2026-11-03T10:00:00Z")
    Factura.objects.filter(pk=v2.pk).update(numero="FST397", modalidad_iva="REVISAR")
    # el B4 presentado dice 9.000.000 de exceso de pension; el ERP (sin nomina) recalcula 0
    _declaracion(empresa, 2026, 4, {"exceso_aportes_pension": "9000000.00"})
    b = borrador_f2593(2026, 5, Decimal("1.6"))
    texto = " ".join(b["bloqueos"])
    assert "FST395" in texto and "FST396" in texto
    assert "casilla 48" in texto
    assert b["avisos"][0].startswith("BLOQUEO:")
    assert "FST394 (FE)" in b["fuentes"]["ventas"]
    b6 = borrador_f2593(2026, 6, Decimal("1.6"))
    assert any("FST397" in x for x in b6["bloqueos"])  # REVISAR


def _conciliacion_emitidos(filas, inicio="2026-09-01", fin="2026-10-31"):
    """Listado «Documentos emitidos» (Prefijo y Folio separados) conciliado con cobertura COMPLETA."""
    import hashlib

    from apps.empresa.models import Empresa
    from apps.facturas.models import ConciliacionDian, FacturaImportBatch, FacturaImportRow
    from apps.facturas.services.conciliacion_dian_service import ConciliacionDianService

    nit = Empresa.get_solo().nit

    batch = FacturaImportBatch.objects.create(
        filename="emitidos.xlsx",
        format="xlsx",
        sha256=hashlib.sha256(repr(filas).encode()).hexdigest(),
        status=FacturaImportBatch.Status.READY,
        rows_total=len(filas),
    )
    for i, (folio, fecha) in enumerate(filas, start=1):
        FacturaImportRow.objects.create(
            batch=batch,
            row_number=i,
            raw_data={},
            normalized_data={
                "document_number": str(folio),
                "prefix": "FST",
                "issue_date": fecha,
                "total": "1190000",
                "emitter_nit": nit,
                "receiver_nit": "900111222",
                "cufe": f"CUFE-EMITIDO-{folio}-" + "Y" * 20,
            },
            status=FacturaImportRow.Status.VALID,
        )
    return ConciliacionDianService.ejecutar(
        batch,
        cobertura=ConciliacionDian.Cobertura.COMPLETA,
        periodo_inicio=date.fromisoformat(inicio),
        periodo_fin=date.fromisoformat(fin),
    )


@pytest.mark.django_db
def test_listado_de_emitidos_reemplaza_el_bloqueo_por_hueco_de_numeracion(empresa, sede):
    v1 = _venta(sede, 394, "1000000", "190000", fecha="2026-09-15T10:00:00Z")
    Factura.objects.filter(pk=v1.pk).update(numero="FST394")
    v2 = _venta(sede, 397, "1000000", "190000", fecha="2026-11-03T10:00:00Z")
    Factura.objects.filter(pk=v2.pk).update(numero="FST397")
    # sin listado: la sospecha por hueco bloquea
    assert any("FST395, FST396" in x for x in borrador_f2593(2026, 5, Decimal("1.6"))["bloqueos"])

    # la DIAN tiene FST395 (octubre) y no FST396
    _conciliacion_emitidos([(394, "2026-09-15"), (395, "2026-10-20")])
    b = borrador_f2593(2026, 5, Decimal("1.6"))
    texto = " ".join(b["bloqueos"])
    assert "Consecutivos de venta que faltan" not in texto
    assert "faltan en el ERP" in texto and "FST395" in texto and "FST396" not in texto
    assert any("FST396" in x and "sin usar" in x for x in b["avisos"])
    assert b["fuentes"]["emitidos_dian"]["faltan_en_erp"] == ["FST395"]

    # cargado su XML, el bloqueo desaparece
    v3 = _venta(sede, 395, "1000000", "190000", fecha="2026-10-20T10:00:00Z")
    Factura.objects.filter(pk=v3.pk).update(numero="FST395")
    b = borrador_f2593(2026, 5, Decimal("1.6"))
    assert not any("faltan en el ERP" in x for x in b["bloqueos"])
    # el listado no cubre el B6: ahi sigue la sospecha por hueco (FST396 entre FST395 y FST397)
    assert any("FST396" in x for x in borrador_f2593(2026, 6, Decimal("1.6"))["bloqueos"])


@pytest.mark.django_db
def test_palanca_retenciones_indebidas_a_un_simple(empresa, sede):
    from apps.contabilidad.models import Retencion

    v = _venta(sede, 362, "10000000", "1900000", fecha="2026-03-12T10:00:00Z")
    Factura.objects.filter(pk=v.pk).update(numero="FST362", receptor_razon_social="FOCUS")
    comunes = {
        "naturaleza": "VENTA",
        "documento_origen_app": "facturas",
        "documento_origen_modelo": "Factura",
        "documento_origen_id": v.pk,
    }
    Retencion.objects.create(tipo="RETEFUENTE", monto=Decimal("353120"), **comunes)
    Retencion.objects.create(tipo="RETEICA", monto=Decimal("121826"), **comunes)
    Retencion.objects.create(tipo="RETEIVA", monto=Decimal("50000"), **comunes)  # esta si aplica
    Retencion.objects.create(tipo="RETEICA", monto=Decimal("999"), reversada=True, **comunes)

    b = borrador_f2593(2026, 2, Decimal("1.6"))
    palanca = next(x for x in b["palancas"] if x["tema"] == "Retenciones indebidas")
    assert palanca["valor"] == "474946"
    assert {d["tipo"] for d in palanca["documentos"]} == {"RETEFUENTE", "RETEICA"}
    assert "911" in palanca["detalle"] and "FOCUS FST362" in palanca["detalle"]
    # otro bimestre: no aparece
    assert not any(
        x["tema"] == "Retenciones indebidas"
        for x in borrador_f2593(2026, 3, Decimal("1.6"))["palancas"]
    )


@pytest.mark.django_db
def test_tarifa_ica_del_municipio_se_toma_de_otro_bimestre_del_mismo_anio(empresa, sede):
    from apps.empresa.models import DatoContadorF2593

    chia = _venta(sede, 31, "12103000", "0", fecha="2026-08-06T10:00:00Z")
    Factura.objects.filter(pk=chia.pk).update(municipio_prestacion="25175")
    # registrada en el B3; el B4 no tiene dato propio de tarifas
    DatoContadorF2593.objects.create(
        empresa=empresa, anio=2026, periodo=3, tarifas_ica={"25175": "7"}, fuente="MUISCA"
    )
    b = borrador_f2593(2026, 4, Decimal("1.6"))
    assert b["bloqueos"] == [] or not any("tarifa ICA" in x for x in b["bloqueos"])
    hoja2 = next(s for s in b["secciones"] if s["titulo"].startswith("Hoja 2"))
    assert any(
        "Chia" in x["concepto"] and x["valor"] == "85000" for x in hoja2["casillas"]
    )  # 12.103.000 x 7 por mil


@pytest.mark.django_db
def test_api_simula_tarifas_ica_sin_guardar(api_admin, empresa, sede):
    from apps.empresa.models import DatoContadorF2593

    chia = _venta(sede, 41, "10090000", "0", fecha="2026-05-11T10:00:00Z")
    Factura.objects.filter(pk=chia.pk).update(municipio_prestacion="25175")
    r = api_admin.get(
        "/api/v1/empresas/borrador-f2593/",
        {"anio": 2026, "bimestre": 3, "tarifa_simple": "1.6", "tarifas_ica": "25175:7"},
    )
    assert r.status_code == 200, r.content
    hoja2 = next(s for s in r.json()["secciones"] if s["titulo"].startswith("Hoja 2"))
    assert any("Chia" in x["concepto"] and x["valor"] == "71000" for x in hoja2["casillas"])
    assert not DatoContadorF2593.objects.exists()  # simulacion: no guarda nada
    r = api_admin.get(
        "/api/v1/empresas/borrador-f2593/",
        {"anio": 2026, "bimestre": 3, "tarifas_ica": "Chia:7"},
    )
    assert 400 <= r.status_code < 500


@pytest.mark.django_db
def test_venta_de_activos_fijos_casilla_87_ganancia_ocasional_y_bloqueo(empresa, sede):
    """Plan DIAN 1.5: el borrador lee los activos vendidos del bimestre; no aplica nada solo."""
    from apps.inventario.models import ActivoFijo

    vendido = ActivoFijo.Estado.VENDIDO
    ActivoFijo.objects.create(
        codigo="ACT-87",
        nombre="Portatil",
        estado=vendido,
        fecha_adquisicion=date(2025, 6, 1),
        fecha_venta=date(2026, 3, 10),
        valor_venta=Decimal("2500000"),
    )
    ActivoFijo.objects.create(
        codigo="ACT-GO",
        nombre="Camioneta",
        estado=vendido,
        fecha_adquisicion=date(2024, 3, 10),
        fecha_venta=date(2026, 3, 10),
        valor_venta=Decimal("40000000"),
    )
    ActivoFijo.objects.create(codigo="ACT-SIN", nombre="Taladro", estado=vendido)
    ActivoFijo.objects.create(
        codigo="ACT-OTRO",
        nombre="Impresora",
        estado=vendido,
        fecha_adquisicion=date(2025, 1, 1),
        fecha_venta=date(2026, 7, 1),
        valor_venta=Decimal("900000"),
    )

    b = borrador_f2593(2026, 2, Decimal("1.6"))
    activos = b["fuentes"]["activos_vendidos"]
    assert [a["codigo"] for a in activos["casilla_87"]] == ["ACT-87"]
    assert [a["codigo"] for a in activos["ganancia_ocasional"]] == ["ACT-GO"]  # justo 2 anos
    assert [a["codigo"] for a in activos["incompletos"]] == ["ACT-SIN"]  # ACT-OTRO es del B4
    texto = " ".join(b["bloqueos"])
    assert "ACT-SIN" in texto and "ACT-GO" in texto and "ACT-87" not in texto
    assert any("ACT-87" in p["detalle"] and p["valor"] == "2500000" for p in b["palancas"])
    # informativo: la casilla 88 (exclusion del ICA) no cambia sola
    c88 = _casillas(b).get(88)
    assert c88 is None or c88["valor"] in (None, "0")


@pytest.mark.django_db
def test_activo_vendido_admite_registrar_los_datos_de_la_venta(api_admin):
    from apps.inventario.models import ActivoFijo

    a = ActivoFijo.objects.create(
        codigo="ACT-API", nombre="Servidor", estado=ActivoFijo.Estado.VENDIDO
    )
    url = f"/api/v1/inventario/activos/{a.uuid}/"
    r = api_admin.patch(url, {"fecha_venta": "2026-04-02", "valor_venta": "1200000"}, format="json")
    assert r.status_code == 200, r.content
    a.refresh_from_db()
    assert a.fecha_venta == date(2026, 4, 2) and a.valor_venta == Decimal("1200000")
    r = api_admin.patch(url, {"valor_venta": "-1"}, format="json")
    assert 400 <= r.status_code < 500
    r = api_admin.patch(url, {"nombre": "Otro"}, format="json")
    assert 400 <= r.status_code < 500  # el resto sigue cerrado en estado final


def test_vencimiento_f2593_por_ultimo_digito_del_nit():
    v = borradores_dian.vencimiento_f2593
    assert v(2026, 2, "901123299") == date(2026, 6, 23)
    assert v(2026, 5, "901.123.299") == date(2026, 11, 24)
    assert v(2026, 6, "901123299") == date(2027, 1, 25)  # el B6 vence el ano siguiente
    assert v(2026, 1, "800000001") == date(2026, 5, 12)
    assert v(2026, 1, "800000000") == date(2026, 5, 26)  # el 0 es el ultimo
    assert v(2025, 1, "901123299") is None  # sin tabla del ano no se adivina
    assert v(2026, 1, "") is None


@pytest.mark.django_db
def test_borrador_avisa_vencimiento_y_dias_de_mora(empresa, monkeypatch):
    from apps.empresa.models import Empresa

    Empresa.objects.filter(pk=empresa.pk).update(nit="901123299")
    monkeypatch.setattr(borradores_dian.timezone, "localdate", lambda: date(2026, 11, 20))
    b = borrador_f2593(2026, 2, Decimal("1.6"))
    assert b["vencimiento"] == {
        "fecha": "2026-06-23",
        "dias_mora": 150,
        "limite_un_mes": "2026-07-23",
        "supera_un_mes": True,
        "presentado": False,
    }
    assert any(
        "150 dias de mora" in a and "art. 914" in a and "no es automatica" in a for a in b["avisos"]
    )
    b5 = borrador_f2593(2026, 5, Decimal("1.6"))
    assert b5["vencimiento"]["dias_mora"] == 0  # vence el 24 de noviembre
    assert not any("dias de mora" in a for a in b5["avisos"])


def test_limite_un_mes_calendario():
    f = borradores_dian.limite_un_mes_calendario
    assert f(date(2026, 11, 24)) == date(2026, 12, 24)
    assert f(date(2026, 12, 15)) == date(2027, 1, 15)
    assert f(date(2026, 1, 31)) == date(
        2026, 2, 28
    )  # el dia no existe: el ultimo del mes siguiente


@pytest.mark.django_db
def test_borrador_b5_dentro_del_mes_avisa_que_aun_se_sanea(empresa, monkeypatch):
    from apps.empresa.models import Empresa

    Empresa.objects.filter(pk=empresa.pk).update(nit="901123299")
    monkeypatch.setattr(borradores_dian.timezone, "localdate", lambda: date(2026, 12, 4))
    b = borrador_f2593(2026, 5, Decimal("1.6"))
    assert b["vencimiento"]["dias_mora"] == 10
    assert b["vencimiento"]["limite_un_mes"] == "2026-12-24"
    assert b["vencimiento"]["supera_un_mes"] is False
    assert any("antes del 2026-12-24" in a for a in b["avisos"])
