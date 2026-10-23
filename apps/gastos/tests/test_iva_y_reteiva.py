"""
Mejora posterior al Lote 5 en Gastos: el documento soporte captura el IVA del proveedor.

- La ReteIVA se calcula sobre el IVA (sin IVA no hay ReteIVA).
- total = subtotal + IVA - retenciones.
- El asiento lleva el IVA descontable y cuadra.
- El IVA no puede ser negativo y, emitido el documento, no se cambia.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.contabilidad.models import ConfiguracionRetenciones
from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor

GASTOS = "/api/v1/gastos/"
HOY = dt.date.today()


@pytest.fixture
def resolucion(db):
    return ResolucionDIAN.objects.create(
        numero_resolucion="IVA-1",
        prefijo="IV",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion=HOY - dt.timedelta(days=60),
        fecha_inicio=HOY - dt.timedelta(days=30),
        fecha_fin=HOY + dt.timedelta(days=300),
        vigente=True,
    )


@pytest.fixture
def proveedor(db):
    p = Proveedor.objects.create(
        razon_social="Prov IVA", numero_documento="900888111", tipo_documento="NIT"
    )
    for tipo, pct in (("RETEFUENTE", "4.00"), ("RETEIVA", "15.00")):
        ConfiguracionRetenciones.objects.create(
            tipo_tercero="PROVEEDOR",
            nit_tercero=p.numero_documento,
            naturaleza="COMPRA",
            tipo_retencion=tipo,
            porcentaje_por_defecto=Decimal(pct),
        )
    return p


def _crear(api, resolucion, proveedor, **extra):
    cuerpo = {
        "resolucion_dian": resolucion.id,
        "proveedor": proveedor.id,
        "fecha": str(HOY),
        "subtotal": "1000000",
        "descripcion": "Gasto IVA",
    }
    cuerpo.update(extra)
    return api.post(GASTOS, cuerpo, format="json")


@pytest.mark.django_db
class TestIvaYReteIva:
    def test_reteiva_sobre_el_iva_y_total(self, api_admin, resolucion, proveedor):
        resp = _crear(api_admin, resolucion, proveedor, iva="190000")
        assert resp.status_code == 201, resp.content
        gasto = DocumentoSoporte.objects.get(id=resp.json()["id"])
        assert gasto.iva == Decimal("190000.00")
        assert gasto.total_retefuente == Decimal("40000.00")  # 4 % del subtotal
        assert gasto.total_reteiva == Decimal("28500.00")  # 15 % del IVA
        # 1.000.000 + 190.000 - 40.000 - 28.500
        assert gasto.total == Decimal("1121500.00")

    def test_sin_iva_no_hay_reteiva(self, api_admin, resolucion, proveedor):
        resp = _crear(api_admin, resolucion, proveedor)
        assert resp.status_code == 201, resp.content
        gasto = DocumentoSoporte.objects.get(id=resp.json()["id"])
        assert gasto.iva == 0
        assert gasto.total_reteiva == 0
        assert gasto.total == Decimal("960000.00")

    def test_iva_negativo_se_rechaza(self, api_admin, resolucion, proveedor):
        resp = _crear(api_admin, resolucion, proveedor, iva="-5")
        assert resp.status_code in (400, 422), resp.content
        assert not DocumentoSoporte.objects.exists()

    def test_iva_emitido_no_se_cambia(self, api_admin, resolucion, proveedor):
        resp = _crear(api_admin, resolucion, proveedor, iva="190000")
        gasto = DocumentoSoporte.objects.get(id=resp.json()["id"])
        resp = api_admin.patch(f"{GASTOS}{gasto.uuid}/", {"iva": "1"}, format="json")
        assert resp.status_code in (400, 422), resp.content
        gasto.refresh_from_db()
        assert gasto.iva == Decimal("190000.00")

    def test_asiento_con_iva_descontable_cuadra(self, api_admin, resolucion, proveedor):
        from apps.contabilidad.integracion.extractores import extractores_disponibles

        resp = _crear(api_admin, resolucion, proveedor, iva="190000")
        gasto = DocumentoSoporte.objects.get(id=resp.json()["id"])
        extractor = extractores_disponibles("gastos")["gastos"]()
        dto = next(d for d in extractor.extraer_pendientes() if d.documento_origen.id == gasto.id)
        debe = sum((linea.monto for linea in dto.lineas if linea.lado == "DEBE"), Decimal("0"))
        haber = sum((linea.monto for linea in dto.lineas if linea.lado == "HABER"), Decimal("0"))
        assert debe == haber == Decimal("1190000.00")
        assert any(
            linea.concepto == "IVA_DESCONTABLE" and linea.monto == Decimal("190000.00")
            for linea in dto.lineas
        )
