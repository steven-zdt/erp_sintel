"""POST /api/v1/empresas/desde-rut/ y la sincronizacion posterior (pasos en paralelo + alineacion de modulos)."""

import copy
from pathlib import Path

import pytest

from apps.empresa.models import Area, Empresa, Sede
from apps.empresa.services import sincronizacion
from tests.datos_privados import leer_json

URL = "/api/v1/empresas/desde-rut/"
POC = Path(__file__).resolve().parents[1] / "docs" / "rut_digest" / "poc_rut_sintel_2026.json"


@pytest.fixture
def rut():
    return leer_json(POC)


def _post(api, rut, **extra):
    return api.post(URL, {"datos": rut, **extra}, format="json")


def _estado(api, sync_id):
    return api.get(f"/api/v1/empresas/sincronizacion/{sync_id}/")


@pytest.mark.django_db
def test_crea_la_empresa_con_los_datos_del_rut(api_admin, rut):
    r = _post(api_admin, rut, sincronizar=False)
    assert r.status_code == 201, r.content
    cuerpo = r.json()
    assert cuerpo["creada"] is True and cuerpo["sincronizacion"] is None
    e = Empresa.get_solo()
    assert (e.nit, e.dv, e.razon_social) == ("901123299", "1", "SINTEL TECNOLOGY SAS")
    assert e.direccion == "CL 30 A SUR 68 D 20" and e.departamento == "Bogota D.C."
    assert e.codigo_postal == "057" and e.telefono == "3196561797"
    assert e.email == e.email_contacto == "facturacionsintelsas@gmail.com"
    assert (e.ciiu_principal, e.ciiu_secundario, e.otras_actividades_ciiu) == (
        "8020",
        "5820",
        "4321,4330",
    )
    # El RUT trae la responsabilidad 47 (Regimen Simple) y la 48 (IVA): regimen SIMPLE y responsable de IVA aparte.
    assert e.regimen_tributario == "SIMPLE" and e.responsable_iva is True and e.es_retenedor is True
    assert e.datos_rut["identificacion"]["nit"] == "901123299" and e.rut_verificado_en is not None


@pytest.mark.django_db
def test_si_ya_existe_responde_409_y_con_sobrescribir_actualiza(api_admin, rut, empresa):
    r = _post(api_admin, rut)
    assert r.status_code == 409 and r.json()["codigo"] == "empresa_existente"
    assert r.json()["nit"] == "900123456"
    assert Empresa.get_solo().razon_social == "Sintel Pruebas SAS"

    r = _post(api_admin, rut, sobrescribir=True, sincronizar=False)
    assert r.status_code == 200 and r.json()["creada"] is False
    e = Empresa.get_solo()
    assert (
        e.nit == "901123299" and e.owner_email == "owner@sintel.co"
    )  # no pisa lo que el RUT no trae
    assert Empresa.objects.count() == 1


@pytest.mark.django_db
def test_rut_invalido_da_422_y_ajustes_invalidos_tambien(api_admin, rut):
    malo = copy.deepcopy(rut)
    malo["identificacion"]["dv"] = 5
    r = _post(api_admin, malo)
    assert r.status_code == 422 and r.json()["codigo"] == "datos_invalidos"
    r = _post(api_admin, rut, ajustes={"nit": "1"})
    assert r.status_code == 422 and "ajustes" in str(r.json())
    r = _post(api_admin, rut, ajustes={"email": "no-es-correo"})
    assert r.status_code == 422
    assert not Empresa.objects.exists()


@pytest.mark.django_db
def test_los_ajustes_del_formulario_pisan_el_rut(api_admin, rut):
    ajustes = {"telefono": "6015550101", "ciiu_principal": "4321", "website": "https://sintel.co"}
    assert _post(api_admin, rut, ajustes=ajustes, sincronizar=False).status_code == 201
    e = Empresa.get_solo()
    assert (e.telefono, e.ciiu_principal, e.website) == ("6015550101", "4321", "https://sintel.co")


