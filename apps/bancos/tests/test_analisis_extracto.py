"""
Analisis previo del extracto (`POST /api/v1/bancos/extractos/analizar/`): el archivo manda. De el salen la cuenta y
el periodo (el mes de HASTA, no el de DESDE), y se valida que cuadre, que sus fechas caigan en el periodo, que el
mes no este cargado y que empalme con el anterior. Los extractos de prueba son sinteticos, con el diseno del
XLSX de Bancolombia.
"""

import io
from datetime import date
from decimal import Decimal

import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.bancos.models import CuentaBancaria, ExtractoBancario
from apps.bancos.services.analisis_extracto import analizar

URL = "/api/v1/bancos/extractos/"
CUENTA = "10800014844"
TITULAR = "SINTEL TECNOLOGY SAS"


def _fmt(valor: Decimal) -> str:
    return f"{valor:,.2f}"


def extracto_xlsx(
    desde=date(2026, 8, 31),
    hasta=date(2026, 9, 30),
    cuenta=CUENTA,
    inicial=Decimal("1000000.00"),
    movimientos=(
        ("15/09", "PAGO PROVEEDOR", Decimal("-250000.00")),
        ("20/09", "ABONO CLIENTE", Decimal("400000.00")),
    ),
    saldo_final_declarado=None,
    abonos_declarados=None,
    saldo_erroneo_en=None,
) -> bytes:
    filas, saldo = [], inicial
    abonos = sum((v for _, _, v in movimientos if v >= 0), Decimal("0"))
    cargos = -sum((v for _, _, v in movimientos if v < 0), Decimal("0"))
    for i, (dia, desc, valor) in enumerate(movimientos):
        saldo += valor
        mostrado = saldo + (Decimal("5.00") if saldo_erroneo_en == i else Decimal("0"))
        filas.append([dia, desc, None, None, _fmt(valor), _fmt(mostrado), None, None])
    final = saldo if saldo_final_declarado is None else saldo_final_declarado
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Extracto"
    ws.append([])
    ws.append(["Información Cliente:"])
    ws.append(["CLIENTE", "DIRECCIÓN", "CIUDAD"])
    ws.append([TITULAR, "CALLE 1", "BOGOTA"])
    ws.append([])
    ws.append(["Información General:"])
    ws.append(["DESDE", "HASTA", "TIPO CUENTA", "NRO CUENTA", "SUCURSAL"])
    ws.append(
        [
            desde.strftime("%Y/%m/%d"),
            hasta.strftime("%Y/%m/%d"),
            "CUENTA DE AHORROS",
            cuenta,
            "PLAZA",
        ]
    )
    ws.append([])
    ws.append(["Resumen:"])
    ws.append(["SALDO ANTERIOR", "TOTAL ABONOS", "TOTAL CARGOS", "SALDO ACTUAL"])
    ws.append(
        [
            _fmt(inicial),
            _fmt(abonos if abonos_declarados is None else abonos_declarados),
            _fmt(cargos),
            _fmt(final),
        ]
    )
    ws.append([])
    ws.append(["FECHA", "DESCRIPCIÓN", "SUCURSAL", "DCTO.", "VALOR", "SALDO"])
    for fila in filas:
        ws.append(fila)
    ws.append([None, "FIN ESTADO DE CUENTA"])
    destino = io.BytesIO()
    wb.save(destino)
    return destino.getvalue()


def archivo(contenido: bytes, nombre="extracto.xlsx"):
    return SimpleUploadedFile(nombre, contenido)


@pytest.fixture
def cuenta(db):
    return CuentaBancaria.objects.create(
        nombre="Bancolombia Ahorros", banco="BANCOLOMBIA", tipo="AHORROS", numero="108-000148-44"
    )


def _codigos(resultado, nivel):
    return {c["codigo"] for c in resultado["checks"] if c["nivel"] == nivel}


def test_el_periodo_es_el_mes_de_hasta_y_la_cuenta_sale_del_archivo(cuenta):
    r = analizar(archivo(extracto_xlsx()), "e.xlsx")
    assert r["periodo"]["mes"] == 9 and r["periodo"]["anio"] == 2026  # DESDE es el 31/08
    assert r["periodo"]["mes_nombre"] == "Septiembre"
    assert r["cuenta"]["uuid"] == str(cuenta.uuid)  # '108-000148-44' == '10800014844'
    assert r["movimientos"] == 2
    assert r["saldo_inicial"] == "1000000.00" and r["saldo_final"] == "1150000.00"
    assert r["puede_importar"] is True
    assert not _codigos(r, "error")


def test_cambio_de_año_el_31_de_diciembre_pertenece_a_enero(cuenta):
    contenido = extracto_xlsx(
        desde=date(2025, 12, 31),
        hasta=date(2026, 1, 31),
        movimientos=(("31/12", "ABONO", Decimal("100.00")), ("05/01", "PAGO", Decimal("-40.00"))),
    )
    r = analizar(archivo(contenido), "e.xlsx")
    assert (r["periodo"]["anio"], r["periodo"]["mes"]) == (2026, 1)
    assert r["muestra"][0]["fecha"] == "2025-12-31"
    assert r["puede_importar"] is True


def test_cuenta_no_registrada_es_un_error(db):
    r = analizar(archivo(extracto_xlsx()), "e.xlsx")
    assert r["cuenta"] is None
    assert "cuenta" in _codigos(r, "error") and r["puede_importar"] is False


def test_cuenta_distinta_a_la_elegida_es_un_error(cuenta):
    otra = CuentaBancaria.objects.create(nombre="Otra", banco="X", tipo="AHORROS", numero="999")
    r = analizar(archivo(extracto_xlsx()), "e.xlsx", cuenta=otra)
    assert "cuenta" in _codigos(r, "error")


