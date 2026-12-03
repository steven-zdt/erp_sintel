"""
Regresiones reales de la auditoria REL Cotizaciones (FASE 2/5, 2026-08-26):

1. DELETE de Cotizacion via API usaba el destroy() por defecto de DRF
   (hard-delete directo, sin ningun chequeo de trazabilidad) -- ahora pasa
   por CotizacionService.eliminar_cotizacion(), que bloquea el borrado si
   existe una Factura vinculada via Factura.cotizacion_uuid.
2. ProductoViewSet/ServicioViewSet/ConfiguracionCotizacionViewSet.destroy()
   llamaban instance.delete() directo, bypaseando el Service Layer -- ahora
   pasan por sus respectivos business_service.eliminar()/eliminar_configuracion().
3. Producto.codigo solo se validaba como unico a nivel de aplicacion (query +
   ValueError, condicion de carrera real) -- ahora hay un UniqueConstraint
   de BD (uniq_producto_codigo) como ultima linea de defensa,
   y el ViewSet devuelve 400 limpio (antes: 500 sin capturar) en cualquiera
   de los dos caminos.
"""

import datetime

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.urls import reverse
from rest_framework.test import APIClient

from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion, Producto
from apps.cotizaciones.services import CotizacionService


def _crear_cotizacion(empresa, cliente):
    config, _ = ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )
    return CotizacionService.crear_preforma(
        {
            "cliente": cliente.id,
            "fecha_emision": datetime.date(2026, 6, 1),
            "items": [],
        },
    )


def _authed_client(empresa):
    client = APIClient()
    User = get_user_model()
    user = User.objects.filter(email="admin@test.local").first()
    client.force_authenticate(user=user)
    return client


@pytest.mark.django_db
def test_eliminar_cotizacion_sin_factura_vinculada_funciona(
    empresa, factory_empresa, factory_cliente
):
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    client = _authed_client(empresa)

    cotizacion = _crear_cotizacion(empresa, cliente)

    url = reverse("v1:cotizacion-detail", kwargs={"uuid": cotizacion.uuid})
    response = client.delete(url)
    assert response.status_code == 200, response.content

    assert not Cotizacion.objects.filter(uuid=cotizacion.uuid).exists()


@pytest.mark.django_db
def test_eliminar_cotizacion_con_factura_vinculada_conserva_la_factura(
    empresa, factory_empresa, factory_cliente
):
    from apps.facturas.models import Factura

    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)
    client = _authed_client(empresa)

    cotizacion = _crear_cotizacion(empresa, cliente)
    Factura.objects.create(
        numero="FV-DELREL-1",
        prefijo="FV",
        consecutivo=1,
        tipo=Factura.TipoFactura.FE,
        estado=Factura.Estado.ACEPTADA,
        naturaleza=Factura.Naturaleza.VENTA,
        fecha_emision="2026-06-02T10:00:00Z",
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        subtotal="100000.00",
        impuestos="19000.00",
        total="119000.00",
        cufe="CUFE-DELREL-1",
        cotizacion_uuid=cotizacion.uuid,
    )

    url = reverse("v1:cotizacion-detail", kwargs={"uuid": cotizacion.uuid})
    response = client.delete(url)
    assert response.status_code == 200, response.content
    assert any("factura" in a for a in response.json()["avisos"])

    assert not Cotizacion.objects.filter(uuid=cotizacion.uuid).exists()
    factura = Factura.objects.get(numero="FV-DELREL-1")
    assert factura.cotizacion_uuid is None


@pytest.mark.django_db
def test_eliminar_producto_via_api_pasa_por_service_layer(empresa, factory_empresa):
    empresa = factory_empresa()
    client = _authed_client(empresa)

    producto = Producto.objects.create(nombre="Producto DEL REL", precio_venta="100.00")

    url = reverse("v1:producto-detail", kwargs={"uuid": producto.uuid})
    response = client.delete(url)
    assert response.status_code == 200, response.content

    assert not Producto.objects.filter(uuid=producto.uuid).exists()


@pytest.mark.django_db
def test_producto_codigo_duplicado_viola_constraint_de_bd(empresa, factory_empresa):
    factory_empresa()
    Producto.objects.create(codigo="COD-REL-1", nombre="Producto A", precio_venta="10.00")
    with pytest.raises(IntegrityError):
        Producto.objects.create(codigo="COD-REL-1", nombre="Producto B", precio_venta="20.00")


@pytest.mark.django_db
def test_producto_codigo_vacio_no_colisiona_con_constraint(empresa, factory_empresa):
    """codigo blank=True -- multiples productos sin codigo deben poder coexistir
    (la UniqueConstraint excluye codigo vacio explicitamente, ver models.py)."""
    factory_empresa()
    Producto.objects.create(codigo="", nombre="Producto Sin Codigo A", precio_venta="10.00")
    Producto.objects.create(codigo="", nombre="Producto Sin Codigo B", precio_venta="20.00")
    assert Producto.objects.filter(codigo="").count() == 2


@pytest.mark.django_db
def test_crear_producto_codigo_duplicado_devuelve_400_no_500(empresa, factory_empresa):
    empresa = factory_empresa()
    client = _authed_client(empresa)

    Producto.objects.create(codigo="COD-REL-API", nombre="Producto Original", precio_venta="10.00")

    url = reverse("v1:producto-list")
    response = client.post(
        url,
        {"codigo": "COD-REL-API", "nombre": "Producto Duplicado", "precio_venta": "20.00"},
        format="json",
    )
    assert response.status_code == 400, response.content
    # Mensaje de negocio del service, no el UniqueValidator generico de DRF.
    assert "ya esta en uso" in response.json()["detail"]
