"""Clasificacion masiva por CSV: solo actualiza el tipo de suministro de proveedores existentes, con vista
previa; una fila sin marcas no cambia nada."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.proveedores.models import Proveedor

pytestmark = pytest.mark.django_db

URL = "/api/v1/proveedores/clasificacion-suministro/"
ENCABEZADO = (
    "Tipo Documento;Numero Documento;Razon Social;Materiales;Equipos;Mano de obra;Otros / viáticos"
)


def _proveedor(documento, **extra):
    return Proveedor.objects.create(
        tipo_documento="NIT", numero_documento=documento, razon_social=f"P {documento}", **extra
    )


def _subir(api, filas, aplicar=False, codificacion="utf-8-sig", encabezado=ENCABEZADO):
    contenido = "\r\n".join([encabezado, *filas]).encode(codificacion)
    return api.post(
        URL,
        {"file": SimpleUploadedFile("c.csv", contenido), "aplicar": "true" if aplicar else "false"},
        format="multipart",
    )


def test_el_archivo_descargado_trae_las_marcas_actuales_y_subirlo_igual_no_cambia_nada(api_admin):
    _proveedor("900800001", tipos_suministro=["EQUIPOS"])
    _proveedor("900800002")
    r = api_admin.get(URL)
    assert r.status_code == 200
    lineas = r.content.decode("utf-8-sig").strip().splitlines()
    assert lineas[0] == ENCABEZADO
    assert "NIT;900800001;P 900800001;;X;;" in lineas

    r = _subir(api_admin, lineas[1:], aplicar=True)
    assert r.status_code == 200, r.content
    assert (r.data["cambios"], r.data["sin_cambios"], r.data["sin_marcas"]) == ([], 1, 1)


def test_vista_previa_no_escribe_y_aplicar_si(api_admin):
    uno = _proveedor("900800003", tipos_suministro=["OTROS"])
    dos = _proveedor("900800004", tipos_suministro=["EQUIPOS"])
    filas = [
        "NIT;900.800.003;P;x;;SI;",
        "NIT;900800004;P;;;;",
        "NIT;111;No existe;X;;;",
        "NIT;900800004;P;quizas;;;",
    ]
    r = _subir(api_admin, filas)
    assert r.status_code == 200, r.content
    assert [c["despues"] for c in r.data["cambios"]] == [["MATERIALES", "MANO_OBRA"]]
    assert [e["fila"] for e in r.data["errores"]] == [4, 5]
    uno.refresh_from_db()
    assert uno.tipos_suministro == ["OTROS"]

    assert _subir(api_admin, filas, aplicar=True).data["aplicado"] is True
    uno.refresh_from_db()
    dos.refresh_from_db()
    assert uno.tipos_suministro == ["MATERIALES", "MANO_OBRA"]
    assert dos.tipos_suministro == ["EQUIPOS"]  # sin marcas: no se borra
    assert Proveedor.objects.count() == 2  # nunca crea


def test_acepta_excel_en_cp1252_con_comas_y_rechaza_otro_formato(api_admin):
    p = _proveedor("900800005")
    r = _subir(
        api_admin,
        ["NIT,900800005,Compañía,,X,,"],
        aplicar=True,
        codificacion="cp1252",
        encabezado=ENCABEZADO.replace(";", ","),
    )
    assert r.status_code == 200, r.content
    p.refresh_from_db()
    assert p.tipos_suministro == ["EQUIPOS"]
    assert _subir(api_admin, ["a;b"], encabezado="x;y").status_code == 400


def test_solo_admin_puede_cargar(api_operador, api_visor):
    for api in (api_operador, api_visor):
        assert _subir(api, [], aplicar=True).status_code == 403


def test_la_importacion_de_altas_lee_el_tipo_y_rechaza_el_desconocido(api_admin):
    filas = (
        "Tipo Documento,Numero Documento,Razon Social,Tipos Suministro",
        "NIT,900810001,Uno,Mano de obra | equipos",
        "NIT,900810002,Dos,",
        "NIT,900810003,Tres,Papeleria",
    )
    csv = chr(10).join(filas)
    base = "/api/v1/proveedores/import/"
    r = api_admin.post(
        f"{base}preview/",
        {"file": SimpleUploadedFile("a.csv", csv.encode("utf-8"))},
        format="multipart",
    )
    assert r.status_code in (200, 201), r.content
    lote = {"batch_uuid": r.data["uuid"]}
    r = api_admin.post(f"{base}validate/", lote, format="json")
    assert (r.data["rows_valid"], r.data["rows_invalid"]) == (2, 1), r.content
    assert api_admin.post(f"{base}commit/", lote, format="json").status_code == 200
    guardados = dict(Proveedor.objects.values_list("razon_social", "tipos_suministro"))
    assert guardados == {"Uno": ["EQUIPOS", "MANO_OBRA"], "Dos": []}

    exportado = api_admin.get("/api/v1/proveedores/exportar/").content.decode("utf-8")
    assert "Tipos Suministro" in exportado.splitlines()[0]
    assert "Equipos | Mano de obra" in exportado
