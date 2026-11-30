"""
Regresiones de la auditoria de Cotizaciones:

- `sede` se guarda al crear y al hacer PATCH (antes se descartaba en silencio).
- El vencimiento se recalcula si cambia `fecha_emision` o el perfil (antes quedaba antes de la emision).
- `numero_cotizacion` es el mismo `codigo_unico` del consecutivo reservado (un solo numero por
  cotizacion, decision del usuario 2026-11-30).
"""

from datetime import date

import pytest

from apps.clientes.models import Cliente
from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion
from apps.empresa.models import Sede

COT = "/api/v1/cotizaciones/"


@pytest.fixture
def contexto(db):
    cliente = Cliente.objects.create(
        razon_social="Cliente Sede",
        tipo_documento="CC",
        numero_documento="700200",
        activo=True,
    )
    config = ConfiguracionCotizacion.objects.create(
        nombre_configuracion="Cfg", es_activo=True, dias_validez=15, prefijo_secuencia="T-"
    )
    sede = Sede.objects.first() or Sede.objects.create(nombre="Sede Cot")
    return cliente, config, sede


def _cuerpo(cliente, config, **extra):
    return {
        "cliente": str(cliente.uuid),
        "configuracion": config.id,
        "items": [
            {
                "tipo_item": "PRODUCTO",
                "descripcion": "x",
                "cantidad": "1",
                "costo_unitario": "1000",
                "porcentaje_utilidad": "0",
                "orden": 1,
            }
        ],
        **extra,
    }


@pytest.mark.django_db
def test_sede_se_guarda_al_crear_y_al_hacer_patch(api_admin, contexto):
    cliente, config, sede = contexto
    resp = api_admin.post(COT, _cuerpo(cliente, config, sede=str(sede.uuid)), format="json")
    assert resp.status_code == 201, resp.content
    cot = Cotizacion.objects.get(uuid=resp.json()["uuid"])
    assert cot.sede_id == sede.id

    otra = Sede.objects.create(nombre="Otra sede cot")
    resp = api_admin.patch(f"{COT}{cot.uuid}/", {"sede": str(otra.uuid)}, format="json")
    assert resp.status_code == 200, resp.content
    cot.refresh_from_db()
    assert cot.sede_id == otra.id


@pytest.mark.django_db
def test_patch_de_fecha_emision_recalcula_el_vencimiento(api_admin, contexto):
    cliente, config, _ = contexto
    resp = api_admin.post(COT, _cuerpo(cliente, config), format="json")
    cot = Cotizacion.objects.get(uuid=resp.json()["uuid"])

    resp = api_admin.patch(f"{COT}{cot.uuid}/", {"fecha_emision": "2026-12-01"}, format="json")
    assert resp.status_code == 200, resp.content
    cot.refresh_from_db()
    assert cot.fecha_vencimiento == date(2026, 12, 16)  # emision + 15 dias de validez


@pytest.mark.django_db
def test_numero_cotizacion_coincide_con_el_consecutivo_del_codigo(api_admin, contexto):
    cliente, config, _ = contexto
    for esperado in (1, 2):
        resp = api_admin.post(COT, _cuerpo(cliente, config), format="json")
        assert resp.status_code == 201, resp.content
        body = resp.json()
        assert body["numero_cotizacion"] == body["codigo_unico"] == f"T-{esperado:04d}"