@pytest.mark.django_db
def test_solo_admin_carga_el_rut_de_la_empresa(api_operador, api_visor, rut):
    assert _post(api_operador, rut).status_code == 403
    assert _post(api_visor, rut).status_code == 403
    assert not Empresa.objects.exists()


@pytest.mark.django_db
def test_el_detalle_expone_el_rut_y_el_patch_no_lo_escribe(api_admin, rut):
    _post(api_admin, rut, sincronizar=False)
    mi = api_admin.get("/api/v1/empresas/mi-empresa/").json()
    assert (
        mi["datos_rut"]["identificacion"]["nit"] == "901123299" and mi["ciiu_principal"] == "8020"
    )
    r = api_admin.patch(
        "/api/v1/empresas/mi-empresa/",
        {"datos_rut": {}, "ciiu_secundario": "4330", "telefono_alterno": "6011112222"},
        format="json",
    )
    assert r.status_code == 200
    e = Empresa.get_solo()
    assert e.datos_rut["identificacion"]["nit"] == "901123299"  # solo desde-rut escribe el RUT
    assert (e.ciiu_secundario, e.telefono_alterno, e.ciiu_principal) == (
        "4330",
        "6011112222",
        "8020",
    )
    r = api_admin.patch("/api/v1/empresas/mi-empresa/", {"ciiu_principal": "12"}, format="json")
    assert r.status_code == 400 and "ciiu_principal" in str(r.json())


