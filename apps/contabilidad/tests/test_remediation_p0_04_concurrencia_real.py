"""
REM P0-04 (docs/remediation/REM-P0-04.md, docs/remediation/P0_04_NUMBERING.md):
prueba de concurrencia REAL con conexiones/threads distintos -- cierra el gap
admitido explicitamente en la pasada anterior (test_remediation_p0_04_
numeracion_comprobante.py solo probaba llamadas secuenciales en el mismo
proceso/conexion, sin harness de concurrencia real).

Usa pytest.mark.django_db(transaction=True) (no TestCase con rollback
implicito) para que los datos de setup esten realmente COMMITEADOS y
visibles desde otras conexiones -- requisito para que select_for_update()
bloquee de verdad entre threads. Cada thread de Python obtiene su propia
conexion de BD (django.db.connection es thread-local) y la cierra al final.
"""

import threading

import pytest
from django.db import connection

from apps.contabilidad.models import TipoComprobante


def _crear_tipo_comprobante(codigo):
    tc = TipoComprobante.objects.create(
        codigo=codigo,
        nombre=f"Comprobante {codigo}",
        prefijo=f"{codigo[:4]}-",
        consecutivo_actual=1,
    )
    return tc.pk


def _generar_numero_en_thread(tc_pk, resultados, errores, lock):
    """Ejecuta obtener_siguiente_numero() en la conexion propia de este thread."""

    try:
        obj = TipoComprobante.objects.get(pk=tc_pk)
        numero = obj.obtener_siguiente_numero()
        with lock:
            resultados.append(numero)
    except Exception as exc:  # noqa: BLE001 -- se reporta, no se silencia
        with lock:
            errores.append(exc)
    finally:
        connection.close()


def _correr_concurrencia(codigo, n_threads):
    tc_pk = _crear_tipo_comprobante(codigo)

    resultados = []
    errores = []
    lock = threading.Lock()
    threads = [
        threading.Thread(
            target=_generar_numero_en_thread,
            args=(tc_pk, resultados, errores, lock),
        )
        for _ in range(n_threads)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    return tc_pk, resultados, errores


@pytest.mark.django_db(transaction=True)
class TestConcurrenciaRealNumeracionP0_04:
    """
    P0-04-D: simula 2 y 10 usuarios generando comprobantes simultaneos con
    conexiones/threads REALES (no llamadas secuenciales en el mismo
    proceso). Valida: numeros unicos, secuencia sin huecos, ausencia de
    deadlock, ausencia de duplicados -- exactamente lo que pide la mision.
    """

    def test_dos_usuarios_concurrentes_numeros_unicos_sin_deadlock(self, empresa):
        tc_pk, resultados, errores = _correr_concurrencia("DOS01", n_threads=2)

        assert errores == [], f"No debe haber excepciones/deadlocks: {errores}"
        assert len(resultados) == 2, "Los 2 threads deben completar"
        assert len(set(resultados)) == 2, f"Los 2 numeros deben ser unicos: {resultados}"
        assert set(resultados) == {"DOS0-00001", "DOS0-00002"}, resultados

        tc = TipoComprobante.objects.get(pk=tc_pk)
        assert tc.consecutivo_actual == 3, (
            "Consecutivo final debe ser inicial(1) + n_threads(2), sin huecos ni duplicados"
        )

    def test_diez_usuarios_concurrentes_numeros_unicos_sin_deadlock(self, empresa):
        tc_pk, resultados, errores = _correr_concurrencia("DIEZ1", n_threads=10)

        assert errores == [], f"No debe haber excepciones/deadlocks: {errores}"
        assert len(resultados) == 10, "Los 10 threads deben completar"
        assert len(set(resultados)) == 10, f"Los 10 numeros deben ser unicos: {resultados}"
        assert set(resultados) == {f"DIEZ-{i:05d}" for i in range(1, 11)}, resultados

        tc = TipoComprobante.objects.get(pk=tc_pk)
        assert tc.consecutivo_actual == 11, (
            "Consecutivo final debe ser inicial(1) + n_threads(10), sin huecos ni duplicados"
        )
