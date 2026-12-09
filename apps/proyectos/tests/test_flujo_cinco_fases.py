"""
Flujo de 5 fases (plan de reestructuracion 2026-12-04): requisitos propios de cada fase, SIN el
fixture que abre los gates heredados.

0 Registro -> 1 Alcance del proyecto -> 2 Planeacion y SST -> 3 Ejecucion -> 4 Cierre.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.compras.models import PlantillaOrdenCompra
from apps.compras.requisiciones.models import RequisicionCompra
from apps.empresa.models import Sede
from apps.proyectos.models import ChecklistPlaneacionProyecto, ItemPresupuestoProyecto, Proyecto
from apps.proyectos.services.inicio_service import ProyectoInicioAprobacionService
from apps.proyectos.tests.alcance_datos import ALCANCE_COMPLETO
from apps.proyectos.tests.conftest import dejar_listo_para_cierre

PRY = "/api/v1/proyectos/"


def _avanzar(api, proyecto, fase):
    return api.post(f"{PRY}{proyecto.uuid}/avanzar-fase/", {"fase": fase}, format="json")


@pytest.fixture
def abrir_aprobacion_inicio(monkeypatch):
    """Solo el gate de aprobacion economica (lo cubre test_fase1_viabilidad_aprobacion)."""
    monkeypatch.setattr(
        ProyectoInicioAprobacionService, "can_enter_planeacion", staticmethod(lambda p: True)
    )


@pytest.fixture
def proyecto_registrado(db):
    return Proyecto.objects.create(
        nombre="Flujo 5 fases",
        fase_actual="BORRADOR",
        cliente_nombre="Cliente Flujo",
        fecha_inicio=dt.date.today(),
        responsable_comercial_id=1,
        responsable_comercial_nombre="Asesor",
    )


@pytest.mark.django_db
def test_fase0_exige_cliente_fecha_y_comercial(api_admin):
    r = api_admin.post(PRY, {"nombre": "Incompleto"}, format="json")
    assert r.status_code == 400, r.content
    texto = str(r.json())
    assert "cliente" in texto and "comercial" in texto and "fecha" in texto

    r = api_admin.post(
        PRY,
        {
            "nombre": "Completo",
            "cliente_nombre": "Cliente",
            "fecha_inicio": str(dt.date.today()),
            "responsable_comercial_id": 1,
            "responsable_comercial_nombre": "Asesor",
        },
        format="json",
    )
    assert r.status_code == 201, r.content


@pytest.mark.django_db
def test_fase0_a_fase1_bloquea_si_falta_el_registro(api_admin):
    p = Proyecto.objects.create(nombre="Sin registro", fase_actual="BORRADOR")
    r = _avanzar(api_admin, p, "INICIO")
    assert r.status_code == 400 and "registro_incompleto" in str(r.json()), r.content


@pytest.mark.django_db
def test_fase1_exige_alcance_y_responsable_tecnico(
    api_admin, proyecto_registrado, abrir_aprobacion_inicio
):
    assert _avanzar(api_admin, proyecto_registrado, "INICIO").status_code == 200
    r = _avanzar(api_admin, proyecto_registrado, "PLANEACION")
    assert r.status_code == 400 and "alcance_incompleto" in str(r.json()), r.content

    r = api_admin.patch(
        f"{PRY}{proyecto_registrado.uuid}/",
        {**{k: (str(v) if hasattr(v, "isoformat") else v) for k, v in ALCANCE_COMPLETO.items()}},
        format="json",
    )
    assert r.status_code == 200, r.content
    r = _avanzar(api_admin, proyecto_registrado, "PLANEACION")
    assert r.status_code == 400 and "responsable tecnico" in str(r.json()), r.content

    r = api_admin.patch(
        f"{PRY}{proyecto_registrado.uuid}/",
        {"responsable_tecnico_id": 2, "responsable_tecnico_nombre": "Ing. Tecnico"},
        format="json",
    )
    assert r.status_code == 200, r.content
    assert _avanzar(api_admin, proyecto_registrado, "PLANEACION").status_code == 200


@pytest.fixture
def en_planeacion(db):
    return Proyecto.objects.create(
        nombre="En planeacion",
        fase_actual="PLANEACION",
        cliente_nombre="Cliente Flujo",
        fecha_inicio=dt.date.today(),
        responsable_comercial_id=1,
        responsable_tecnico_id=2,
        **{**ALCANCE_COMPLETO, "alcance_vendido": "Alcance"},
    )


@pytest.mark.django_db
def test_fase2_checklist_sst_bloquea_ejecucion(api_admin, en_planeacion):
    r = _avanzar(api_admin, en_planeacion, "EJECUCION")
    assert r.status_code == 400 and "planeacion_incompleta" in str(r.json()), r.content

    url = f"{PRY}{en_planeacion.uuid}/planeacion-checklist/"
    r = api_admin.patch(
        url,
        {"nivel_riesgo_cliente": "ALTO", "cantidad_personal": 3, "requiere_alturas": True},
        format="json",
    )
    assert r.status_code == 200, r.content
    pendientes = " ".join(r.json()["bloqueos_planeacion"])
    assert "PILA" in pendientes and "alturas" in pendientes and "permisos" in pendientes.lower()

    # Guardado parcial NO avanza de fase
    en_planeacion.refresh_from_db()
    assert en_planeacion.fase_actual == "PLANEACION"

    r = api_admin.patch(
        url,
        {
            "pila_verificada": "CUMPLIDO",
            "permisos_alturas": "CUMPLIDO",
            "permisos_trabajo": "NO_APLICA",
            "epp_completo": "CUMPLIDO",
            "ats_charla": "CUMPLIDO",
        },
        format="json",
    )
    assert r.status_code == 200, r.content
    # Falta el responsable operativo
    r = _avanzar(api_admin, en_planeacion, "EJECUCION")
    assert r.status_code == 400 and "responsable operativo" in str(r.json()), r.content

    Proyecto.objects.filter(pk=en_planeacion.pk).update(responsable_operativo_id=3)
    assert _avanzar(api_admin, en_planeacion, "EJECUCION").status_code == 200


@pytest.mark.django_db
def test_checklist_valida_valores(api_admin, en_planeacion):
    url = f"{PRY}{en_planeacion.uuid}/planeacion-checklist/"
    assert api_admin.patch(url, {"pila_verificada": "TAL VEZ"}, format="json").status_code == 400
    assert api_admin.patch(url, {"cantidad_personal": -1}, format="json").status_code == 400
    assert ChecklistPlaneacionProyecto.objects.filter(proyecto=en_planeacion).count() == 0


@pytest.mark.django_db
def test_abastecimiento_semaforo_y_requisiciones(api_admin, usuario_admin, en_planeacion):
    cliente = Cliente.objects.create(
        razon_social="Cliente Real", numero_documento="900111222", tipo_documento="NIT"
    )
    Proyecto.objects.filter(pk=en_planeacion.pk).update(cliente_id=cliente.id)
    sede = Sede.objects.create(nombre="Sede Abast")
    Proyecto.objects.filter(pk=en_planeacion.pk).update(sede=sede)
    PlantillaOrdenCompra.objects.create(
        nombre="Plantilla Req Proyecto",
        tipo_documento="REQUISICION",
        prefijo="RQ",
        rango_desde=1,
        rango_hasta=999,
        consecutivo_actual=1,
        vigente=True,
    )
    item = ItemPresupuestoProyecto.objects.create(
        proyecto=en_planeacion,
        categoria="MATERIALES",
        descripcion="Cable UTP",
        cantidad=Decimal("10"),
        valor_unitario=Decimal("1000"),
        subtotal=Decimal("10000"),
    )
    base = f"{PRY}{en_planeacion.uuid}/"

    r = api_admin.get(f"{base}abastecimiento/")
    # Sin estimado propio se asume el valor vendido: margen 0 % => alerta amarilla
    assert r.status_code == 200 and r.json()["semaforo"] == "AMARILLO", r.content

    # Costo a la fecha por debajo de lo vendido => margen sano (verde)
    r = api_admin.post(
        f"{base}abastecimiento/actualizar-item/",
        {"item_uuid": str(item.uuid), "costo_planeado_fecha": "700"},
        format="json",
    )
    assert r.json()["semaforo"] == "VERDE", r.content

    # Costo a la fecha mayor que lo vendido => sobrecosto (rojo)
    r = api_admin.post(
        f"{base}abastecimiento/actualizar-item/",
        {"item_uuid": str(item.uuid), "costo_planeado_fecha": "1500"},
        format="json",
    )
    assert r.status_code == 200, r.content
    assert r.json()["semaforo"] == "ROJO"
    assert r.json()["items"][0]["alerta"] == "ROJO"

    r = api_admin.post(f"{base}generar-requisiciones/", {"items": []}, format="json")
    assert r.status_code == 400

    r = api_admin.post(f"{base}generar-requisiciones/", {"items": [str(item.uuid)]}, format="json")
    assert r.status_code == 201, r.content
    req_uuid = r.json()["requisiciones"][0]["uuid"]
    assert RequisicionCompra.objects.filter(uuid=req_uuid, proyecto=en_planeacion).exists()
    item.refresh_from_db()
    assert str(item.requisicion_uuid) == req_uuid

    # No se duplica
    r = api_admin.post(f"{base}generar-requisiciones/", {"items": [str(item.uuid)]}, format="json")
    assert r.status_code == 400


@pytest.mark.django_db
def test_fase3_no_exige_acta_para_pasar_a_cierre(api_admin):
    p = Proyecto.objects.create(nombre="Ejecucion", fase_actual="EJECUCION")
    Proyecto.objects.filter(pk=p.pk).update(estado_tarea="COMPLETADO", porcentaje_avance=100)
    r = _avanzar(api_admin, p, "CIERRE")
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_fase4_cierre_definitivo_exige_acta_informe_y_retroalimentacion(api_admin):
    p = Proyecto.objects.create(
        nombre="Cierre", fase_actual="CIERRE", fecha_inicio=dt.date.today() - dt.timedelta(days=10)
    )
    url = f"{PRY}{p.uuid}/cerrar-definitivamente/"
    r = api_admin.post(url)
    assert r.status_code == 400, r.content
    bloqueos = " ".join(r.json()["bloqueos_cierre"])
    assert "Acta" in bloqueos and "retroalimentacion" in bloqueos

    # Campos de cierre editables en Fase 4; el resto es solo lectura
    r = api_admin.patch(
        f"{PRY}{p.uuid}/",
        {
            "retroalimentacion": "Salio bien; desviacion de tiempos por permisos del cliente.",
            "acciones_mejora": [{"accion": "Ajustar tiempos de instalacion", "tipo": "PREVENTIVA"}],
        },
        format="json",
    )
    assert r.status_code == 200, r.content
    assert api_admin.patch(f"{PRY}{p.uuid}/", {"nombre": "Otro"}, format="json").status_code == 400

    Proyecto.objects.filter(pk=p.pk).update(
        acta_entrega_archivo="proyectos/entregas/acta.pdf",
        informe_final_archivo="proyectos/finales/informe.pdf",
    )
    r = api_admin.post(url)
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    assert cuerpo["estado_general"] == "CERRADO"
    assert cuerpo["tiempo_real_dias"] == 10

    # Ya cerrado: solo lectura y el cierre es idempotente
    assert (
        api_admin.patch(
            f"{PRY}{p.uuid}/", {"retroalimentacion": "cambio"}, format="json"
        ).status_code
        == 400
    )
    assert api_admin.post(url).status_code == 200


@pytest.mark.django_db
def test_balance_de_cierre_expone_utilidad_y_dias(api_admin):
    p = Proyecto.objects.create(
        nombre="Balance",
        fase_actual="CIERRE",
        fecha_inicio=dt.date.today() - dt.timedelta(days=5),
        fecha_fin_estimada=dt.date.today() + dt.timedelta(days=5),
    )
    dejar_listo_para_cierre(p)
    r = api_admin.get(f"{PRY}{p.uuid}/cierre/")
    assert r.status_code == 200, r.content
    balance = r.json()["balance"]
    assert balance["dias_planeados"] == 10 and balance["dias_reales"] == 5
    assert balance["semaforo"] in {"VERDE", "AMARILLO", "ROJO"}
    assert r.json()["cerrado_definitivamente"] is False


@pytest.mark.django_db
def test_fase3_solicitud_especial_y_categoria_otros(api_admin):
    p = Proyecto.objects.create(
        nombre="Seguimiento", fase_actual="EJECUCION", fecha_inicio=dt.date.today()
    )
    r = api_admin.post(
        "/api/v1/proyectos/tareas-diarias/",
        {
            "proyecto_uuid": str(p.uuid),
            "titulo": "Punto adicional pedido por el cliente",
            "fecha_inicio": str(dt.date.today()),
            "fecha_fin": str(dt.date.today()),
            "es_solicitud_especial": True,
            "detalle_solicitud": "10 m de canaleta adicional",
        },
        format="json",
    )
    assert r.status_code == 201, r.content
    assert r.json()["es_solicitud_especial"] is True

    item = ItemPresupuestoProyecto.objects.create(
        proyecto=p,
        categoria="OTROS",
        descripcion="Viaticos",
        cantidad=1,
        valor_unitario=500,
        subtotal=500,
    )
    assert item.get_categoria_display() == "Otros / Viaticos"


def test_fase4_acciones_de_mejora_con_etiqueta_de_desviacion(api_admin):
    p = Proyecto.objects.create(
        nombre="Etiquetas",
        fase_actual="CIERRE",
        fecha_inicio=dt.date.today() - dt.timedelta(days=5),
    )
    url = f"{PRY}{p.uuid}/"
    ok = api_admin.patch(
        url,
        {
            "acciones_mejora": [
                {
                    "accion": "Cotizar mas horas de obra",
                    "tipo": "preventiva",
                    "etiqueta": "subestimacion_mano_obra",
                },
                {"accion": "  ", "tipo": "CORRECTIVA"},  # sin texto: se descarta
                {"accion": "Sin causa dicha", "tipo": "CORRECTIVA"},  # etiqueta opcional
            ]
        },
        format="json",
    )
    assert ok.status_code == 200, ok.content
    p.refresh_from_db()
    assert p.acciones_mejora == [
        {
            "accion": "Cotizar mas horas de obra",
            "tipo": "PREVENTIVA",
            "etiqueta": "SUBESTIMACION_MANO_OBRA",
        },
        {"accion": "Sin causa dicha", "tipo": "CORRECTIVA"},
    ]
    malo = api_admin.patch(
        url, {"acciones_mejora": [{"accion": "x", "etiqueta": "INVENTADA"}]}, format="json"
    )
    assert malo.status_code == 400
    assert (
        api_admin.patch(
            url, {"acciones_mejora": [{"accion": "x", "tipo": "OTRO"}]}, format="json"
        ).status_code
        == 400
    )
    cierre = api_admin.get(f"{PRY}{p.uuid}/cierre/").json()
    codigos = [e["codigo"] for e in cierre["retroalimentacion"]["etiquetas_desviacion"]]
    assert "DEMORA_PROVEEDOR" in codigos and "ALCANCE_NO_COBRADO" in codigos
