"""
Conectores a fuentes externas (DIAN, proveedores, Siigo...) - contrato comun, SOLO LECTURA.

Un conector trae documentos de una fuente y los entrega como `ReceivedDocument` al despachador de
`services/document_intake`; el dominio decide que hacer con ellos. No hay modelos ni migraciones aqui.
"""

from services.conectores.contracts import (
    Cobertura,
    ConectorFuente,
    EstadoVerificacion,
    Mecanismo,
    Periodo,
    ResultadoTraida,
)
from services.conectores.ejecucion import ResumenEjecucion, ejecutar_conector
from services.conectores.registro import RegistroConectores, registro

__all__ = [
    "Cobertura",
    "ConectorFuente",
    "EstadoVerificacion",
    "Mecanismo",
    "Periodo",
    "RegistroConectores",
    "ResultadoTraida",
    "ResumenEjecucion",
    "ejecutar_conector",
    "registro",
]
