"""
Plantillas de gobernanza de factura: una vigente por naturaleza (venta / compra) mas la general, con
lo que se exige al registrar el pago, las fechas de pago admitidas, la anulacion y el efecto de una
nota credito total. Cada factura guarda una copia de las reglas con las que se cargo.
"""

import copy
import datetime

import pytest
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.core.eliminacion import eliminar_en_cascada
from apps.facturas.choices.ambito_plantilla import AMBITOS_PLANTILLA_FACTURA
from apps.facturas.models import Factura, NotaCredito, PlantillaFactura
from apps.facturas.services.business_service import FacturaBusinessService
from apps.facturas.services.crud_service import FacturaCRUDService
from apps.facturas.services.plantilla_parametros import (
    ReglasFactura,
    parametros_defecto,
    validar_parametros,
)
from apps.facturas.services.plantilla_service import (
    PlantillaFacturaService,
    resolver,
    snapshot,
)

FACTURAS = "/api/v1/facturas/"
PLANTILLAS = "/api/v1/facturas/plantillas/"
EMISION = timezone.make_aware(datetime.datetime(2026, 3, 10, 9, 0))


def _parametros(ambito, **cambios):
    base = PlantillaFactura.objects.get(ambito=ambito, activa=True).parametros
    p = copy.deepcopy(ReglasFactura(base).datos)  # completa las secciones que la siembra no trae
    for seccion, valores in cambios.items():
        p[seccion].update(valores)
    return p


def _nueva_plantilla(ambito, **cambios):
    """Plantilla propia ya vigente para el ambito (reemplaza a la sembrada)."""
    plantilla = PlantillaFacturaService.crear(
        nombre=f"Prueba {ambito}", ambito=ambito, parametros=_parametros(ambito, **cambios)
    )
    return PlantillaFacturaService.activar(plantilla)


def _datos(numero, naturaleza="VENTA", **extra):
    return {
        "numero": numero,
        "consecutivo": 0,
        "fecha_emision": EMISION,
        "emisor_nit": "901123299",
        "emisor_razon_social": "SINTEL",
        "receptor_nit": "900000000",
        "receptor_razon_social": "Cliente",
        "naturaleza": naturaleza,
        "estado": Factura.Estado.ACEPTADA,
        "subtotal": 100,
        "impuestos": 19,
        "total": 119,
        **extra,
    }


def _factura(numero="GOB-1", naturaleza="VENTA", **extra):
    """Factura cargada por el camino real (con plantilla y copia)."""
    return FacturaCRUDService.crear(_datos(numero, naturaleza, **extra))


def _url(factura):
    return f"{FACTURAS}{factura.uuid}/"


# ── Esquema, siembra y valores por defecto ─────────────────────────────────────────────────────


@pytest.mark.django_db
def test_siembra_una_plantilla_vigente_por_ambito():
    ambitos = set(PlantillaFactura.objects.filter(activa=True).values_list("ambito", flat=True))
    assert ambitos == {c for c, _ in AMBITOS_PLANTILLA_FACTURA}


def test_defecto_es_el_comportamiento_previo():
    d = parametros_defecto()
    assert d["pago"]["exige_fecha_pago"] is True
    assert d["pago"]["admite_fecha_futura"] is False
    assert d["pago"]["admite_antes_de_emision"] is False
    assert d["anulacion"]["nota_total_anula"] is True
    assert d["anulacion"]["no_anular_si_pagada"] is False


def test_validar_parametros_rechaza_lo_invalido():
    for malo in (
        {"inventada": {"x": 1}},
        {"pago": {"no_existe": True}},
        {"pago": {"exige_sede": "si"}},
        {"pago": {"plazo_maximo_dias": -1}},
        {"pago": {"plazo_maximo_dias": 99999}},
        {"anulacion": {"nota_total_anula": 1}},
    ):
        with pytest.raises(ValidationError):
            validar_parametros(malo)
    assert validar_parametros(None) == parametros_defecto()
    assert ReglasFactura({"pago": {"plazo_maximo_dias": 5}}).dec("pago", "plazo_maximo_dias") == 5


# ── Resolucion, versionado y copia ─────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resolver_prefiere_la_de_la_naturaleza_y_cae_a_la_general():
    plantilla, _ = resolver("COMPRA")
    assert plantilla.ambito == "COMPRA"
    PlantillaFactura.objects.filter(ambito="COMPRA").delete()
    plantilla, _ = resolver("COMPRA")
    assert plantilla.ambito == "GENERAL"
    PlantillaFactura.objects.all().delete()
    plantilla, reglas = resolver("COMPRA")
    assert plantilla is None and reglas.datos == parametros_defecto()
    assert snapshot(plantilla, reglas)["uuid"] is None


