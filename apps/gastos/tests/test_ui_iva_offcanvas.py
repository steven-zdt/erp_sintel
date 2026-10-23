"""UI de gastos: el IVA se captura/muestra y los montos del formulario de edicion no se pierden."""

import datetime as dt
import re
from decimal import Decimal

import pytest

from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.proveedores.models import Proveedor

OFF = "/api/v1/gastos/render-offcanvas/"
HOY = dt.date.today()


@pytest.fixture
def gasto(db):
    resolucion = ResolucionDIAN.objects.create(
        numero_resolucion="UI-1",
        prefijo="UI",
        rango_desde=1,
        rango_hasta=10,
        fecha_resolucion=HOY,
        fecha_inicio=HOY,
        fecha_fin=HOY + dt.timedelta(days=300),
        vigente=True,
    )
    proveedor = Proveedor.objects.create(
        razon_social="P", numero_documento="900555000", tipo_documento="NIT"
    )
    return DocumentoSoporte.objects.create(
        resolucion_dian=resolucion,
        proveedor=proveedor,
        fecha=HOY,
        subtotal=Decimal("1000000.00"),
        iva=Decimal("190000.00"),
        total=Decimal("1190000.00"),
        consecutivo=1,
    )


def _valor(html, campo):
    return re.search(rf'id="{campo}"[^>]*?value="([^"]*)"', html, re.S).group(1)


@pytest.mark.django_db
class TestOffcanvasIva:
    def test_crear_tiene_el_campo_iva(self, api_admin):
        html = api_admin.get(OFF + "crear/").content.decode()
        assert 'id="iva"' in html
        assert 'id="reteiva_porcentaje"' in html

    def test_editar_muestra_subtotal_e_iva_con_punto_decimal(self, api_admin, gasto):
        html = api_admin.get(f"{OFF}editar/?uuid={gasto.uuid}").content.decode()
        # un <input type=number> descarta "1000000,00": la coma decimal dejaba el campo vacio
        assert _valor(html, "subtotal") == "1000000.00"
        assert _valor(html, "iva") == "190000.00"

    def test_detalle_muestra_iva_y_montos_con_miles(self, api_admin, gasto):
        html = api_admin.get(f"{OFF}detalle/?uuid={gasto.uuid}").content.decode()
        assert "<dt>IVA</dt>" in html
        assert "1.000.000" in html
        assert "190.000" in html
