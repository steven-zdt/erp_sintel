"""
T-01 / P-01 / B-01 (plan_accion_logicanegocio.md): errores de datos y de integridad son 4xx, los
ValueError de los servicios son errores de entrada y un 500 no filtra el texto interno.
"""

from decimal import Decimal

import pytest
from django.db import DataError, IntegrityError
from rest_framework.test import APIRequestFactory

from apps.core.api.exceptions import exception_handler
from apps.core.api.mixins import ServiceErrorMixin


class _Vista(ServiceErrorMixin):
    pass


class TestServiceErrorMixin:
    def test_value_error_es_400_con_el_mensaje_del_servicio(self):
        resp = _Vista().handle_service_error(ValueError("El desprendible ya esta anulado."))

        assert resp.status_code == 400
        assert resp.data["message"] == "El desprendible ya esta anulado."

    def test_data_error_es_400_sin_el_texto_de_la_base(self):
        resp = _Vista().handle_service_error(DataError("desbordamiento de campo numeric"))

        assert resp.status_code == 400
        assert "desbordamiento" not in str(resp.data)

    def test_integrity_error_es_409(self):
        resp = _Vista().handle_service_error(IntegrityError("duplicate key value (secreto)"))

        assert resp.status_code == 409
        assert "secreto" not in str(resp.data)

    def test_error_inesperado_es_500_sin_detalle_interno(self):
        resp = _Vista().handle_service_error(RuntimeError("password=abc123 en la consulta"))

        assert resp.status_code == 500
        assert "abc123" not in str(resp.data)
        assert "RuntimeError" not in str(resp.data)


class TestExceptionHandlerGlobal:
    @pytest.mark.parametrize(
        ("exc", "codigo"),
        [(DataError("overflow"), 400), (IntegrityError("dup"), 409)],
    )
    def test_data_e_integrity_error_no_llegan_como_500(self, exc, codigo):
        request = APIRequestFactory().get("/")
        resp = exception_handler(exc, {"view": None, "request": request})

        assert resp is not None
        assert resp.status_code == codigo
        assert resp.data["detail_code"] in {"dato_invalido", "conflicto_integridad"}


@pytest.mark.django_db
class TestItemPresupuestoDesborda:
    def test_subtotal_que_excede_el_campo_es_400(self, api_admin):
        from apps.proyectos.models import Proyecto

        proyecto = Proyecto.objects.create(
            nombre="Proyecto desborde", codigo="PRJ-T-1", tipo_servicio="PROYECTO_INTEGRAL"
        )

        resp = api_admin.post(
            "/api/v1/proyectos/items-presupuesto/",
            {
                "proyecto_uuid": str(proyecto.uuid),
                "categoria": "MATERIALES",
                "descripcion": "desborde",
                "cantidad": "99999999.99",
                "valor_unitario": "999999999999.99",
            },
            format="json",
        )

        assert resp.status_code == 400, resp.content
        assert "valor_unitario" in resp.text

    def test_un_monto_normal_se_crea(self, api_admin):
        from apps.proyectos.models import Proyecto

        proyecto = Proyecto.objects.create(
            nombre="Proyecto ok", codigo="PRJ-T-2", tipo_servicio="PROYECTO_INTEGRAL"
        )

        resp = api_admin.post(
            "/api/v1/proyectos/items-presupuesto/",
            {
                "proyecto_uuid": str(proyecto.uuid),
                "categoria": "MATERIALES",
                "descripcion": "normal",
                "cantidad": "10",
                "valor_unitario": "2500.50",
            },
            format="json",
        )

        assert resp.status_code == 201, resp.content
        assert Decimal(resp.json()["subtotal"]) == Decimal("25005.00")


@pytest.mark.django_db
class TestExtractoSinPatch:
    def test_put_y_patch_ya_no_existen(self, api_admin):
        uuid_inexistente = "00000000-0000-0000-0000-000000000000"
        url = f"/api/v1/bancos/extractos/{uuid_inexistente}/"

        assert api_admin.patch(url, {"mes": 1}, format="json").status_code == 405
        assert api_admin.put(url, {"mes": 1}, format="json").status_code == 405

