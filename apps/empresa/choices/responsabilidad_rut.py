"""
Choices locales para responsabilidades RUT.
"""


def get_responsabilidad_rut_choices():
    """
    Retorna lista de tuplas (value, label) para responsabilidades RUT.

    Una sola fuente: el catalogo de `services.rut_digest.catalogos` (codigos tal como los imprime la DIAN en el RUT:
    47 = Regimen Simple, 48 = IVA, 52 = Facturador electronico...). El catalogo heredado del CRM los tenia cruzados.
    """
    from services.rut_digest.catalogos import RESPONSABILIDADES

    return list(RESPONSABILIDADES.items())


def get_responsabilidad_rut_by_codigo(codigo: str):
    """
    Retorna el nombre de la responsabilidad RUT dado su código.

    Args:
        codigo: Código de la responsabilidad (ej: '48')

    Returns:
        str: Nombre de la responsabilidad o None si no existe
    """
    choices = dict(get_responsabilidad_rut_choices())
    return choices.get(codigo)


def get_responsabilidades_rut_codigos_validos():
    """
    Retorna lista de códigos válidos de responsabilidades RUT.

    Returns:
        List[str]: Lista de códigos válidos
    """
    return [codigo for codigo, _ in get_responsabilidad_rut_choices()]


def validate_responsabilidades_rut(codigos: list):
    """
    Valida que los códigos de responsabilidades RUT sean válidos.

    Args:
        codigos: Lista de códigos a validar

    Returns:
        bool: True si todos los códigos son válidos

    Raises:
        ValueError: Si algún código no es válido
    """
    validos = get_responsabilidades_rut_codigos_validos()
    invalidos = [c for c in codigos if c not in validos]
    if invalidos:
        raise ValueError(f"Códigos de responsabilidades RUT no válidos: {invalidos}")
    return True
