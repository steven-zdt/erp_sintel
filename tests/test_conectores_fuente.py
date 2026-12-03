"""Contrato de conectores (services/conectores): solo lectura, sin asumir, nunca lanza."""

from __future__ import annotations

from datetime import date

import pytest

from services.conectores import (
    Cobertura,
    EstadoVerificacion,
    Mecanismo,
    Periodo,
    RegistroConectores,
    ResultadoTraida,
    ejecutar_conector,
)
from services.conectores.archivo_descargado import ConectorArchivoDescargado
from services.document_intake.contracts import (
    DocumentSource,
    ProcessingResult,
    ProcessingStatus,
    ReceivedDocument,
)
from services.document_intake.dispatcher import DocumentDispatcher

PERIODO = Periodo(date(2026, 1, 1), date(2026, 1, 31))


class _Manejador:
    def __init__(self, estado=ProcessingStatus.SUCCESS):
        self.estado = estado
        self.recibidos = []

    def can_handle(self, document):
        return True

    def handle(self, document):
        self.recibidos.append(document)
        return ProcessingResult(self.estado, document.document_id, document.source, handler="fake")


def _despachador(estado=ProcessingStatus.SUCCESS):
    d = DocumentDispatcher()
    m = _Manejador(estado)
    d.register("invoice", m)
    return d, m


class _Falso:
    codigo = "falso"
    nombre = "Falso"
    mecanismo = Mecanismo.API_PROVEEDOR
    estado_verificacion = EstadoVerificacion.NO_VERIFICADO
    requiere_accion_humana = False
    solo_lectura = True

    def __init__(self, documentos=(), listo=True, falla=False):
        self._docs, self._listo, self._falla = list(documentos), listo, falla

    def disponible(self):
        return self._listo, "" if self._listo else "faltan credenciales"

    def traer(self, periodo):
        if self._falla:
            raise RuntimeError("fuente caida")
        return ResultadoTraida(self._docs, Cobertura(periodo=periodo, parcial=False))


def _doc(contenido=b"<x/>", tipo="invoice"):
    return ReceivedDocument(DocumentSource.API, contenido, filename="a.xml", document_type=tipo)


def test_periodo_invalido():
    with pytest.raises(ValueError):
        Periodo(date(2026, 2, 1), date(2026, 1, 1))


def test_registro_rechaza_escritura_y_duplicados():
    r = RegistroConectores()
    r.registrar(_Falso())
    with pytest.raises(ValueError):
        r.registrar(_Falso())
    escribe = _Falso()
    escribe.codigo, escribe.solo_lectura = "otro", False
    with pytest.raises(ValueError):
        r.registrar(escribe)
    with pytest.raises(TypeError):
        r.registrar(object())  # type: ignore[arg-type]
    fila = r.listar()[0]
    assert fila["codigo"] == "falso" and fila["disponible"] is True


def test_no_disponible_no_procesa():
    d, m = _despachador()
    res = ejecutar_conector(_Falso(listo=False), PERIODO, aplicar=True, dispatcher=d)
    assert res.estado == "NO_DISPONIBLE" and not res.lineas and not m.recibidos


def test_fallo_del_conector_no_se_propaga():
    res = ejecutar_conector(_Falso(falla=True), PERIODO, aplicar=True, dispatcher=_despachador()[0])
    assert res.estado == "FALLIDA" and "fuente caida" in res.errores[0]


def test_sin_aplicar_no_toca_el_dominio():
    d, m = _despachador()
    res = ejecutar_conector(_Falso([_doc(b"a"), _doc(b"b")]), PERIODO, aplicar=False, dispatcher=d)
    assert res.conteo("SIN_APLICAR") == 2 and not m.recibidos


def test_aplicar_procesa_y_quita_repetidos_del_lote():
    d, m = _despachador()
    res = ejecutar_conector(
        _Falso([_doc(b"a"), _doc(b"a"), _doc(b"b")]), PERIODO, aplicar=True, dispatcher=d
    )
    assert (
        res.conteo("PROCESADO") == 2
        and res.conteo("DUPLICADO_EN_LOTE") == 1
        and len(m.recibidos) == 2
    )


def test_lo_dudoso_va_a_revision_no_se_procesa_solo():
    d, _ = _despachador(ProcessingStatus.REQUIRES_REVIEW)
    res = ejecutar_conector(_Falso([_doc()]), PERIODO, aplicar=True, dispatcher=d)
    assert res.conteo("REVISION") == 1
    sin_tipo, _ = _despachador()
    res2 = ejecutar_conector(_Falso([_doc(tipo=None)]), PERIODO, aplicar=True, dispatcher=sin_tipo)
    assert res2.conteo("REVISION") == 1  # el despachador responde INVALID: no se infiere el tipo


def test_excepcion_de_un_documento_no_tumba_el_lote():
    class _Malo(_Manejador):
        def handle(self, document):
            if document.content == b"malo":
                raise ValueError("boom")
            return super().handle(document)

    d = DocumentDispatcher()
    d.register("invoice", _Malo())
    res = ejecutar_conector(
        _Falso([_doc(b"malo"), _doc(b"bueno")]), PERIODO, aplicar=True, dispatcher=d
    )
    assert res.conteo("FALLIDO") == 1 and res.conteo("PROCESADO") == 1


def test_tope_de_documentos_avisa():
    d, m = _despachador()
    res = ejecutar_conector(
        _Falso([_doc(bytes([i])) for i in range(5)]),
        PERIODO,
        aplicar=True,
        dispatcher=d,
        max_documentos=3,
    )
    assert len(m.recibidos) == 3 and any("primeros 3" in a for a in res.avisos)


def test_cobertura_parcial_siempre_se_advierte():
    sin_cobertura = _Falso()
    sin_cobertura.traer = lambda p: ResultadoTraida()  # type: ignore[method-assign]
    res = ejecutar_conector(sin_cobertura, PERIODO, aplicar=False)
    assert any("no demuestra" in a for a in res.avisos)


def test_archivo_descargado(tmp_path):
    (tmp_path / "f1.xml").write_bytes(b"<Invoice/>")
    (tmp_path / "nota.docx").write_bytes(b"x")
    c = ConectorArchivoDescargado(
        "dian.archivo",
        "DIAN archivos",
        [tmp_path / "f1.xml", tmp_path / "nota.docx", tmp_path / "no_existe.xml"],
        document_type="invoice",
        fecha_corte=date(2026, 1, 31),
    )
    assert c.disponible() == (True, "")
    t = c.traer(PERIODO)
    assert [d.filename for d in t.documentos] == ["f1.xml"]
    assert (
        t.documentos[0].source is DocumentSource.IMPORT
        and t.documentos[0].document_type == "invoice"
    )
    assert len(t.errores) == 2 and t.cobertura.parcial is True
    sin_tipo = ConectorArchivoDescargado("x", "x", [tmp_path / "f1.xml"])
    assert any("revision manual" in a for a in sin_tipo.traer(PERIODO).avisos)
    assert ConectorArchivoDescargado("y", "y", [tmp_path / "nada.xml"]).disponible()[0] is False