@pytest.mark.django_db
def test_duplicar_activar_y_eliminar():
    base = PlantillaFactura.objects.get(ambito="VENTA", activa=True)
    copia = PlantillaFacturaService.duplicar(base)
    assert copia.version == base.version + 1 and not copia.activa
    PlantillaFacturaService.activar(copia)
    base.refresh_from_db()
    assert copia.activa and not base.activa
    eliminar_en_cascada(base)
    eliminar_en_cascada(copia)  # la vigente tambien se borra (con aviso)
    assert not PlantillaFactura.objects.filter(pk__in=[base.pk, copia.pk]).exists()


@pytest.mark.django_db
def test_la_factura_nace_con_la_plantilla_de_su_naturaleza_y_su_copia():
    plantilla = _nueva_plantilla("VENTA", pago={"exige_sede": True})
    venta = _factura("GOB-V", "VENTA")
    compra = _factura("GOB-C", "COMPRA")
    assert venta.plantilla_id == plantilla.id
    assert compra.plantilla.ambito == "COMPRA"
    assert venta.plantilla_snapshot["parametros"]["pago"]["exige_sede"] is True

    # Editar la plantilla no cambia lo ya cargado
    PlantillaFacturaService.actualizar(
        plantilla, {"parametros": _parametros("VENTA", pago={"exige_sede": False})}
    )
    venta.refresh_from_db()
    assert venta.plantilla_snapshot["parametros"]["pago"]["exige_sede"] is True


# ── Registro del pago ──────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_sin_copia_rigen_las_reglas_de_siempre(api_admin):
    """Una factura anterior a las plantillas se gestiona como siempre."""
    f = _factura("GOB-OLD", "COMPRA")
    Factura.objects.filter(pk=f.pk).update(plantilla=None, plantilla_snapshot=None)
    manana = (timezone.localdate() + datetime.timedelta(days=1)).isoformat()
    casos = {
        "pagada sin fecha": {"estado_pago": "PAGADA"},
        "fecha futura": {"estado_pago": "PAGADA", "fecha_pago": manana},
        "antes de la emision": {"estado_pago": "PAGADA", "fecha_pago": "2026-03-01"},
    }
    for nombre, cuerpo in casos.items():
        r = api_admin.patch(_url(f), cuerpo, format="json")
        assert r.status_code == 400, (nombre, r.content)
        assert "fecha_pago" in str(r.json()), (nombre, r.content)
    r = api_admin.patch(
        _url(f), {"estado_pago": "PAGADA", "fecha_pago": "2026-03-20"}, format="json"
    )
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_la_plantilla_puede_admitir_fechas_futuras_y_sin_fecha(api_admin):
    _nueva_plantilla(
        "COMPRA",
        pago={
            "exige_fecha_pago": False,
            "admite_fecha_futura": True,
            "admite_antes_de_emision": True,
        },
    )
    f = _factura("GOB-LAX", "COMPRA")
    manana = (timezone.localdate() + datetime.timedelta(days=1)).isoformat()
    for cuerpo in (
        {"estado_pago": "PAGADA"},
        {"estado_pago": "PAGADA", "fecha_pago": manana},
        {"estado_pago": "PAGADA", "fecha_pago": "2026-03-01"},
    ):
        r = api_admin.patch(_url(f), cuerpo, format="json")
        assert r.status_code == 200, (cuerpo, r.content)


@pytest.mark.django_db
def test_plazo_maximo_de_pago(api_admin):
    _nueva_plantilla("COMPRA", pago={"plazo_maximo_dias": 30})
    f = _factura("GOB-PLZ", "COMPRA")
    r = api_admin.patch(
        _url(f), {"estado_pago": "PAGADA", "fecha_pago": "2026-05-01"}, format="json"
    )
    assert r.status_code == 400 and "plazo" in str(r.json()), r.content
    r = api_admin.patch(
        _url(f), {"estado_pago": "PAGADA", "fecha_pago": "2026-03-25"}, format="json"
    )
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_requisitos_del_pago_y_solo_lo_enviado(api_admin):
    _nueva_plantilla(
        "COMPRA",
        pago={"exige_sede": True, "exige_forma_pago": True, "exige_categoria_definida": True},
    )
    f = _factura("GOB-REQ", "COMPRA", categoria="MIXTO")
    r = api_admin.patch(
        _url(f), {"estado_pago": "PAGADA", "fecha_pago": "2026-03-20"}, format="json"
    )
    assert r.status_code == 400, r.content
    detalle = str(r.json())
    assert "sede" in detalle and "forma_pago" in detalle and "categoria" in detalle

    # Editar otro dato no choca con lo que la factura nunca cumplio
    r = api_admin.patch(_url(f), {"fecha_vencimiento": "2026-04-10"}, format="json")
    assert r.status_code == 200, r.content


