"""El contacto comercial (nombre + correo) es distinto del correo de facturacion del cliente."""

import pytest

from apps.clientes.models import ContactoCliente
from apps.clientes.services.crud_service import ContactoCRUDService


@pytest.mark.django_db
def test_un_solo_contacto_comercial_por_cliente(empresa, factory_cliente):
    cliente = factory_cliente(empresa=empresa)
    a = ContactoCRUDService.create_contacto(
        {
            "cliente_id": cliente.id,
            "nombre_completo": "Ana",
            "email": "ana@x.co",
            "es_contacto_comercial": True,
        }
    )
    b = ContactoCRUDService.create_contacto(
        {
            "cliente_id": cliente.id,
            "nombre_completo": "Beto",
            "email": "beto@x.co",
            "es_contacto_comercial": True,
        }
    )

    a.refresh_from_db()
    assert not a.es_contacto_comercial and b.es_contacto_comercial
    assert cliente.contacto_comercial.id == b.id


@pytest.mark.django_db
def test_sin_contacto_comercial_no_se_cae_al_correo_de_facturacion(empresa, factory_cliente):
    cliente = factory_cliente(empresa=empresa)
    cliente.email = "facturacion@x.co"
    cliente.save()
    ContactoCliente.objects.create(cliente=cliente, nombre_completo="Ana", email="ana@x.co")

    assert cliente.contacto_comercial is None
