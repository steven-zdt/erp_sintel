"""Formato "Pagos a Terceros" (portales empresariales): etiquetas y valores en columnas, una por linea."""

from datetime import date
from decimal import Decimal

from services.maildigester.soportes_pago import extraer_datos

TEXTO = """Fecha actual:  2026/01/14   |   Hora:  08:35   |    IP:  10.0.0.1

Archivos Cargados

Empresa:

PAGADORA EJEMPLO LTDA

Tipo Identificación:

Nit persona jurídica

No. Identificación:

860000001

Generado por:

USUARIO PORTAL

Tipo Archivo: Pagos a Terceros

Fecha Efectiva

Número Producto Origen

Valor Transacción

Código Transacción

Código Banco Destino

Código Plaza Destino

2026/01/13

059000001

$4,859,319.00

32

0007

0001

Número Identificación Destino

9011232991

Tipo Identificación Destino

03

Número Producto Destino

10800014844

Tipo Producto Destino

Nombre Beneficiario

Indicador Mas Adendas

Indicador Validación

Estado

1

SINTEL TECNOLOGY SAS

0

1

PEN

Página 1 de

1
"""


def test_pagos_a_terceros_lee_pagador_cuentas_monto_y_banco():
    datos = extraer_datos(TEXTO, "PAGO 13 ENERO 2026 SINTEL", "pagos@ejemplo.com")

    assert datos["pagador"] == "PAGADORA EJEMPLO LTDA"
    assert datos["documento_tercero"] == "860000001"
    assert datos["fecha_pago"] == date(2026, 1, 13)
    assert datos["monto"] == Decimal("4859319.00")
    assert datos["cuenta_origen"] == "059000001"
    assert datos["cuenta_destino"] == "10800014844"
    assert datos["banco"] == "BANCOLOMBIA"
    assert datos["beneficiario"] == "SINTEL TECNOLOGY SAS"
    assert datos["sentido"] == "ENTRADA"


def test_otro_formato_no_cambia():
    datos = extraer_datos("Comprobante de pago\nValor: $ 120.000\nReferencia: ABC12345", "", "")
    assert datos["monto"] == Decimal("120000")
    assert datos["referencia"] == "ABC12345"
    assert datos["pagador"] == ""


def test_variante_pago_a_proveedores_internos():
    texto = TEXTO.replace("Pagos a Terceros", "Pago a Proveedores Internos")
    datos = extraer_datos(texto, "PAGO 9 ABRIL SINTEL", "")
    assert datos["pagador"] == "PAGADORA EJEMPLO LTDA"
    assert datos["monto"] == Decimal("4859319.00")
    assert datos["beneficiario"] == "SINTEL TECNOLOGY SAS"
