"""
Catalogos oficiales usados para normalizar el RUT.

IMPORTANTE: `RESPONSABILIDADES` solo trae los codigos vistos hasta ahora en RUT reales; el catalogo completo
de la DIAN debe cargarse desde la fuente oficial (ver PLAN_RUT_DIGEST.md, riesgos). Los codigos que no
esten aqui se devuelven con el texto leido por el OCR y se marcan para revision.
"""

RESPONSABILIDADES: dict[str, str] = {
    "07": "Retencion en la fuente a titulo de renta",
    "09": "Retencion en la fuente en el impuesto sobre las ventas",
    "14": "Informante de exogena",
    "42": "Obligado a llevar contabilidad",
    "47": "Regimen Simple de Tributacion - SIM",
    "48": "Impuesto sobre las ventas - IVA",
    "52": "Facturador electronico",
    "55": "Informante de Beneficiarios Finales",
}

# Tipos de documento de identificacion (codigos DIAN)
TIPOS_DOCUMENTO: dict[str, str] = {
    "11": "Registro civil",
    "12": "Tarjeta de identidad",
    "13": "Cedula de ciudadania",
    "21": "Tarjeta de extranjeria",
    "22": "Cedula de extranjeria",
    "31": "NIT",
    "41": "Pasaporte",
    "42": "Documento de identificacion extranjero",
    "43": "Sin identificacion del exterior o para uso de la DIAN",
    "44": "Documento de identificacion extranjero persona juridica",
}