def test_mes_ya_cargado_es_un_error(cuenta):
    ExtractoBancario.objects.create(cuenta=cuenta, mes=9, anio=2026)
    r = analizar(archivo(extracto_xlsx()), "e.xlsx")
    assert "duplicado" in _codigos(r, "error") and r["extracto_existente"] is not None


def test_el_saldo_final_que_no_cuadra_es_un_error(cuenta):
    r = analizar(archivo(extracto_xlsx(saldo_final_declarado=Decimal("1.00"))), "e.xlsx")
    assert "cuadre" in _codigos(r, "error")


def test_resumen_que_no_coincide_con_las_filas_es_un_error(cuenta):
    r = analizar(archivo(extracto_xlsx(abonos_declarados=Decimal("999.00"))), "e.xlsx")
    assert "total_abonos" in _codigos(r, "error")


def test_un_saldo_corrido_roto_senala_la_fila(cuenta):
    r = analizar(archivo(extracto_xlsx(saldo_erroneo_en=0)), "e.xlsx")
    error = next(c for c in r["checks"] if c["codigo"] == "saldo_corrido")
    assert error["nivel"] == "error" and "fila" in error["mensaje"]


def test_movimiento_fuera_del_periodo_es_un_error(cuenta):
    contenido = extracto_xlsx(movimientos=(("15/10", "PAGO", Decimal("-10.00")),))
    r = analizar(archivo(contenido), "e.xlsx")
    assert "fechas" in _codigos(r, "error")


def test_empalme_con_el_mes_anterior(cuenta):
    ExtractoBancario.objects.create(
        cuenta=cuenta, mes=8, anio=2026, procesado=True, saldo_final=Decimal("1000000.00")
    )
    ok = analizar(archivo(extracto_xlsx()), "e.xlsx")
    assert "continuidad" in {c["codigo"] for c in ok["checks"] if c["nivel"] == "ok"}
    roto = analizar(archivo(extracto_xlsx(inicial=Decimal("5.00"))), "e.xlsx")
    assert "continuidad" in _codigos(roto, "aviso") and roto["puede_importar"] is True


def test_titular_distinto_a_la_empresa_es_un_aviso(cuenta, empresa):
    r = analizar(archivo(extracto_xlsx()), "e.xlsx")
    assert "titular" in _codigos(r, "aviso")


def test_periodo_que_no_termina_a_fin_de_mes_es_un_aviso(cuenta):
    r = analizar(archivo(extracto_xlsx(hasta=date(2026, 9, 15))), "e.xlsx")
    assert "periodo_completo" in _codigos(r, "aviso")


# ------------------------------------------------------------------ API
def test_api_analizar_no_guarda_nada(api_operador, cuenta):
    r = api_operador.post(
        f"{URL}analizar/", {"archivo": archivo(extracto_xlsx())}, format="multipart"
    )
    assert r.status_code == 200 and r.json()["puede_importar"] is True
    assert ExtractoBancario.objects.count() == 0


def test_api_analizar_solo_operador_o_admin(api_visor, cuenta):
    r = api_visor.post(f"{URL}analizar/", {"archivo": archivo(extracto_xlsx())}, format="multipart")
    assert r.status_code == 403


def test_api_analizar_rechaza_zip_y_formatos_raros(api_operador):
    for nombre in ("movimientos.zip", "notas.txt"):
        r = api_operador.post(
            f"{URL}analizar/", {"archivo": archivo(b"PK\x03\x04", nombre)}, format="multipart"
        )
        assert r.status_code == 422, nombre
    assert api_operador.post(f"{URL}analizar/", {}, format="multipart").status_code == 422


def test_crear_con_mes_distinto_al_del_archivo_se_rechaza(api_operador, cuenta):
    r = api_operador.post(
        URL,
        {
            "cuenta": str(cuenta.uuid),
            "mes": 8,
            "anio": 2026,
            "archivo_s3": archivo(extracto_xlsx()),
        },
        format="multipart",
    )
    assert r.status_code == 422 and "Septiembre 2026" in str(r.json())
    assert ExtractoBancario.objects.count() == 0


def test_crear_con_cuenta_distinta_a_la_del_archivo_se_rechaza(api_operador, cuenta):
    otra = CuentaBancaria.objects.create(nombre="Otra", banco="X", tipo="AHORROS", numero="999")
    r = api_operador.post(
        URL,
        {"cuenta": str(otra.uuid), "mes": 9, "anio": 2026, "archivo_s3": archivo(extracto_xlsx())},
        format="multipart",
    )
    assert r.status_code == 422 and CUENTA in str(r.json())


def test_crear_y_procesar_con_lo_que_dice_el_archivo(api_operador, cuenta):
    a = api_operador.post(
        f"{URL}analizar/", {"archivo": archivo(extracto_xlsx())}, format="multipart"
    ).json()
    r = api_operador.post(
        URL,
        {
            "cuenta": a["cuenta"]["uuid"],
            "mes": a["periodo"]["mes"],
            "anio": a["periodo"]["anio"],
            "archivo_s3": archivo(extracto_xlsx()),
        },
        format="multipart",
    )
    assert r.status_code == 201
    p = api_operador.post(f"{URL}{r.json()['uuid']}/procesar/")
    assert p.status_code == 200 and p.json()["transacciones_importadas"] == 2
    # Y ahora el mes ya esta cargado.
    de_nuevo = api_operador.post(
        f"{URL}analizar/", {"archivo": archivo(extracto_xlsx())}, format="multipart"
    ).json()
    assert de_nuevo["puede_importar"] is False
