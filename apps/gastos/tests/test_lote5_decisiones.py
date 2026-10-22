"""
Lote 5 (decisiones recomendadas) en Gastos:

- G-12: un gasto con `activo=False` no se contabiliza.
(G-10 y G-11 quedan cubiertos en test_reglas_documento_emitido.py y test_fase9_persistence.py.)
"""

import datetime as dt

import pytest

from apps.contabilidad.integracion.extractores import extractores_disponibles
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor


@pytest.mark.django_db
def test_gasto_inactivo_no_se_contabiliza():
    resolucion = ResolucionDIAN.objects.create(
        numero_resolucion="L5-G12",
        prefijo="L5",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion=dt.date(2026, 1, 1),
        fecha_inicio=dt.date(2026, 1, 1),
        fecha_fin=dt.date(2099, 12, 31),
        vigente=True,
    )
    proveedor = Proveedor.objects.create(
        razon_social="Prov L5", numero_documento="900123123", tipo_documento="NIT"
    )

    def _doc(consecutivo, activo):
        return DocumentoSoporte.objects.create(
            resolucion_dian=resolucion,
            proveedor=proveedor,
            fecha=dt.date(2026, 5, 5),
            subtotal=1000,
            total=1000,
            consecutivo=consecutivo,
            activo=activo,
        )

    vivo, inactivo = _doc(1, True), _doc(2, False)
    extractor = extractores_disponibles("gastos")["gastos"]()
    ids = {dto.documento_origen.id for dto in extractor.extraer_pendientes()}
    assert vivo.id in ids
    assert inactivo.id not in ids
