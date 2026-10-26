"""Cotizacion emitida a un tercero que no esta registrado como Cliente."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services import CotizacionService

TERCERO = {
    "tercero_nombre": "Tienda La Esquina SAS",
    "tercero_documento": "900111222",
    "tercero_email": "compras@laesquina.test",
    "tercero_telefono": "3001112233",
}


@pytest.fixture
def api(factory_empresa):
    factory_empresa()
    cliente = APIClient()
    cliente.force_authenticate(user=get_user_model().objects.get(email="admin@test.local"))
    return cliente


@pytest.fixture
def config(db):
    return ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )[0]


def _payload(config, **extra):
    return {"configuracion": config.id, "tipo_cotizacion": "PRODUCTO", **extra}


@pytest.mark.django_db
def test_crear_para_tercero_sin_cliente(api, config):
    r = api.post(reverse("v1:cotizacion-list"), _payload(config, **TERCERO), format="json")
    assert r.status_code == 201, r.content
    cot = Cotizacion.objects.get()
    assert cot.cliente_id is None
    assert cot.tercero_nombre == TERCERO["tercero_nombre"]
    assert cot.destinatario_nombre == TERCERO["tercero_nombre"]


@pytest.mark.django_db
def test_sin_cliente_ni_tercero_es_rechazada(api, config):
    r = api.post(reverse("v1:cotizacion-list"), _payload(config), format="json")
    assert r.status_code in (400, 422), r.content
    assert Cotizacion.objects.count() == 0


@pytest.mark.django_db
def test_patch_parcial_conserva_el_tercero(api, config):
    r = api.post(reverse("v1:cotizacion-list"), _payload(config, **TERCERO), format="json")
    uuid = r.json()["uuid"]
    url = reverse("v1:cotizacion-detail", args=[uuid])
    r = api.patch(url, {"iva_porcentaje": "0"}, format="json")
    assert r.status_code == 200, r.content
    cot = Cotizacion.objects.get(uuid=uuid)
    assert cot.tercero_nombre == TERCERO["tercero_nombre"]
    assert cot.tercero_documento == TERCERO["tercero_documento"]


@pytest.mark.django_db
def test_lista_muestra_el_tercero(api, config):
    api.post(reverse("v1:cotizacion-list"), _payload(config, **TERCERO), format="json")
    r = api.get(reverse("v1:cotizacion-list"))
    assert r.status_code == 200
    filas = r.json().get("results", r.json())
    assert filas[0]["cliente_razon_social"] == TERCERO["tercero_nombre"]


@pytest.mark.django_db
def test_no_se_convierte_a_venta_sin_cliente_registrado(api, config):
    cot = Cotizacion.objects.create(
        configuracion=config,
        numero_cotizacion="1",
        fecha_vencimiento="2026-12-31",
        estado=Cotizacion.Estado.APROBADA,
        **TERCERO,
    )
    with pytest.raises(ValidationError) as exc:
        CotizacionService.convertir_a_venta(cot)
    assert "cliente" in str(exc.value.detail)
