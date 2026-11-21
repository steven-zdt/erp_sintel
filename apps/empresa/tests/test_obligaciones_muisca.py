"""Estado de cuenta DIAN copiado de MUISCA «Consulta Obligacion Financiera» (2026-11-21)."""

import pytest

from apps.empresa.models import ObligacionDian, SincronizacionObligacionesDian

URL = "/api/v1/empresas/obligaciones-muisca/"


def _lectura(**extra):
    filas = [
        {
            "obligacion": "100220013049102",
            "impuesto": "Impuesto sobre las Ventas-IVA",
            "anio": 2020,
            "periodo": 3,
            "estado_saldo": "DEUDA_VENCIDA",
            "valor": "6.420.000",
        },
        {
            "obligacion": "100225012648549",
            "impuesto": "Impuesto sobre las Ventas-IVA",
            "anio": 2025,
            "periodo": 1,
            "estado_saldo": "CON_EXCEDENTE",
            "valor": "2.735.000",
        },
        {
            "obligacion": "100121005571745",
            "impuesto": "Impuesto sobre la Renta y Complementario",
            "anio": 2021,
            "periodo": 1,
            "estado_saldo": "SALDO_A_FAVOR",
            "valor": "918000",
        },
        {
            "obligacion": "102325000228215",
            "impuesto": "Impuesto Unificado Bajo el Regimen Simple de Tributacion",
            "anio": 2025,
            "periodo": 1,
            "estado_saldo": "AL_DIA",
            "valor": "0",
        },
    ]
    return {
        "consultado_en": "2026-11-21T11:40:00-05:00",
        "fuente": "MUISCA Consulta Obligacion Financiera",
        "nota": "sin intereses",
        "filas": filas,
        **extra,
    }


@pytest.mark.django_db
def test_sincronizar_y_estado_de_cuenta(api_admin, api_operador, api_visor, empresa):
    r = api_admin.post(URL + "sincronizar/", _lectura(), format="json")
    assert r.status_code == 201, r.content
    assert r.json()["resumen"]["DEUDA_VENCIDA"] == {"cantidad": 1, "valor": "6420000.00"}

    e = api_operador.get(URL + "estado-cuenta/").json()
    assert e["totales"]["CON_EXCEDENTE"]["valor"] == "2735000.00"
    assert [x["obligacion"] for x in e["estados"]["DEUDA_VENCIDA"]] == ["100220013049102"]
    tipos = {a["tipo"] for a in e["avisos"]}
    assert tipos == {"deuda", "saldo_a_favor", "cruce"}
    assert "art. 817" in next(a for a in e["avisos"] if a["tipo"] == "deuda")["detalle"]

    # el operador lee pero no carga; el visor no ve nada
    assert api_operador.post(URL + "sincronizar/", _lectura(), format="json").status_code == 403
    assert api_visor.get(URL + "estado-cuenta/").status_code == 403


@pytest.mark.django_db
def test_nueva_lectura_reemplaza_la_foto(api_admin, empresa):
    api_admin.post(URL + "sincronizar/", _lectura(), format="json")
    lectura = _lectura()
    lectura["filas"][0]["estado_saldo"] = "AL_DIA"  # la deuda ya se pago
    lectura["filas"][0]["valor"] = "0"
    lectura["filas"] = lectura["filas"][:2]
    assert api_admin.post(URL + "sincronizar/", lectura, format="json").status_code == 201
    assert ObligacionDian.objects.get(obligacion="100220013049102").estado_saldo == "AL_DIA"
    assert not ObligacionDian.objects.get(obligacion="100121005571745").vigente
    assert SincronizacionObligacionesDian.objects.count() == 2
    assert api_admin.get(URL).json()["count"] == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    "cambio",
    [
        {"valor": "6.420.000,50"},  # formato que no se lee con certeza
        {"obligacion": "abc"},
        {"estado_saldo": "OTRO"},
    ],
)
def test_una_fila_dudosa_rechaza_toda_la_carga(api_admin, empresa, cambio):
    lectura = _lectura()
    lectura["filas"][1].update(cambio)
    r = api_admin.post(URL + "sincronizar/", lectura, format="json")
    assert r.status_code in (400, 422)
    assert ObligacionDian.objects.count() == 0