@pytest.mark.django_db
def test_requisitos_del_pago_se_cumplen(api_admin, tenant1):
    from apps.empresa.models import Sede

    sede = Sede.objects.create(nombre="Principal GOB")
    _nueva_plantilla("COMPRA", pago={"exige_sede": True, "exige_forma_pago": True})
    f = _factura("GOB-OK", "COMPRA", forma_pago="Contado")
    r = api_admin.patch(
        _url(f),
        {"estado_pago": "PAGADA", "fecha_pago": "2026-03-20", "sede": str(sede.uuid)},
        format="json",
    )
    assert r.status_code == 200, r.content


# ── Anulacion y notas credito ──────────────────────────────────────────────────────────────────


def _nota_total(factura):
    return NotaCredito.objects.create(
        factura=factura,
        numero=f"NC-{factura.numero}",
        fecha_emision=EMISION,
        subtotal=100,
        impuestos=19,
        total=119,
    )


@pytest.mark.django_db
def test_nota_credito_total_anula_por_defecto():
    f = _factura("GOB-NC1")
    assert FacturaBusinessService.anular_factura_si_la_nota_cubre_el_total(_nota_total(f))
    f.refresh_from_db()
    assert f.estado == Factura.Estado.ANULADA


@pytest.mark.django_db
def test_nota_credito_total_no_anula_si_la_plantilla_lo_apaga():
    _nueva_plantilla("COMPRA", anulacion={"nota_total_anula": False})
    f = _factura("GOB-NC2", "COMPRA")
    assert not FacturaBusinessService.anular_factura_si_la_nota_cubre_el_total(_nota_total(f))
    f.refresh_from_db()
    assert f.estado == Factura.Estado.ACEPTADA


@pytest.mark.django_db
def test_no_anular_una_factura_pagada(api_admin):
    _nueva_plantilla("VENTA", anulacion={"no_anular_si_pagada": True})
    f = _factura("GOB-ANU", estado_pago="PAGADA", fecha_pago="2026-03-20")
    r = api_admin.post(f"{_url(f)}cambiar-estado/", {"estado": "ANULADA"}, format="json")
    assert r.status_code == 400 and "plantilla_no_permite_anular" in str(r.json()), r.content
    g = _factura("GOB-ANU2")  # sin pago: se anula
    r = api_admin.post(f"{_url(g)}cambiar-estado/", {"estado": "ANULADA"}, format="json")
    assert r.status_code == 200, r.content


# ── API ────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_detalle_expone_plantilla_y_copia(api_admin):
    f = _factura("GOB-DET")
    r = api_admin.get(_url(f))
    assert r.status_code == 200, r.content
    cuerpo = r.json()
    assert cuerpo["plantilla"] == str(f.plantilla.uuid)
    assert cuerpo["plantilla_snapshot"]["ambito"] == "VENTA"


@pytest.mark.django_db
def test_api_crud_permisos_y_aplicable(api_admin, api_operador, api_visor):
    cuerpo = {
        "nombre": "API compra",
        "ambito": "COMPRA",
        "parametros": {"pago": {"exige_sede": True}},
    }
    assert api_operador.post(PLANTILLAS, cuerpo, format="json").status_code == 403
    assert api_visor.get(PLANTILLAS).status_code == 200

    r = api_admin.post(PLANTILLAS, cuerpo, format="json")
    assert r.status_code == 201, r.content
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{PLANTILLAS}{uuid}/", {"descripcion": "motivo"}, format="json")
    assert r.status_code == 200 and r.json()["descripcion"] == "motivo", r.content
    assert api_admin.post(f"{PLANTILLAS}{uuid}/activar/", {}, format="json").status_code == 200

    r = api_operador.get(PLANTILLAS + "aplicable/", {"tipo": "COMPRA"})
    assert r.status_code == 200
    assert r.json()["parametros"]["pago"]["exige_sede"] is True
    r = api_operador.get(PLANTILLAS + "esquema/")
    assert r.status_code == 200 and r.json()["esquema"]


# ── Reconocimiento del documento al cargarlo ───────────────────────────────────────────────────

NIT_TERCERO = "800987654"


def _dto(empresa, tipo_ubl="Invoice", numero="CARGA-1", emisor=None, receptor=None, **extra):
    """DTO minimo de un documento UBL ya parseado."""
    return {
        "document_type": tipo_ubl,
        "numero": numero,
        "fecha_emision": "2026-03-10T09:00:00-05:00",
        "emisor": {"nit": emisor or empresa.nit, "razon_social": "Emisor"},
        "receptor": {"nit": receptor or NIT_TERCERO, "razon_social": "Receptor"},
        "totales": {"subtotal": 100, "impuestos": 19, "total": 119, "moneda": "COP"},
        "identificadores": {"cufe": f"CUFE-{numero}-" + "x" * 20},
        **extra,
    }


