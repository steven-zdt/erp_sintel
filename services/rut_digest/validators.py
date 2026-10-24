"""Validadores del RUT (sin dependencias de Django)."""

from __future__ import annotations

import re
from datetime import date

# Pesos oficiales de la DIAN para el digito de verificacion (se aplican de derecha a izquierda).
PESOS_DV = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def calcular_dv(nit: str) -> int:
    """Digito de verificacion de un NIT (solo digitos, hasta 15)."""
    if not nit.isdigit() or not 1 <= len(nit) <= len(PESOS_DV):
        raise ValueError(f"NIT invalido: {nit!r}")
    resto = sum(int(d) * p for d, p in zip(reversed(nit), PESOS_DV, strict=False)) % 11
    return resto if resto in (0, 1) else 11 - resto


def dv_coincide(nit: str, dv: int | str | None) -> bool:
    try:
        return dv is not None and calcular_dv(nit) == int(dv)
    except ValueError, TypeError:
        return False


def ciiu_valido(codigo: str | None) -> bool:
    """CIIU Rev. 4 A.C.: cuatro digitos, division 01-99. (El catalogo completo se carga aparte.)"""
    return bool(codigo) and bool(re.fullmatch(r"\d{4}", codigo)) and "01" <= codigo[:2] <= "99"


def correo_valido(correo: str | None) -> bool:
    return bool(correo) and bool(_EMAIL.match(correo))


def fecha_iso_valida(texto: str | None) -> bool:
    try:
        date.fromisoformat(texto or "")
        return True
    except ValueError:
        return False


def solo_digitos(texto: str | None) -> str:
    return re.sub(r"\D", "", texto or "")
