"""
El margen de rentabilidad se guarda en un campo de 5 digitos (+-999,99). Con costos muy superiores al
valor del contrato el calculo se salia de rango y agregar un item de presupuesto daba 500.
"""

from decimal import Decimal

import pytest

from apps.proyectos.models import Proyecto
from apps.proyectos.services.business_service import calcular_indicadores_financieros


@pytest.mark.django_db
class TestMargenAcotado:
    def _proyecto(self, contrato):
        return Proyecto.objects.create(
            nombre="Proyecto margen",
            codigo=f"PRJ-M-{contrato}",
            tipo_servicio="PROYECTO_INTEGRAL",
            valor_contrato_proyectado=Decimal(contrato),
        )

    def test_margen_normal_no_cambia(self, db):
        proyecto = self._proyecto("1000")

        resultado = calcular_indicadores_financieros(proyecto)

        assert resultado["margen_rentabilidad"] == Decimal("100.00")

    def test_margen_muy_negativo_se_acota_y_no_revienta(self, db, monkeypatch):
        from apps.proyectos.services import business_service

        proyecto = self._proyecto("1000")
        monkeypatch.setattr(business_service, "calcular_costo_gastos", lambda p: Decimal("5000000"))

        resultado = calcular_indicadores_financieros(proyecto)

        assert resultado["margen_rentabilidad"] == Decimal("-999.99")
        proyecto.refresh_from_db()
        assert proyecto.margen_rentabilidad == Decimal("-999.99")
        assert proyecto.utilidad_estimada == Decimal("-4999000.00")

    def test_item_presupuesto_enorme_ya_no_da_500(self, api_admin):
        proyecto = self._proyecto("1000")

        resp = api_admin.post(
            "/api/v1/proyectos/items-presupuesto/",
            {
                "proyecto_uuid": str(proyecto.uuid),
                "categoria": "MATERIALES",
                "descripcion": "caro",
                "cantidad": "1000",
                "valor_unitario": "5000000",
            },
            format="json",
        )

        assert resp.status_code == 201, resp.content
