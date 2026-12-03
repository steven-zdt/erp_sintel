"""Division de un rango en periodos para el escaneo por periodos del Mail Digester."""

from datetime import date

import pytest

from services.maildigester.periodos import dividir_en_periodos


def test_enero_a_octubre_son_diez_meses_y_el_ultimo_se_recorta():
    p = dividir_en_periodos(date(2026, 1, 1), date(2026, 10, 26))
    assert len(p) == 10 and p[0] == (date(2026, 1, 1), date(2026, 1, 31))
    assert p[1] == (date(2026, 2, 1), date(2026, 2, 28)) and p[-1] == (
        date(2026, 10, 1),
        date(2026, 10, 26),
    )


def test_cubre_el_rango_sin_huecos_ni_traslapes():
    p = dividir_en_periodos(date(2025, 11, 15), date(2026, 3, 3))
    assert p[0][0] == date(2025, 11, 15) and p[-1][1] == date(2026, 3, 3)
    for (_, fin), (inicio, _) in zip(p, p[1:], strict=False):
        assert (inicio - fin).days == 1


def test_bisiesto_un_solo_dia_y_semanas():
    assert dividir_en_periodos(date(2028, 2, 1), date(2028, 2, 29)) == [
        (date(2028, 2, 1), date(2028, 2, 29))
    ]
    assert dividir_en_periodos(date(2026, 5, 10), date(2026, 5, 10)) == [
        (date(2026, 5, 10), date(2026, 5, 10))
    ]
    assert dividir_en_periodos(date(2026, 1, 1), date(2026, 1, 15), "semana") == [
        (date(2026, 1, 1), date(2026, 1, 7)),
        (date(2026, 1, 8), date(2026, 1, 14)),
        (date(2026, 1, 15), date(2026, 1, 15)),
    ]


def test_rechaza_rango_invertido_tipo_desconocido_y_rangos_enormes():
    with pytest.raises(ValueError):
        dividir_en_periodos(date(2026, 2, 1), date(2026, 1, 1))
    with pytest.raises(ValueError):
        dividir_en_periodos(date(2026, 1, 1), date(2026, 2, 1), "quincena")
    with pytest.raises(ValueError):
        dividir_en_periodos(date(2015, 1, 1), date(2026, 1, 1))
