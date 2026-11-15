"""
D4 (decision del usuario 2026-11-15): al crear un proyecto se puede elegir su cotizacion; el
cliente se DERIVA de ella (SSoT). Paso 1 (aditivo): el alta acepta, valida y enlaza la cotizacion
cuando llega `cotizacion_uuid` -- sin hacerla aun obligatoria (eso llega con el selector de la UI).

Reglas (mismas que vincular_cotizacion): la cotizacion existe, esta APROBADA y no es ya la
cotizacion principal de otro proyecto.
"""

import datetime

import pytest
from rest_framework import status

from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services import CotizacionService
from apps.proyectos.models import Proyecto

URL = "/api/v1/proyectos/"

_ITEM_SERVICIO = {
    "tipo_item": "SERVICIO",
    "descripcion": "Instalacion y configuracion",
    "cantidad": 1,
    "costo_unitario": 1000,
    "porcentaje_utilidad": 30,
    "unidad": "UND",
    "orden": 1,
}


def _cliente():
    from apps.clientes.models import Cliente

    cliente = Cliente.objects.first()
    if not cliente:
        cliente = Cliente.objects.create(
            tipo_persona="JURIDICA",
            tipo_documento="NIT",
            numero_documento="800123456",
            razon_social="CLIENTE TEST S.A.S.",
            direccion="Calle de prueba",
            telefono="3111111111",
            email="cliente@test.com",
            regimen_tributario="ORDINARIO",
        )
    return cliente


def _cotizacion_aprobada(cliente):
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )
    cot = CotizacionService.crear_preforma(
        {
            "cliente": cliente.id,
            "fecha_emision": datetime.date(2026, 3, 30),
            "items": [_ITEM_SERVICIO],
        }
    )
    CotizacionService.cambiar_estado(cot, Cotizacion.Estado.ENVIADA)
    return CotizacionService.cambiar_estado(cot, Cotizacion.Estado.APROBADA)


def _payload(nombre="Proyecto con cotizacion", **extra):
    return {"nombre": nombre, "tipo_servicio": "PROYECTO_INTEGRAL", "descripcion": "x", **extra}


@pytest.mark.django_db
def test_crear_con_cotizacion_enlaza_y_deriva_cliente(api_admin, empresa):
    cliente = _cliente()
    cot = _cotizacion_aprobada(cliente)

    resp = api_admin.post(URL, _payload(cotizacion_uuid=str(cot.uuid)), format="json")

    assert resp.status_code == status.HTTP_201_CREATED, resp.data
    proyecto = Proyecto.objects.get(uuid=resp.data["uuid"])
    assert proyecto.cotizacion_id == cot.id
    assert proyecto.cliente_id == cliente.id
    assert proyecto.cliente_nombre == cliente.razon_social


@pytest.mark.django_db
def test_crear_con_cotizacion_no_aprobada_rechaza(api_admin, empresa):
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )
    cliente = _cliente()
    cot = CotizacionService.crear_preforma(
        {
            "cliente": cliente.id,
            "fecha_emision": datetime.date(2026, 3, 30),
            "items": [_ITEM_SERVICIO],
        }
    )  # queda en BORRADOR, no APROBADA

    resp = api_admin.post(URL, _payload(cotizacion_uuid=str(cot.uuid)), format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert not Proyecto.objects.filter(nombre="Proyecto con cotizacion").exists()


@pytest.mark.django_db
def test_crear_con_cotizacion_usada_por_otro_rechaza(api_admin, empresa):
    cliente = _cliente()
    cot = _cotizacion_aprobada(cliente)

    primera = api_admin.post(URL, _payload("Primero", cotizacion_uuid=str(cot.uuid)), format="json")
    assert primera.status_code == status.HTTP_201_CREATED

    segunda = api_admin.post(URL, _payload("Segundo", cotizacion_uuid=str(cot.uuid)), format="json")
    assert segunda.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_crear_sin_cotizacion_sigue_permitido(api_admin):
    # Paso 1 es aditivo: sin cotizacion_uuid el alta sigue funcionando como antes.
    resp = api_admin.post(URL, _payload("Sin cotizacion"), format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    assert Proyecto.objects.get(uuid=resp.data["uuid"]).cotizacion_id is None
