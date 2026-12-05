"""
Municipios del sistema: FUENTE DE VERDAD UNICA = Empresa > Sedes (decision del usuario 2026-12-05).

Todo codigo de municipio que se guarde en otra app (p. ej. `Factura.municipio_prestacion`, que define a
que municipio va el ICA de la venta en el F-2593) se valida SIEMPRE aqui contra los municipios de las
sedes. El sistema no escribe un municipio por su cuenta: si no hay una sede en ese municipio, se pide
registrarla primero en Empresa > Sedes.
"""

from django.core.exceptions import ValidationError


def codigo_valido(valor: str) -> bool:
    valor = (valor or "").strip()
    return len(valor) == 5 and valor.isdigit()


def municipios_de_sedes() -> dict[str, str]:
    """{codigo DANE: nombre} de los municipios registrados en las sedes (los vacios no cuentan)."""
    from apps.empresa.models import Sede

    return {
        codigo: nombre
        for codigo, nombre in Sede.objects.exclude(codigo_municipio="")
        .order_by("codigo_municipio", "nombre")
        .values_list("codigo_municipio", "municipio")
    }


def validar_municipio_de_sedes(codigo: str) -> str:
    """Devuelve el codigo limpio si es DANE de 5 digitos Y existe en alguna sede; si no, ValidationError.
    Vacio es valido (= sin municipio dicho: el ERP no lo deduce)."""
    codigo = (codigo or "").strip()
    if not codigo:
        return ""
    if not codigo_valido(codigo):
        raise ValidationError("Codigo DANE del municipio: 5 digitos (p. ej. 25175 Chia).")
    if codigo not in municipios_de_sedes():
        raise ValidationError(
            f"El municipio {codigo} no esta registrado en ninguna sede. "
            "Registrelo primero en Empresa > Sedes (esa es la fuente unica de municipios)."
        )
    return codigo


def sugerir_municipio(sede) -> dict | None:
    """Municipio que SUGIERE una sede (p. ej. la del proyecto); None si la sede no lo tiene.
    Es solo una sugerencia: quien conoce donde se presto el servicio la confirma."""
    if sede is None or not getattr(sede, "codigo_municipio", ""):
        return None
    return {"codigo": sede.codigo_municipio, "nombre": sede.municipio, "sede": sede.nombre}
