"""
Conector de ARCHIVOS DESCARGADOS por una persona (reportes y XML de la DIAN, de proveedores...).

Es el mecanismo real hoy para MUISCA y la solucion gratuita de la DIAN (matriz F3, F6, F9): una persona
inicia sesion y descarga; este conector solo lee lo que quedo en la lista de rutas. No toca la red.
El tipo documental lo declara quien configura el conector; si no se declara, el despachador lo manda a
revision (no se infiere).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path

from services.conectores.contracts import (
    Cobertura,
    EstadoVerificacion,
    Mecanismo,
    Periodo,
    ResultadoTraida,
)
from services.document_intake.contracts import DocumentSource, ReceivedDocument

EXTENSIONES = {
    ".xml": "application/xml",
    ".zip": "application/zip",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".csv": "text/csv",
    ".pdf": "application/pdf",
}
MAX_BYTES = 50 * 1024 * 1024


class ConectorArchivoDescargado:
    mecanismo = Mecanismo.ARCHIVO_DESCARGADO
    estado_verificacion = EstadoVerificacion.PROBADO
    requiere_accion_humana = True
    solo_lectura = True

    def __init__(
        self,
        codigo: str,
        nombre: str,
        rutas: Sequence[Path | str],
        *,
        document_type: str | None = None,
        fecha_corte: date | None = None,
    ) -> None:
        self.codigo = codigo
        self.nombre = nombre
        self._rutas = [Path(r) for r in rutas]
        self._document_type = document_type
        self._fecha_corte = fecha_corte

    def disponible(self) -> tuple[bool, str]:
        existentes = [r for r in self._rutas if r.is_file()]
        if not existentes:
            return False, "No hay archivos descargados en las rutas indicadas."
        return True, ""

    def traer(self, periodo: Periodo) -> ResultadoTraida:
        res = ResultadoTraida(
            cobertura=Cobertura(
                periodo=periodo,
                fecha_corte=self._fecha_corte,
                parcial=True,
                descripcion="Cobertura = lo que contiene cada archivo descargado.",
            )
        )
        for ruta in self._rutas:
            if not ruta.is_file():
                res.errores.append(f"{ruta.name}: no existe o no es un archivo.")
                continue
            if ruta.is_symlink():
                res.errores.append(f"{ruta.name}: se ignora un enlace simbolico.")
                continue
            mime = EXTENSIONES.get(ruta.suffix.lower())
            if mime is None:
                res.errores.append(
                    f"{ruta.name}: extension no admitida ({ruta.suffix or 'sin extension'})."
                )
                continue
            if ruta.stat().st_size > MAX_BYTES:
                res.errores.append(
                    f"{ruta.name}: supera el limite de {MAX_BYTES // (1024 * 1024)} MB."
                )
                continue
            res.documentos.append(
                ReceivedDocument(
                    source=DocumentSource.IMPORT,
                    content=ruta.read_bytes(),
                    filename=ruta.name,
                    mime_type=mime,
                    document_type=self._document_type,
                    received_at=datetime.fromtimestamp(ruta.stat().st_mtime),
                    metadata={"conector": self.codigo},
                )
            )
        if self._document_type is None:
            res.avisos.append("No se declaro el tipo documental: todo ira a revision manual.")
        return res
