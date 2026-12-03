"""
Contrato de un conector a una fuente externa.

Reglas (PLAN_CONECTOR_DIAN_ERP_SINTEL.md y CLAUDE.md):
- SOLO LECTURA: un conector trae y normaliza; nunca escribe en la fuente ni en el ERP. Quien aplica
  algo es el servicio del dominio, despues de que el contador apruebe la propuesta.
- Sin certeza del 100 % no se asume: el conector no decide el tipo documental ni rellena datos.
- Credenciales: nunca en el conector ni en sus logs; las toma del mecanismo de `services/security`.
- Ningun login automatizado de portales con CAPTCHA/MFA: si la fuente exige una persona,
  `requiere_accion_humana` es True y el conector solo lee lo que esa persona descargo.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol, runtime_checkable

from services.document_intake.contracts import ReceivedDocument


class Mecanismo(enum.StrEnum):
    SERVICIO_WEB = "SERVICIO_WEB"  # servicio web oficial documentado (p. ej. SOAP de la DIAN)
    ARCHIVO_DESCARGADO = (
        "ARCHIVO_DESCARGADO"  # una persona descargo el reporte/XML y lo deja en una carpeta
    )
    CORREO = "CORREO"  # buzon IMAP (Mail Digester)
    API_PROVEEDOR = "API_PROVEEDOR"  # API de un proveedor (tecnologico, Siigo, etc.), con contrato


class EstadoVerificacion(enum.StrEnum):
    """Mismos estados de DIAN_SOURCE_CAPABILITY_MATRIX.md."""

    CONFIRMADO_POR_DOCUMENTACION = "CONFIRMADO_POR_DOCUMENTACION"
    PROBADO = "PROBADO"
    NO_VERIFICADO = "NO_VERIFICADO"


@dataclass(frozen=True)
class Periodo:
    desde: date
    hasta: date

    def __post_init__(self) -> None:
        if self.desde > self.hasta:
            raise ValueError("Periodo invalido: 'desde' es posterior a 'hasta'.")


@dataclass(frozen=True)
class Cobertura:
    """Alcance real de lo traido. Un reporte parcial NO demuestra que algo 'no exista' en la fuente."""

    periodo: Periodo | None = None
    fecha_corte: date | None = None  # fecha de corte de la fuente (toda importacion la guarda)
    parcial: bool = True
    descripcion: str = ""


@dataclass
class ResultadoTraida:
    documentos: list[ReceivedDocument] = field(default_factory=list)
    cobertura: Cobertura | None = None
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)


@runtime_checkable
class ConectorFuente(Protocol):
    codigo: str  # identificador estable, p. ej. "dian.archivo_descargado"
    nombre: str
    mecanismo: Mecanismo
    estado_verificacion: EstadoVerificacion
    requiere_accion_humana: bool
    solo_lectura: bool  # debe ser True; el registro rechaza lo contrario

    def disponible(self) -> tuple[bool, str]:
        """(listo, motivo): False si faltan credenciales, certificado, habilitacion o archivos."""
        ...

    def traer(self, periodo: Periodo) -> ResultadoTraida:
        """Lee de la fuente. No lanza por problemas de datos: los informa en `errores`/`avisos`."""
        ...
