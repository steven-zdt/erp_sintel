"""Fase 2: visita tecnica, diseno por zonas y puntos, recursos, diferencias frente a la cotizacion,
pendientes y acta."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.exceptions import ValidationError

from apps.cotizaciones.models import Cotizacion, CotizacionItem
from apps.proyectos.models import ActaPreinstalacion, Proyecto
from apps.proyectos.services.planeacion_tecnica_service import (
    ActaService,
    DiferenciaService,
    DisenoService,
    PendienteService,
    PlaneacionTecnicaService,
    RecursoService,
    VisitaService,
)

PRY = "/api/v1/proyectos/"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def _item(cot, orden, tipo, desc, cant, costo="100"):
    return CotizacionItem.objects.create(
        cotizacion=cot,
        tipo_item=tipo,
        descripcion=desc,
        cantidad=Decimal(cant),
        costo_unitario=Decimal(costo),
        porcentaje_utilidad=Decimal("10"),
        precio_unitario_venta=Decimal("110"),
        subtotal_linea=Decimal("110") * Decimal(cant),
        orden=orden,
    )


@pytest.fixture
def cot(db):
    c = Cotizacion.objects.create(
        numero_cotizacion="PT-1",
        codigo_unico="PT-1",
        fecha_vencimiento=dt.date.today(),
        tercero_nombre="Cliente PT",
        estado=Cotizacion.Estado.APROBADA,
    )
    _item(c, 0, "PRODUCTO", "Camara IP", "4")
    _item(c, 1, "MATERIAL", "Cable UTP", "300")
    _item(c, 2, "SERVICIO", "Instalacion", "1")
    return c


@pytest.fixture
def pry(cot):
    return Proyecto.objects.create(
        nombre="Preinstalacion",
        fase_actual="PLANEACION",
        cliente_nombre="Cliente PT",
        cotizacion=cot,
    )


def _visita_realizada(pry):
    v = VisitaService.guardar(
        pry,
        {
            "fecha_visita": "2026-12-01",
            "tecnico_nombre": "Tec Uno",
            "hallazgos": "Cielo raso falso",
        },
    )
    VisitaService.agregar_adjunto(pry, v, SimpleUploadedFile("sitio.png", PNG), zona="Lobby")
    return VisitaService.marcar_realizada(pry, v)


def _diseno(pry, cot):
    z = DisenoService.guardar_zona(pry, {"nombre": "Lobby", "altura_trabajo_m": "3.5"})
    camara = cot.items.get(descripcion="Camara IP")
    DisenoService.guardar_punto(
        pry,
        z,
        {"descripcion": "Camara IP", "cantidad": "4", "cotizacion_item_uuid": str(camara.uuid)},
    )
    return z


def _recursos_iguales(pry, cot):
    for it in cot.items.exclude(tipo_item="SERVICIO"):
        RecursoService.crear(
            pry,
            {
                "tipo": "EQUIPO" if it.tipo_item == "PRODUCTO" else "MATERIAL",
                "descripcion": it.descripcion,
                "cantidad_requerida": it.cantidad,
                "cotizacion_item_uuid": str(it.uuid),
            },
        )


# ---------------------------------------------------------------- visita
def test_visita_exige_datos_y_foto_para_realizarse(pry):
    v = VisitaService.guardar(pry, {"fecha_visita": "2026-12-01"})
    with pytest.raises(ValidationError) as e:
        VisitaService.marcar_realizada(pry, v)
    assert "visita_incompleta" in str(e.value.detail) and "fotografia" in str(e.value.detail)
    v = _visita_realizada(pry)
    assert v.estado == "REALIZADA" and v.realizada_en


def test_adjunto_valida_extension_firma_y_tamano(pry):
    v = VisitaService.guardar(pry, {"fecha_visita": "2026-12-01"})
    with pytest.raises(ValidationError):
        VisitaService.agregar_adjunto(pry, v, SimpleUploadedFile("x.exe", b"MZ"))
    with pytest.raises(ValidationError):  # extension png, contenido no
        VisitaService.agregar_adjunto(pry, v, SimpleUploadedFile("x.png", b"no soy png"))
    with pytest.raises(ValidationError):
        VisitaService.guardar(pry, {"fecha_visita": "31/12/2026"})


# ------------------------------------------------------------- diferencias
def test_sin_diferencias_si_lo_verificado_coincide(pry, cot):
    _recursos_iguales(pry, cot)
    assert DiferenciaService.calcular(pry) == []


def test_diferencias_cantidad_nuevo_y_sin_verificar(pry, cot):
    camara = cot.items.get(descripcion="Camara IP")
    RecursoService.crear(
        pry,
        {
            "tipo": "EQUIPO",
            "descripcion": "Camara IP",
            "cantidad_requerida": 6,
            "cotizacion_item_uuid": str(camara.uuid),
        },
    )
    RecursoService.crear(
        pry, {"tipo": "MATERIAL", "descripcion": "Canaleta extra", "cantidad_requerida": 10}
    )
    RecursoService.crear(
        pry, {"tipo": "HERRAMIENTA", "descripcion": "Taladro", "cantidad_requerida": 1}
    )
    tipos = {d["tipo"]: d for d in DiferenciaService.calcular(pry)}
    assert set(tipos) == {"CANTIDAD", "NUEVO", "SIN_VERIFICAR"}  # herramienta y servicio no cuentan
    assert tipos["CANTIDAD"]["cantidad_cotizada"] == Decimal("4.00")
    assert tipos["CANTIDAD"]["cantidad_verificada"] == Decimal("6.00")
    assert tipos["SIN_VERIFICAR"]["descripcion"] == "Cable UTP"


def test_las_diferencias_no_modifican_la_cotizacion(pry, cot):
    antes = list(cot.items.values_list("cantidad", "subtotal_linea"))
    RecursoService.crear(
        pry,
        {
            "tipo": "EQUIPO",
            "descripcion": "Camara IP",
            "cantidad_requerida": 9,
            "cotizacion_item_uuid": str(cot.items.get(descripcion="Camara IP").uuid),
        },
    )
    DiferenciaService.sincronizar(pry)
    assert list(cot.items.values_list("cantidad", "subtotal_linea")) == antes


def test_decision_exige_motivo_y_se_reinicia_si_cambia_la_cantidad(pry, cot):
    camara = cot.items.get(descripcion="Camara IP")
    r = RecursoService.crear(
        pry,
        {
            "tipo": "EQUIPO",
            "descripcion": "Camara IP",
            "cantidad_requerida": 6,
            "cotizacion_item_uuid": str(camara.uuid),
        },
    )
    dif = DiferenciaService.sincronizar(pry)[0]
    with pytest.raises(ValidationError):
        DiferenciaService.decidir(pry, dif.uuid, "APROBADA", "")
    DiferenciaService.decidir(pry, dif.uuid, "APROBADA", "El cliente pidio 2 mas")
    assert pry.diferencias_planeacion.get(clave=dif.clave).estado == "APROBADA"
    RecursoService.actualizar(pry, r, {"cantidad_requerida": 7})
    DiferenciaService.sincronizar(pry)
    d = pry.diferencias_planeacion.get(clave=dif.clave)
    assert d.estado == "PENDIENTE" and d.decision_motivo == ""


def test_recurso_valida_tipo_cantidad_y_item_ajeno(pry, cot):
    with pytest.raises(ValidationError):
        RecursoService.crear(pry, {"tipo": "OTRO", "descripcion": "x", "cantidad_requerida": 1})
    with pytest.raises(ValidationError):
        RecursoService.crear(pry, {"tipo": "MATERIAL", "descripcion": "x", "cantidad_requerida": 0})
    servicio = cot.items.get(tipo_item="SERVICIO")
    with pytest.raises(ValidationError):  # un servicio no es un recurso verificable
        RecursoService.crear(
            pry,
            {
                "tipo": "MATERIAL",
                "descripcion": "x",
                "cantidad_requerida": 1,
                "cotizacion_item_uuid": str(servicio.uuid),
            },
        )


# -------------------------------------------------------------------- acta
def test_acta_exige_visita_realizada(pry):
    with pytest.raises(ValidationError) as e:
        ActaService.generar(pry)
    assert "acta_sin_visita" in str(e.value.detail)


def test_flujo_completo_hasta_acta_aprobada_y_pdf(pry, cot):
    _visita_realizada(pry)
    _recursos_iguales(pry, cot)
    _diseno(pry, cot)
    acta = ActaService.generar(pry)
    assert acta.version == 1 and acta.estado == "BORRADOR"
    # Sin precios en el acta
    assert (
        "110" not in str(acta.contenido["recursos"]) and "precio" not in str(acta.contenido).lower()
    )
    acta = ActaService.aprobar(pry)
    assert acta.estado == "APROBADA" and acta.aprobada_en and acta.pdf
    assert acta.pdf.read(5) == b"%PDF-"
    assert PlaneacionTecnicaService.bloqueos(pry) == []


def test_no_aprueba_con_diferencias_o_pendientes_criticos(pry, cot):
    _visita_realizada(pry)  # sin recursos: ambos cotizados quedan SIN_VERIFICAR
    ActaService.generar(pry)
    with pytest.raises(ValidationError) as e:
        ActaService.aprobar(pry)
    assert "acta_no_aprobable" in str(e.value.detail)
    for d in pry.diferencias_planeacion.all():
        DiferenciaService.decidir(pry, d.uuid, "APROBADA", "No aplica en este sitio")
    p = PendienteService.crear(pry, {"descripcion": "Permiso del edificio", "critico": True})
    with pytest.raises(ValidationError):
        ActaService.aprobar(pry)
    PendienteService.actualizar(pry, p, {"estado": "CERRADO"})
    ActaService.generar(pry)
    assert ActaService.aprobar(pry).estado == "APROBADA"


def test_cambiar_la_planeacion_deja_el_acta_desactualizada(pry, cot):
    _visita_realizada(pry)
    _recursos_iguales(pry, cot)
    _diseno(pry, cot)
    ActaService.generar(pry)
    ActaService.aprobar(pry)
    assert PlaneacionTecnicaService.bloqueos(pry) == []
    RecursoService.crear(
        pry, {"tipo": "HERRAMIENTA", "descripcion": "Escalera", "cantidad_requerida": 1}
    )
    assert any("desactualizada" in b for b in PlaneacionTecnicaService.bloqueos(pry))
    ActaService.generar(pry)
    ActaService.aprobar(pry)
    assert PlaneacionTecnicaService.bloqueos(pry) == []
    assert list(pry.actas_preinstalacion.values_list("version", "estado")) == [
        (2, "APROBADA"),
        (1, "REEMPLAZADA"),
    ]


def test_aprobar_un_borrador_viejo_falla(pry, cot):
    _visita_realizada(pry)
    _recursos_iguales(pry, cot)
    ActaService.generar(pry)
    RecursoService.crear(
        pry, {"tipo": "HERRAMIENTA", "descripcion": "Escalera", "cantidad_requerida": 1}
    )
    with pytest.raises(ValidationError) as e:
        ActaService.aprobar(pry)
    assert "acta_desactualizada" in str(e.value.detail)


def test_en_ejecucion_todo_es_solo_consulta(pry):
    Proyecto.objects.filter(pk=pry.pk).update(fase_actual="EJECUCION")
    pry.refresh_from_db()
    with pytest.raises(ValidationError):
        RecursoService.crear(pry, {"tipo": "MATERIAL", "descripcion": "x", "cantidad_requerida": 1})


# --------------------------------------------------------------- gate / API
def test_gate_a_ejecucion_exige_visita_y_acta_si_la_plantilla_lo_pide(api_admin, pry, cot):
    from apps.proyectos.services.plantilla_service import resolver, snapshot

    plantilla, reglas = resolver("INSTALACION")
    Proyecto.objects.filter(pk=pry.pk).update(
        plantilla_snapshot=snapshot(plantilla, reglas), responsable_operativo_id=3
    )
    from apps.proyectos.services.planeacion_service import ChecklistPlaneacionService

    ChecklistPlaneacionService.actualizar(
        pry,
        {
            "cantidad_personal": 2,
            "pila_verificada": "CUMPLIDO",
            "epp_completo": "CUMPLIDO",
            "ats_charla": "CUMPLIDO",
        },
    )
    r = api_admin.post(f"{PRY}{pry.uuid}/avanzar-fase/", {"fase": "EJECUCION"}, format="json")
    assert r.status_code == 400 and "preinstalacion_incompleta" in str(r.json()), r.content
    assert "diseno" in str(r.json()).lower()
    _visita_realizada(pry)
    _recursos_iguales(pry, cot)
    _diseno(pry, cot)
    ActaService.generar(pry)
    ActaService.aprobar(pry)
    r = api_admin.post(f"{PRY}{pry.uuid}/avanzar-fase/", {"fase": "EJECUCION"}, format="json")
    assert r.status_code == 200, r.content


def test_la_plantilla_puede_desactivar_el_gate(api_admin, pry):
    from apps.proyectos.services.plantilla_service import resolver, snapshot

    plantilla, reglas = resolver("INSTALACION")
    snap = snapshot(plantilla, reglas)
    snap["parametros"]["fases"]["planeacion_exige_visita_acta"] = False
    snap["parametros"]["fases"]["planeacion_exige_diseno"] = False
    Proyecto.objects.filter(pk=pry.pk).update(plantilla_snapshot=snap, responsable_operativo_id=3)
    from apps.proyectos.services.planeacion_service import ChecklistPlaneacionService

    ChecklistPlaneacionService.actualizar(
        pry,
        {
            "cantidad_personal": 2,
            "pila_verificada": "CUMPLIDO",
            "epp_completo": "CUMPLIDO",
            "ats_charla": "CUMPLIDO",
        },
    )
    r = api_admin.post(f"{PRY}{pry.uuid}/avanzar-fase/", {"fase": "EJECUCION"}, format="json")
    assert r.status_code == 200, r.content


def test_api_visita_recurso_diferencia_y_acta(api_admin, pry, cot):
    r = api_admin.post(
        f"{PRY}{pry.uuid}/visitas/",
        {"fecha_visita": "2026-12-01", "tecnico_nombre": "T", "hallazgos": "ok"},
        format="json",
    )
    assert r.status_code == 201, r.content
    vuuid = r.json()["visitas"][0]["uuid"]
    r = api_admin.post(
        f"{PRY}{pry.uuid}/visitas/{vuuid}/adjuntos/",
        {"archivo": SimpleUploadedFile("a.png", PNG), "zona": "Lobby"},
        format="multipart",
    )
    assert r.status_code == 201, r.content
    auuid = r.json()["visitas"][0]["adjuntos"][0]["uuid"]
    assert api_admin.get(f"{PRY}{pry.uuid}/visitas/{vuuid}/adjuntos/{auuid}/").status_code == 200
    assert api_admin.post(f"{PRY}{pry.uuid}/visitas/{vuuid}/realizar/").status_code == 200
    r = api_admin.post(
        f"{PRY}{pry.uuid}/recursos/",
        {"tipo": "MATERIAL", "descripcion": "Canaleta", "cantidad_requerida": "5"},
        format="json",
    )
    assert r.status_code == 201
    dif = next(d for d in r.json()["diferencias"] if d["tipo"] == "NUEVO")
    r = api_admin.post(
        f"{PRY}{pry.uuid}/diferencias/{dif['uuid']}/decidir/", {"estado": "APROBADA"}, format="json"
    )
    assert r.status_code in (400, 422)
    r = api_admin.post(
        f"{PRY}{pry.uuid}/diferencias/{dif['uuid']}/decidir/",
        {"estado": "APROBADA", "motivo": "Hace falta"},
        format="json",
    )
    assert r.status_code == 200
    assert api_admin.post(f"{PRY}{pry.uuid}/acta/generar/").status_code == 201
    r = api_admin.get(f"{PRY}{pry.uuid}/acta/pdf/")
    assert (
        r.status_code == 200
        and b"".join(r.streaming_content if r.streaming else [r.content])[:5] == b"%PDF-"
    )
    assert api_admin.get(f"{PRY}{pry.uuid}/planeacion-tecnica/").json()["acta"]["borrador"]


def test_visor_y_operador_solo_leen(api_visor, api_operador, pry):
    assert api_visor.get(f"{PRY}{pry.uuid}/planeacion-tecnica/").status_code == 200
    for cli in (api_visor, api_operador):
        assert cli.post(f"{PRY}{pry.uuid}/visitas/", {}, format="json").status_code == 403
        assert cli.post(f"{PRY}{pry.uuid}/acta/aprobar/").status_code == 403


def test_uuid_mal_formado_es_404(api_admin, pry):
    assert (
        api_admin.patch(f"{PRY}{pry.uuid}/recursos/{'z' * 36}/", {}, format="json").status_code
        == 404
    )


def test_eliminar_el_proyecto_borra_su_planeacion_tecnica(pry, cot):
    from apps.core.eliminacion import eliminar_en_cascada
    from apps.proyectos.models import VisitaTecnicaProyecto, ZonaInstalacionProyecto

    _visita_realizada(pry)
    _recursos_iguales(pry, cot)
    _diseno(pry, cot)
    ActaService.generar(pry)
    eliminar_en_cascada(pry)
    assert not Proyecto.objects.filter(pk=pry.pk).exists()
    assert not VisitaTecnicaProyecto.objects.exists() and not ActaPreinstalacion.objects.exists()
    assert not ZonaInstalacionProyecto.objects.exists()
    assert Cotizacion.objects.filter(pk=cot.pk).exists()  # la cotizacion se conserva


# ------------------------------------------------------------------- diseno (lote 2)
def test_diseno_valida_zona_punto_e_item_ajeno(pry, cot):
    with pytest.raises(ValidationError):
        DisenoService.guardar_zona(pry, {"nombre": " "})
    with pytest.raises(ValidationError):
        DisenoService.guardar_zona(pry, {"nombre": "A", "altura_trabajo_m": "-1"})
    z = DisenoService.guardar_zona(pry, {"nombre": "Piso 1", "ubicacion": "Torre A"})
    with pytest.raises(ValidationError):
        DisenoService.guardar_punto(pry, z, {"descripcion": "", "cantidad": 1})
    with pytest.raises(ValidationError):
        DisenoService.guardar_punto(pry, z, {"descripcion": "Cam", "cantidad": 0})
    servicio = cot.items.get(tipo_item="SERVICIO")
    with pytest.raises(ValidationError):  # un servicio no se ubica en el plano
        DisenoService.guardar_punto(
            pry,
            z,
            {"descripcion": "Cam", "cantidad": 1, "cotizacion_item_uuid": str(servicio.uuid)},
        )
    p = DisenoService.guardar_punto(pry, z, {"descripcion": "Cam", "cantidad": 2})
    assert p.cantidad == Decimal("2.00")


def test_diseno_bloqueos_sin_zonas_o_zonas_vacias(pry, cot):
    assert "Falta el diseno" in DisenoService.bloqueos(pry)[0]
    z = DisenoService.guardar_zona(pry, {"nombre": "Patio"})
    assert "sin puntos" in DisenoService.bloqueos(pry)[0]
    DisenoService.guardar_punto(pry, z, {"descripcion": "Camara", "cantidad": 1})
    assert DisenoService.bloqueos(pry) == []


def test_diseno_alerta_descuadres_con_lo_verificado_sin_bloquear(pry, cot):
    _recursos_iguales(pry, cot)  # verificado: 4 camaras, 300 m de cable
    z = DisenoService.guardar_zona(pry, {"nombre": "Lobby"})
    camara = cot.items.get(descripcion="Camara IP")
    DisenoService.guardar_punto(
        pry, z, {"descripcion": "Camara", "cantidad": "3", "cotizacion_item_uuid": str(camara.uuid)}
    )
    alertas = DisenoService.alertas(pry)
    assert any("3 ubicado" in a and "4 verificado" in a for a in alertas), alertas
    assert DisenoService.bloqueos(pry) == []  # solo informa
    DisenoService.guardar_punto(
        pry,
        z,
        {"descripcion": "Camara 4", "cantidad": "1", "cotizacion_item_uuid": str(camara.uuid)},
    )
    assert not any("Camara IP" in a for a in DisenoService.alertas(pry))


def test_el_diseno_entra_al_acta_y_su_cambio_la_desactualiza(pry, cot):
    _visita_realizada(pry)
    _recursos_iguales(pry, cot)
    z = _diseno(pry, cot)
    ActaService.generar(pry)
    acta = ActaService.aprobar(pry)
    assert acta.contenido["diseno"]["zonas"][0]["nombre"] == "Lobby"
    assert "Camara IP" in str(acta.contenido["diseno"])
    assert "110" not in str(acta.contenido["diseno"])  # sin precios
    DisenoService.guardar_zona(pry, {"observaciones": "cambio"}, z)
    assert ActaService.vigente(pry).contenido != ActaService.contenido_actual(pry)


def test_adjuntos_de_zona_validan_y_se_borran_con_la_zona(pry):
    z = DisenoService.guardar_zona(pry, {"nombre": "Fachada"})
    with pytest.raises(ValidationError):
        DisenoService.agregar_adjunto(pry, z, SimpleUploadedFile("x.exe", b"MZ"))
    a = DisenoService.agregar_adjunto(pry, z, SimpleUploadedFile("plano.png", PNG), "Plano piso 1")
    ruta = a.archivo.path
    import os

    assert os.path.exists(ruta)
    DisenoService.eliminar_zona(pry, z)
    assert not os.path.exists(ruta)


def test_api_diseno_crud_y_roles(api_admin, api_operador, api_visor, pry, cot):
    base = f"{PRY}{pry.uuid}/"
    r = api_admin.post(f"{base}zonas/", {"nombre": "Lobby", "altura_trabajo_m": "3"}, format="json")
    assert r.status_code == 201, r.content
    zu = r.json()["zonas"][0]["uuid"]
    assert api_operador.post(f"{base}zonas/", {"nombre": "X"}, format="json").status_code == 403
    assert api_visor.get(f"{base}planeacion-tecnica/").status_code == 200
    r = api_admin.post(
        f"{base}zonas/{zu}/puntos/", {"descripcion": "Camara", "cantidad": "2"}, format="json"
    )
    assert r.status_code == 201, r.content
    pu = r.json()["zonas"][0]["puntos"][0]["uuid"]
    r = api_admin.patch(f"{base}zonas/{zu}/puntos/{pu}/", {"cantidad": "5"}, format="json")
    assert r.json()["zonas"][0]["puntos"][0]["cantidad"] == "5.00"
    f = SimpleUploadedFile("plano.png", PNG, content_type="image/png")
    r = api_admin.post(
        f"{base}zonas/{zu}/adjuntos/", {"archivo": f, "descripcion": "Piso 1"}, format="multipart"
    )
    assert r.status_code == 201, r.content
    au = r.json()["zonas"][0]["adjuntos"][0]["uuid"]
    descarga = api_admin.get(f"{base}zonas/{zu}/adjuntos/{au}/")
    assert descarga.status_code == 200
    assert api_admin.delete(f"{base}zonas/{zu}/adjuntos/{au}/").status_code == 200
    assert api_admin.delete(f"{base}zonas/{zu}/puntos/{pu}/").status_code == 200
    assert api_admin.get(f"{base}zonas/no-es-uuid/").status_code in (404, 405)
    assert api_admin.delete(f"{base}zonas/{zu}/").status_code == 200
    assert api_admin.get(f"{base}planeacion-tecnica/").json()["zonas"] == []


def test_exigencias_y_en_ejecucion_el_diseno_es_solo_consulta(pry):
    assert PlaneacionTecnicaService.exigencias(pry) == {"visita_acta": False, "diseno": False}
    Proyecto.objects.filter(pk=pry.pk).update(fase_actual="EJECUCION")
    pry.refresh_from_db()
    with pytest.raises(ValidationError):
        DisenoService.guardar_zona(pry, {"nombre": "Z"})
