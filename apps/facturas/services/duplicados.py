"""
Deteccion de documentos repetidos por su numero.

`Factura.numero` es unique, pero solo en su forma exacta: `FE 123`, `fe-123` y `FE123` son el mismo
documento escrito distinto. La clave normalizada (mayusculas, solo letras y digitos) los iguala.
"""

import re

from django.db.models import CharField, Func, Value
from django.db.models.functions import Upper


def clave_numero(numero) -> str:
    """Forma comparable de un numero de documento: `fe-123` -> `FE123`."""
    return re.sub(r"[^A-Z0-9]", "", str(numero or "").upper())


def anotar_clave_numero(qs):
    """Agrega `clave_numero` (la misma normalizacion, calculada en la base) a un queryset de Factura."""
    return qs.annotate(
        clave_numero=Func(
            Upper("numero"),
            Value(r"[^A-Z0-9]"),
            Value(""),
            Value("g"),
            function="REGEXP_REPLACE",
            output_field=CharField(),
        )
    )


def documento_con_numero_equivalente(numero, emisor_nit):
    """
    Factura del mismo emisor cuyo numero, normalizado, coincide con `numero` (None si no hay).
    El numero es unico por emisor, asi que dos emisores distintos no cuentan como repetidos.
    """
    from apps.facturas.models import Factura

    clave = clave_numero(numero)
    if not clave:
        return None
    return (
        anotar_clave_numero(Factura.objects.filter(emisor_nit=emisor_nit))
        .filter(clave_numero=clave)
        .only("id", "uuid", "numero", "cufe")
        .first()
    )
