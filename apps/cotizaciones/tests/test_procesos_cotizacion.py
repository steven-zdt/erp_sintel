"""
Una cotizacion aprobada muestra los procesos que abre (factura, solicitud de compra, proyecto, venta)
y permite generar la solicitud de compra desde alli. Todo es opcional: solo es control para el usuario.
"""

# ruff: noqa: F811 -- `perfil` es el fixture importado

from datetime import date, timedelta

import pytest
from django.utils import timezone

from apps.compras.tests.factories import datos_numeracion_requisicion
from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services.procesos_service import codigo_proyecto
from apps.cotizaciones.tests.test_plantillas_cotizacion import COTIZACIONES, _cuerpo, perfil  # noqa: F401
from apps.empresa.models import Sede
from apps.proyectos.models import Proyecto


@pytest.mark.django_db
def test_generar_requisicion_desde_la_cotizacion_y_seguir_sus_procesos(
    client, usuario_admin, api_admin, perfil, factory_cliente, empresa
):
    cliente = factory_cliente(empresa=empresa)
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, cliente=cliente.id), format="json")
    assert r.status_code == 201, r.content
    cot = Cotizacion.objects.get(uuid=r.json()["uuid"])
    client.force_login(usuario_admin)

    def panel():
        return client.get(f"/ui/cotizaciones/partials/ver/{cot.uuid}/").content.decode()

    def formulario():
        url = f"/api/v1/compras/requisiciones/render-offcanvas/crear/?cotizacion={cot.uuid}"
        return client.get(url).content.decode()

    def fila():
        r = api_admin.post(COTIZACIONES + "dt/", {"draw": 1, "length": 10}, format="json")
        assert r.status_code == 200, r.content
        return next(f for f in r.json()["data"] if f["uuid"] == str(cot.uuid))

    # Sin aprobar no hay procesos ni precarga
    assert "cot-det-procesos" not in panel()
    assert "data-cotizacion-uuid" not in formulario()

    r = api_admin.post(
        f"{COTIZACIONES}{cot.uuid}/aprobar-cliente/",
        {"fecha_aprobacion": timezone.localdate().isoformat()},
        format="multipart",
    )
    assert r.status_code == 200, r.content
    html = panel()
    assert 'data-cot-accion="generar-requisicion"' in html and "Sin proyecto." in html
    assert 'data-cot-accion="crear-proyecto"' in html
    antes = fila()
    assert antes["requisicion_numero"] is None and antes["proyecto_codigo"] is None

    html = formulario()
    assert f'data-cotizacion-uuid="{cot.uuid}"' in html
    assert f'<option value="{cliente.uuid}" selected>' in " ".join(html.split())

    datos = datos_numeracion_requisicion(as_uuid=True)
    datos["cliente"] = str(cliente.uuid)
    Sede.objects.get_or_create(nombre="Sede Procesos")
    cuerpo_requisicion = {
        **datos,
        "fecha_solicitud": date.today().isoformat(),
        "fecha_necesidad": (date.today() + timedelta(days=7)).isoformat(),
        "tipo": "BIEN",
        "prioridad": "MEDIA",
        "justificacion": "Atender la cotizacion",
        "cotizaciones": [str(cot.uuid)],
        "items": [
            {
                "tipo_item": "BIEN",
                "descripcion": "Equipo",
                "cantidad_solicitada": "1",
                "valor_unitario_estimado": "1000",
                "porcentaje_iva": "19",
            }
        ],
    }
    r = api_admin.post("/api/v1/compras/requisiciones/", cuerpo_requisicion, format="json")
    assert r.status_code == 201, r.content
    numero, primera = r.json()["numero_documento"], r.json()["uuid"]

    html = panel()
    assert numero in html and 'data-cot-accion="ver-requisicion"' in html
    assert "Generar otra solicitud de compra" in html
    assert fila()["requisicion_numero"] == numero and fila()["requisiciones_total"] == 1

    # Admite otra solicitud de compra; la cancelada pierde el vinculo (decisiones del usuario 2026-11-30)
    assert f'data-cotizacion-uuid="{cot.uuid}"' in formulario()
    r = api_admin.post("/api/v1/compras/requisiciones/", cuerpo_requisicion, format="json")
    assert r.status_code == 201, r.content
    segunda = r.json()["numero_documento"]
    assert segunda != numero and fila()["requisiciones_total"] == 2
    r = api_admin.get("/api/v1/compras/requisiciones/cotizaciones-disponibles/")
    disponible = next(c for c in r.json() if c["uuid"] == str(cot.uuid))
    assert disponible["requisiciones"] == sorted([numero, segunda])
    valores = client.get(
        f"/api/v1/compras/requisiciones/render-valores-cotizacion/?uuid={cot.uuid}"
    ).content.decode()
    assert f"Solicitudes de Compra de esta cotización: {numero}, {segunda}" in valores

    r = api_admin.post(f"/api/v1/compras/requisiciones/{primera}/cancelar/", {}, format="json")
    assert r.status_code == 200, r.content
    assert numero not in panel() and segunda in panel()
    assert fila()["requisicion_numero"] == segunda and fila()["requisiciones_total"] == 1

    # Un proyecto vinculado desde Proyectos tambien cuenta: no se ofrece ni se crea otro
    proyecto = Proyecto.objects.create(nombre="Vinculado", codigo="PRJ-X-1", cotizacion=cot)
    html = panel()
    assert "PRJ-X-1" in html and 'data-cot-accion="crear-proyecto"' not in html
    assert fila()["proyecto_codigo"] == "PRJ-X-1"
    cot.items.create(
        tipo_item="SERVICIO", descripcion="Instalacion", cantidad=1, costo_unitario=100
    )
    r = api_admin.post(f"{COTIZACIONES}{cot.uuid}/convertir-a-proyecto/", {}, format="json")
    assert r.status_code == 200 and r.json()["uuid"] == str(proyecto.uuid), r.content
    assert Proyecto.objects.count() == 1

    # Y el creado desde la cotizacion se reconoce por su codigo
    Proyecto.objects.filter(pk=proyecto.pk).update(cotizacion=None, codigo=codigo_proyecto(cot))
    assert fila()["proyecto_codigo"] == codigo_proyecto(cot)
    assert codigo_proyecto(cot) in panel()
