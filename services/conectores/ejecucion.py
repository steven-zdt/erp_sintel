"""
Ejecucion de un conector: trae, quita repetidos del lote y entrega cada documento al despachador.

- `aplicar` es obligatorio: False = solo clasifica (que se traeria) sin tocar ningun dominio.
- Nunca lanza: todo problema queda en el resumen. Lo dudoso (sin tipo, invalido, a revisar) va a
  `revision`, no se procesa solo.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime

from services.conectores.contracts import Cobertura, ConectorFuente, Periodo
from services.document_intake.contracts import ProcessingStatus
from services.document_intake.dispatcher import DocumentDispatcher

logger = logging.getLogger("services.conectores")

MAX_DOCUMENTOS_POR_EJECUCION = 500


@dataclass
class LineaResumen:
    document_id: str
    filename: str | None
    sha256: str
    resultado: str  # PROCESADO | DUPLICADO | DUPLICADO_EN_LOTE | REVISION | FALLIDO | SIN_APLICAR
    detalle: list[str] = field(default_factory=list)


@dataclass
class ResumenEjecucion:
    conector: str
    periodo: Periodo
    aplicado: bool
    estado: str = "OK"  # OK | NO_DISPONIBLE | FALLIDA
    cobertura: Cobertura | None = None
    lineas: list[LineaResumen] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    iniciada_en: datetime = field(default_factory=datetime.now)
    terminada_en: datetime | None = None

    def conteo(self, resultado: str) -> int:
        return sum(1 for ln in self.lineas if ln.resultado == resultado)


def ejecutar_conector(
    conector: ConectorFuente,
    periodo: Periodo,
    *,
    aplicar: bool,
    dispatcher: DocumentDispatcher | None = None,
    max_documentos: int = MAX_DOCUMENTOS_POR_EJECUCION,
) -> ResumenEjecucion:
    resumen = ResumenEjecucion(conector=conector.codigo, periodo=periodo, aplicado=aplicar)
    try:
        listo, motivo = conector.disponible()
        if not listo:
            resumen.estado = "NO_DISPONIBLE"
            resumen.errores.append(motivo or "conector no disponible")
            return resumen

        traida = conector.traer(periodo)
        resumen.cobertura = traida.cobertura
        resumen.errores.extend(traida.errores)
        resumen.avisos.extend(traida.avisos)
        if traida.cobertura is None or traida.cobertura.parcial:
            resumen.avisos.append(
                "Cobertura parcial o desconocida: no demuestra que un documento 'no exista' en la fuente."
            )

        documentos = traida.documentos
        if len(documentos) > max_documentos:
            resumen.avisos.append(
                f"Se trajeron {len(documentos)} documentos; solo se procesan los primeros {max_documentos}. "
                "Vuelva a ejecutar por un periodo mas corto."
            )
            documentos = documentos[:max_documentos]

        if aplicar and dispatcher is None:
            from services.document_intake.dispatcher import dispatcher as dispatcher_global

            dispatcher = dispatcher_global

        vistos: set[str] = set()
        for doc in documentos:
            sha = hashlib.sha256(doc.content).hexdigest()
            linea = LineaResumen(doc.document_id, doc.filename, sha, "SIN_APLICAR")
            resumen.lineas.append(linea)
            if sha in vistos:
                linea.resultado = "DUPLICADO_EN_LOTE"
                continue
            vistos.add(sha)
            if not aplicar:
                continue
            try:
                res = dispatcher.dispatch(doc)  # type: ignore[union-attr]
            except Exception as exc:  # un documento malo no tumba el lote
                logger.exception("conectores.dispatch_fallo", extra={"conector": conector.codigo})
                linea.resultado = "FALLIDO"
                linea.detalle = [f"{type(exc).__name__}: {exc}"]
                continue
            linea.detalle = [*res.errors, *res.warnings]
            if res.status is ProcessingStatus.SUCCESS:
                linea.resultado = "PROCESADO"
            elif res.status is ProcessingStatus.DUPLICATE:
                linea.resultado = "DUPLICADO"
            elif res.status is ProcessingStatus.FAILED:
                linea.resultado = "FALLIDO"
            else:  # INVALID, REQUIRES_REVIEW, PARTIAL: nada se da por hecho
                linea.resultado = "REVISION"
    except Exception as exc:  # el conector fallo: se informa, no se propaga
        logger.exception("conectores.traer_fallo", extra={"conector": conector.codigo})
        resumen.estado = "FALLIDA"
        resumen.errores.append(f"{type(exc).__name__}: {exc}")
    finally:
        resumen.terminada_en = datetime.now()
    return resumen
