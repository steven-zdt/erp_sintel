import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion


@pytest.mark.django_db
def test_api_crear_cotizacion(empresa, factory_empresa, factory_cliente):
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    client = APIClient()

    cliente.activo = True
    cliente.save()

    # Create active config
    config, _ = ConfiguracionCotizacion.objects.get_or_create(
        defaults={
            "dias_validez": 15,
            "nombre_configuracion": "Perfil General",
            "es_activo": True,
        },
    )

    User = get_user_model()
    user = User.objects.filter(email="admin@test.local").first()
    client.force_authenticate(user=user)

    payload = {
        "cliente": cliente.id,
        "configuracion": config.id,
        "tipo_cotizacion": "PRODUCTO",
        "items": [
            {
                "tipo_item": "PRODUCTO",
                "descripcion": "Equipo de prueba",
                "cantidad": "2.00",
                "costo_unitario": "500.00",
                "porcentaje_utilidad": "10.00",
                "unidad": "UND",
                "orden": 1,
            }
        ],
    }
    url = reverse("v1:cotizacion-list")
    response = client.post(url, payload, format="json")
    assert response.status_code in (200, 201), response.content
    assert Cotizacion.objects.all().count() == 1


@pytest.mark.django_db
def test_api_listar_configuracion_cotizacion(empresa, factory_empresa):
    """Regression: ConfiguracionCotizacionViewSet no debe responder 500 al listar."""
    factory_empresa()
    client = APIClient()

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={
            "dias_validez": 15,
            "nombre_configuracion": "Perfil General",
            "es_activo": True,
        },
    )

    User = get_user_model()
    user = User.objects.filter(email="admin@test.local").first()
    client.force_authenticate(user=user)

    url = reverse("v1:configuracion-cotizacion-list")
    response = client.get(url)
    assert response.status_code == 200, response.content


@pytest.mark.django_db
def test_api_activar_configuracion_por_uuid(empresa, factory_empresa):
    """Bug heredado: activar() recibia `pk=` pero el lookup es `uuid` -> 500."""
    factory_empresa()
    config = ConfiguracionCotizacion.objects.create(
        nombre_configuracion="Perfil Inactivo", dias_validez=10, es_activo=False
    )
    client = APIClient()
    client.force_authenticate(user=get_user_model().objects.get(email="admin@test.local"))

    url = reverse("v1:configuracion-cotizacion-activar", kwargs={"uuid": config.uuid})
    response = client.post(url)
    assert response.status_code == 200, response.content
    config.refresh_from_db()
    assert config.es_activo is True