def _cargar(dto, **kw):
    return FacturaBusinessService.guardar_desde_dto(dto, **kw)


@pytest.mark.django_db
def test_siembra_incluye_notas_credito_y_debito():
    ambitos = set(PlantillaFactura.objects.filter(activa=True).values_list("ambito", flat=True))
    assert {"NOTA_CREDITO", "NOTA_DEBITO"} <= ambitos


@pytest.mark.django_db
def test_la_carga_identifica_venta_compra_y_sin_identificar(empresa):
    res, st = _cargar(_dto(empresa, numero="ID-V"))
    assert st in (200, 201), res
    venta = Factura.objects.get(numero="ID-V")
    assert venta.naturaleza == "VENTA"
    assert venta.plantilla_snapshot["identificado_como"] == "VENTA"
    assert venta.plantilla.ambito == "VENTA"

    res, st = _cargar(_dto(empresa, numero="ID-C", emisor=NIT_TERCERO, receptor=empresa.nit))
    assert st in (200, 201), res
    compra = Factura.objects.get(numero="ID-C")
    assert compra.naturaleza == "COMPRA"
    assert compra.plantilla.ambito == "COMPRA"

    # ni emisor ni receptor son la empresa: solo entra si el usuario lo acepta, sin naturaleza
    ajena = _dto(empresa, numero="ID-A", emisor=NIT_TERCERO, receptor="800111222")
    with pytest.raises(DjangoValidationError):
        _cargar(ajena)
    res, st = _cargar(ajena, aceptar_ajena=True)
    assert st in (200, 201), res
    rev = Factura.objects.get(numero="ID-A")
    assert rev.naturaleza is None
    assert rev.plantilla_snapshot["identificado_como"] == "GENERAL"


@pytest.mark.django_db
def test_la_nota_debito_se_reconoce_y_usa_su_plantilla(empresa):
    res, st = _cargar(_dto(empresa, "DebitNote", "ID-ND"))
    assert st in (200, 201), res
    nd = Factura.objects.get(numero="ID-ND")
    assert nd.tipo == "ND"
    assert nd.plantilla.ambito == "NOTA_DEBITO"
    assert nd.plantilla_snapshot["identificado_como"] == "NOTA_DEBITO"


@pytest.mark.django_db
def test_la_nota_credito_se_reconoce_y_exige_su_factura_original(empresa):
    _cargar(_dto(empresa, numero="ORIG-1"))
    original = Factura.objects.get(numero="ORIG-1")
    sin_original = _dto(empresa, "CreditNote", "ID-NC0")
    res, st = _cargar(sin_original)
    assert st == 422 and res["error"] == "missing_invoice"

    nc = _dto(empresa, "CreditNote", "ID-NC1", referencia={"numero": "ORIG-1"})
    res, st = _cargar(nc)
    assert st in (200, 201), res
    fila = Factura.objects.get(numero="ID-NC1")
    assert fila.tipo == "NC" and fila.plantilla.ambito == "NOTA_CREDITO"
    assert NotaCredito.objects.filter(factura=original).exists()


@pytest.mark.django_db
def test_la_plantilla_del_tipo_manda_en_la_carga(empresa):
    _nueva_plantilla("NOTA_DEBITO", identificacion={"exige_factura_original": True})
    res, st = _cargar(_dto(empresa, "DebitNote", "ND-SIN"))
    assert st == 422 and res["error"] == "plantilla_exige_requisitos", res
    assert not Factura.objects.filter(numero="ND-SIN").exists()

    _cargar(_dto(empresa, numero="ND-ORIG"))
    res, st = _cargar(_dto(empresa, "DebitNote", "ND-CON", referencia={"numero": "ND-ORIG"}))
    assert st in (200, 201), res

    # La plantilla de venta no exige lo mismo: la nota debito no arrastra reglas de otro tipo
    _nueva_plantilla("VENTA", identificacion={"exige_cufe": True})
    sin_cufe = _dto(empresa, numero="V-SIN-CUFE")
    sin_cufe["identificadores"] = {}
    res, st = _cargar(sin_cufe)
    assert st == 422 and "cufe" in str(res["detalle"]), res


@pytest.mark.django_db
def test_la_plantilla_puede_admitir_documentos_ajenos(empresa):
    _nueva_plantilla("GENERAL", identificacion={"admite_documento_ajeno": True})
    res, st = _cargar(_dto(empresa, numero="AJ-1", emisor=NIT_TERCERO, receptor="800111222"))
    assert st in (200, 201), res
    assert Factura.objects.get(numero="AJ-1").naturaleza is None