@pytest.mark.django_db
def test_sincronizacion_completa_y_alineada(api_admin, rut, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        r = _post(api_admin, rut)
    assert r.status_code == 201
    sync_id = r.json()["sincronizacion"]["id"]

    estado = _estado(api_admin, sync_id).json()
    assert estado["estado"] == sincronizacion.TERMINADA and estado["ok"] is True
    pasos = {p["clave"]: p for p in estado["pasos"]}
    assert list(pasos) == ["sede_principal", "contabilidad", "facturas", "alineacion"]
    assert all(p["estado"] in ("OK", "AVISO") for p in pasos.values()), pasos

    # Sede principal con la direccion y el telefono del RUT, y su area General.
    sede = Sede.objects.get()
    assert sede.direccion == "CL 30 A SUR 68 D 20" and sede.telefono == "3196561797"
    assert Area.objects.filter(sede=sede).exists()
    # Catalogos contables sembrados y periodos abiertos del anio.
    from apps.contabilidad.models import CuentaContable, PeriodoContable

    assert (
        CuentaContable.objects.exists()
        and PeriodoContable.objects.filter(estado="ABIERTO").exists()
    )
    # La alineacion nombra cada modulo y todos estan OK (Ventas: O-13 coincide con responsable de IVA).
    items = {i["modulo"]: i for i in pasos["alineacion"]["items"]}
    assert {"Identidad", "Facturas", "Compras", "Gastos", "Contabilidad"} <= set(items)
    assert all(i["estado"] == "OK" for i in items.values()), items
    assert pasos["alineacion"]["estado"] == "OK"


@pytest.mark.django_db
def test_la_alineacion_avisa_si_el_regimen_no_cuadra_con_la_responsabilidad(api_admin, rut):
    _post(api_admin, rut, ajustes={"regimen_tributario": "NO_RESP"}, sincronizar=False)
    estado = sincronizacion.iniciar(api_admin.handler._force_user.pk)
    sincronizacion.ejecutar(estado["id"], paralelo=False)
    final = _estado(api_admin, estado["id"]).json()
    alineacion = next(p for p in final["pasos"] if p["clave"] == "alineacion")
    ventas = next(i for i in alineacion["items"] if i["modulo"].startswith("Ventas"))
    assert ventas["estado"] == "AVISO" and alineacion["estado"] == "AVISO"
    assert final["ok"] is True  # un hallazgo no es un fallo de la sincronizacion


@pytest.mark.django_db
def test_un_paso_que_falla_no_frena_a_los_demas(api_admin, rut, monkeypatch):
    _post(api_admin, rut, sincronizar=False)

    def roto():
        raise RuntimeError("catalogo roto")

    monkeypatch.setitem(sincronizacion._FUNCIONES, "contabilidad", roto)
    estado = sincronizacion.iniciar(api_admin.handler._force_user.pk)
    sincronizacion.ejecutar(estado["id"], paralelo=False)
    final = _estado(api_admin, estado["id"]).json()
    pasos = {p["clave"]: p for p in final["pasos"]}
    assert (
        pasos["contabilidad"]["estado"] == "ERROR"
        and "catalogo roto" in pasos["contabilidad"]["detalle"]
    )
    assert pasos["sede_principal"]["estado"] == "OK" and pasos["alineacion"]["estado"] in (
        "OK",
        "AVISO",
    )
    assert final["ok"] is False and final["estado"] == sincronizacion.TERMINADA


@pytest.mark.django_db
def test_la_sincronizacion_solo_la_ve_quien_la_inicio(api_admin, api_operador, rut):
    _post(api_admin, rut, sincronizar=False)
    estado = sincronizacion.iniciar(api_admin.handler._force_user.pk)
    assert _estado(api_admin, estado["id"]).status_code == 200
    assert _estado(api_operador, estado["id"]).status_code == 404
    assert _estado(api_admin, "00000000-0000-0000-0000-000000000000").status_code == 404


@pytest.mark.django_db(transaction=True)
def test_los_pasos_corren_en_hilos_distintos(api_admin, rut):
    """Con paralelo real cada paso corre en su propio hilo (y conexion) y el resultado es el mismo."""
    import threading

    _post(api_admin, rut, sincronizar=False)
    hilos = set()
    originales = dict(sincronizacion._FUNCIONES)

    def espia(clave):
        def paso():
            hilos.add(threading.current_thread().name)
            return originales[clave]()

        return paso

    for clave in ("sede_principal", "contabilidad", "facturas"):
        sincronizacion._FUNCIONES[clave] = espia(clave)
    try:
        estado = sincronizacion.iniciar(api_admin.handler._force_user.pk)
        final = sincronizacion.ejecutar(estado["id"], paralelo=True)
    finally:
        sincronizacion._FUNCIONES.update(originales)
    assert len({h for h in hilos if h.startswith("empresa-sync")}) == 3
    assert final["ok"] is True and Sede.objects.count() == 1


@pytest.mark.django_db
def test_el_digest_devuelve_la_sugerencia_para_la_empresa(api_admin, rut, monkeypatch):
    from django.core.files.uploadedfile import SimpleUploadedFile

    from services.rut_digest import trabajos
    from services.rut_digest.contracts import EstadoDigest, ResultadoRut

    monkeypatch.setattr(
        trabajos, "digest_ruta", lambda ruta: ResultadoRut(rut, EstadoDigest.REQUIERE_REVISION)
    )
    pdf = SimpleUploadedFile("rut.pdf", b"%PDF-1.7 x", content_type="application/pdf")
    r = api_admin.post(
        "/api/v1/documentos/rut/digest/?modo=sync", {"archivo": pdf}, format="multipart"
    )
    sug = r.json()["sugerencia_empresa"]
    assert sug["empresa"]["nit"] == "901123299" and sug["empresa"]["dv"] == "1"
    assert sug["empresa"]["regimen_tributario"] == "SIMPLE" and sug["ciiu_principal"] == "8020"


@pytest.mark.django_db
def test_el_alta_manual_y_el_cambio_de_nit_tambien_sincronizan(
    api_admin, django_capture_on_commit_callbacks
):
    """No solo el RUT: crear la empresa o cambiarle el NIT por el formulario alinea los modulos igual."""
    with django_capture_on_commit_callbacks(execute=True):
        r = api_admin.patch(
            "/api/v1/empresas/mi-empresa/",
            {"razon_social": "Manual SAS", "nit": "900123456", "dv": "7", "telefono": "6010000000"},
            format="json",
        )
    assert r.status_code == 201 and r.json()["sincronizacion"]["id"]
    final = _estado(api_admin, r.json()["sincronizacion"]["id"]).json()
    assert final["estado"] == sincronizacion.TERMINADA and final["ok"] is True
    assert Sede.objects.get().telefono == "6010000000"

    # Un cambio que no toca el NIT no relanza la sincronizacion.
    r = api_admin.patch("/api/v1/empresas/mi-empresa/", {"telefono": "6011111111"}, format="json")
    assert r.status_code == 200 and "sincronizacion" not in r.json()
    # Cambiar el NIT si.
    with django_capture_on_commit_callbacks(execute=True):
        r = api_admin.patch(
            "/api/v1/empresas/mi-empresa/", {"nit": "901234567", "dv": "0"}, format="json"
        )
    assert r.status_code == 200 and r.json()["sincronizacion"]["id"]


@pytest.mark.django_db
def test_la_empresa_guarda_toda_la_identificacion_del_rut(api_admin, rut):
    """Cada dato que extrae el RUT tiene su campo propio (y su casilla en el formulario)."""
    assert _post(api_admin, rut, sincronizar=False).status_code == 201
    e = Empresa.get_solo()
    assert (e.tipo_persona, e.pais, e.codigo_municipio) == ("JURIDICA", "Colombia", "001")
    assert (
        e.direccion_seccional == "Impuestos de Bogota" and e.numero_formulario_rut == "14122759146"
    )
    assert str(e.fecha_inicio_actividad) == "2018-06-01"
    assert e.responsabilidades_rut == "07,09,14,42,47,48,52,55"
    assert e.representante_legal_nombre == "Christian Steven Dominguez Torres"
    assert (
        e.representante_legal_tipo_documento == "CC"
        and str(e.representante_legal_desde) == "2025-06-11"
    )
    detalle = api_admin.get("/api/v1/empresas/mi-empresa/").json()
    assert detalle["responsabilidades_rut"] == "07,09,14,42,47,48,52,55" and detalle["sigla"] == ""


@pytest.mark.django_db
def test_fechas_vacias_y_ajustes_del_representante(api_admin, rut):
    ajustes = {
        "representante_legal_documento": "12345678",
        "representante_legal_desde": "",
        "sigla": "SINTEL",
        "nombre_comercial": "Sintel",
    }
    assert _post(api_admin, rut, ajustes=ajustes, sincronizar=False).status_code == 201
    e = Empresa.get_solo()
    assert e.representante_legal_documento == "12345678" and e.representante_legal_desde is None
    assert (e.sigla, e.nombre_comercial) == ("SINTEL", "Sintel")


@pytest.mark.django_db
def test_validaciones_de_los_campos_nuevos_en_el_formulario_manual(api_admin, empresa):
    for campo, valor in (
        ("responsabilidades_rut", "07,4x"),
        ("tipo_persona", "OTRA"),
        ("fecha_inicio_actividad", "no-es-fecha"),
    ):
        r = api_admin.patch("/api/v1/empresas/mi-empresa/", {campo: valor}, format="json")
        assert r.status_code == 400 and campo in str(r.json()), (campo, r.content)
    r = api_admin.patch(
        "/api/v1/empresas/mi-empresa/",
        {"responsabilidades_rut": "07; 48,48", "sigla": "SPR", "pais": "Colombia"},
        format="json",
    )
    assert r.status_code == 200 and r.json()["responsabilidades_rut"] == "07,48"


@pytest.mark.django_db
def test_post_y_put_tambien_sincronizan_como_mi_empresa(
    api_admin, django_capture_on_commit_callbacks
):
    """Auditoria empresa #1: la alineacion de modulos no depende del endpoint que se use."""
    cuerpo = {"razon_social": "Via POST SAS", "nit": "900123456", "dv": "7"}
    with django_capture_on_commit_callbacks(execute=True):
        r = api_admin.post("/api/v1/empresas/", cuerpo, format="json")
    assert r.status_code == 201 and r.json()["sincronizacion"]["id"]
    assert _estado(api_admin, r.json()["sincronizacion"]["id"]).json()["ok"] is True
    assert Sede.objects.exists()

    empresa_id = Empresa.get_solo().id
    r = api_admin.put(
        f"/api/v1/empresas/{empresa_id}/", {**cuerpo, "telefono": "6010000000"}, format="json"
    )
    assert r.status_code == 200 and "sincronizacion" not in r.json()  # mismo NIT: no se relanza
    with django_capture_on_commit_callbacks(execute=True):
        r = api_admin.patch(
            f"/api/v1/empresas/{empresa_id}/", {"nit": "901234567", "dv": "0"}, format="json"
        )
    assert r.status_code == 200 and r.json()["sincronizacion"]["id"]


@pytest.mark.django_db
def test_decision_el_visor_puede_ver_el_rut_y_el_representante(api_admin, api_visor, rut):
    """Decision del usuario (auditoria empresa #4, 2026-10-24): todo rol autenticado ve el RUT de la empresa y los
    datos de su representante legal. Si cambia la politica, cambiar este test junto con el serializer."""
    _post(api_admin, rut, ajustes={"representante_legal_documento": "12345678"}, sincronizar=False)
    mi = api_visor.get("/api/v1/empresas/mi-empresa/")
    assert mi.status_code == 200
    assert mi.json()["representante_legal_nombre"] == "Christian Steven Dominguez Torres"
    assert mi.json()["representante_legal_documento"] == "12345678"
    assert mi.json()["datos_rut"]["identificacion"]["nit"] == "901123299"
    assert "owner_email" not in mi.json()  # lo unico que sigue oculto: el correo del propietario


@pytest.mark.django_db
def test_regimen_unico_con_cliente_y_proveedor_y_ventas_usa_la_responsabilidad_de_iva(
    api_admin, rut
):
    """Decision del usuario (auditoria empresa #3): ORDINARIO/SIMPLE/NO_RESP; el nivel tributario del emisor sale de IVA."""
    from apps.clientes.models import Cliente
    from apps.empresa.choices.regimen import get_regimen_choices
    from apps.proveedores.models import Proveedor
    from apps.ventas.services.business_service import VentaBusinessService

    valores = {v for v, _ in get_regimen_choices()}
    assert valores == {v for v, _ in Cliente.REGIMEN} == {v for v, _ in Proveedor.REGIMEN}

    r = api_admin.patch(
        "/api/v1/empresas/mi-empresa/",
        {"razon_social": "X SAS", "nit": "900123456", "dv": "7", "regimen_tributario": "COMUN"},
        format="json",
    )
    assert r.status_code == 400 and "regimen_tributario" in str(
        r.json()
    )  # vocabulario historico ya no vale

    nivel = VentaBusinessService._tax_level_code_emisor
    assert (
        nivel("SIMPLE", True)[0] == "O-13"
    )  # SIMPLE + responsable de IVA (el caso real de SINTEL)
    assert nivel("ORDINARIO", False)[0] == "R-99-PN"
    assert (
        nivel("SIMPLIFICADO")[0] == "R-99-PN" and nivel("COMUN")[0] == "O-13"
    )  # lectura historica sin dato


@pytest.mark.django_db
def test_catalogo_de_responsabilidades_coincide_con_el_del_rut():
    from apps.empresa.choices.responsabilidad_rut import get_responsabilidad_rut_choices
    from services.rut_digest.catalogos import RESPONSABILIDADES

    assert dict(get_responsabilidad_rut_choices()) == RESPONSABILIDADES
    assert (
        RESPONSABILIDADES["47"].startswith("Regimen Simple")
        and "Facturador" in RESPONSABILIDADES["52"]
    )
