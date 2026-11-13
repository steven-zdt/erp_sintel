"""El corte de saldos iniciales rige para TODO extractor y para el Contabilizador (2026-11-13)."""

import datetime as dt

import pytest
from django.test import override_settings

from apps.contabilidad.integracion.contabilizador import Contabilizador
from apps.contabilidad.integracion.dtos import (
    DocumentoOrigen,
    TipoTransaccion,
    TransaccionEconomica,
)
from apps.contabilidad.integracion.excepciones import DocumentoAnteriorAlCorteError
from apps.contabilidad.integracion.extractores import _REGISTRO, _cargar
from apps.contabilidad.integracion.extractores.base import AbstractExtractor

CORTE = "2025-12-31"


def _dto(fecha, n=1):
    return TransaccionEconomica(
        tipo=TipoTransaccion.COMPRA_GASTO,
        fecha=fecha,
        descripcion="x",
        tercero=None,
        lineas=[],
        documento_origen=DocumentoOrigen("gastos", "DocumentoSoporte", n, f"D-{n}"),
    )


def test_todo_extractor_registrado_aplica_el_corte():
    for _app, modulo, clase in _REGISTRO.values():
        cls = _cargar(modulo, clase)
        assert getattr(cls.extraer_pendientes, "_con_corte", False), f"{clase} no aplica el corte"


@override_settings(CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES=CORTE)
def test_un_extractor_nuevo_hereda_el_corte_sin_hacer_nada():
    class Falso(AbstractExtractor):
        def extraer_pendientes(self):
            return [
                _dto(dt.date(2025, 12, 31), 1),  # el dia del corte: ya esta en la apertura
                _dto(dt.date(2024, 5, 1), 2),
                _dto(dt.date(2026, 1, 1), 3),
                _dto(None, 4),  # sin fecha: no se descarta en silencio
            ]

        def get_documentos_enriquecidos(self, fecha_inicio, fecha_fin):
            return []

    ids = [d.documento_origen.id for d in Falso().extraer_pendientes()]
    assert ids == [3, 4]


@override_settings(CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES=CORTE)
@pytest.mark.django_db
@pytest.mark.parametrize("fecha", [dt.date(2025, 12, 31), dt.date(2025, 6, 1), dt.date(2024, 1, 1)])
def test_contabilizador_rechaza_documento_anterior_o_igual_al_corte(fecha):
    with pytest.raises(DocumentoAnteriorAlCorteError):
        Contabilizador().contabilizar(_dto(fecha))


@override_settings(CONTABILIDAD_FECHA_CORTE_SALDOS_INICIALES=CORTE)
@pytest.mark.django_db
def test_contabilizador_no_bloquea_por_corte_un_documento_posterior():
    try:
        Contabilizador().contabilizar(_dto(dt.date(2026, 1, 2)))
    except DocumentoAnteriorAlCorteError:  # pragma: no cover
        pytest.fail("un documento posterior al corte no debe rechazarse por el corte")
    except Exception:
        pass  # puede fallar luego por otra razon (sin periodo/lineas): no es lo que se prueba
