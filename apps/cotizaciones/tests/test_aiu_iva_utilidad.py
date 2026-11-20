"""
Modalidad AIU de la cotizacion (decision del usuario 2026-11-18): cada item lleva su IVA, A/I/U se
calculan sobre la suma de los items con IVA y el IVA (19 %) va solo sobre la utilidad. Se gobierna
con la plantilla «Cotizacion con AIU»; las demas son las normales.
"""

from decimal import Decimal

import pytest

from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
from apps.cotizaciones.models import Cotizacion, PlantillaCotizacion
from apps.cotizaciones.services import CotizacionService
from apps.cotizaciones.services.pdf_export_service import CotizacionPDFExportService
from apps.cotizaciones.services.plantilla_service import PlantillaCotizacionService, resolver
from apps.cotizaciones.services.totales import calcular_resumen, valor_con_iva

COTIZACIONES = "/api/v1/cotizaciones/"


@pytest.fixture
def perfil(db):
    return ConfiguracionCotizacion.objects.create(
        nombre_configuracion="Perfil AIU", dias_validez=15
    )


def _cuerpo(perfil, **extra):
    return {
        "configuracion": str(perfil.uuid),
        "tipo_cotizacion": "MIXTO",
        "tercero_nombre": "Tercero AIU",
        "iva_porcentaje": "19",
        "items": [
            {
                "tipo_item": "PRODUCTO",
                "descripcion": "Camara",
                "cantidad": "1",
                "costo_unitario": "600000",
                "porcentaje_utilidad": "0",
            },
            {
                "tipo_item": "SERVICIO",
                "descripcion": "Instalacion",
                "cantidad": "2",
                "costo_unitario": "200000",
                "porcentaje_utilidad": "0",
            },
        ],
        **extra,
    }


AIU_EJEMPLO = {
    "aplica_aiu": True,
    "porcentaje_aiu_admin": "10",
    "porcentaje_aiu_imprevistos": "5",
    "porcentaje_aiu_utilidad": "5",
}


# ── Formula ───────────────────────────────────────────────────────────────────────────────────


def test_ejemplo_acordado_con_el_usuario():
    r = calcular_resumen({"PRODUCTO": Decimal("1000000")}, 19, True, 10, 5, 5)
    assert r["base"] == Decimal("1190000.00")
    assert (r["admin"], r["imprevistos"], r["utilidad"]) == (
        Decimal("119000.00"),
        Decimal("59500.00"),
        Decimal("59500.00"),
    )
    assert r["iva"] == Decimal("11305.00")  # 19 % solo sobre la utilidad
    assert r["total"] == Decimal("1439305.00")


def test_modo_normal_no_cambia():
    r = calcular_resumen({"PRODUCTO": Decimal("1000000")}, 19, False, 10, 5, 5)
    assert r["iva"] == Decimal("190000.00") and r["total"] == Decimal("1190000.00")
    assert r["admin"] == r["utilidad"] == 0  # sin la modalidad, los % AIU no cuentan


def test_participacion_por_rubro_con_iva():
    r = calcular_resumen({"PRODUCTO": Decimal("600000"), "SERVICIO": Decimal("400000")}, 19, True)
    assert r["rubros"]["PRODUCTO"]["valor"] == Decimal("714000.00")
    assert r["rubros"]["SERVICIO"]["valor"] == Decimal("476000.00")
    assert r["rubros"]["PRODUCTO"]["pct"] == Decimal("60.0")
    assert valor_con_iva(Decimal("400000"), 19) == Decimal("476000.00")


def test_iva_cero_con_aiu():
    r = calcular_resumen({"PRODUCTO": Decimal("1000000")}, 0, True, 10, 0, 10)
    assert r["iva"] == 0 and r["total"] == Decimal("1200000.00")


# ── Plantilla AIU ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_siembra_la_plantilla_aiu_y_el_resolver_la_toma():
    aiu = PlantillaCotizacion.objects.get(ambito="AIU", activa=True)
    assert aiu.nombre == "Cotización con AIU"
    assert resolver("MIXTO", aplica_aiu=True)[0] == aiu
    assert resolver("MIXTO")[0].ambito == "MIXTO"  # la normal
    aiu.delete()
    assert resolver("MIXTO", aplica_aiu=True)[0].ambito == "MIXTO"  # respaldo: la del tipo


@pytest.mark.django_db
def test_siembra_idempotente():
    from importlib import import_module

    from django.apps import apps as django_apps

    migracion = import_module("apps.cotizaciones.migrations.0005_cotizacion_aplica_aiu")
    migracion.sembrar(django_apps, None)
    migracion.sembrar(django_apps, None)
    assert PlantillaCotizacion.objects.filter(ambito="AIU").count() == 1


# ── API: crear, editar, PDF ───────────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_crear_con_aiu_vincula_la_plantilla_y_calcula(api_admin, perfil, empresa):
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, **AIU_EJEMPLO), format="json")
    assert r.status_code == 201, r.content
    cot = r.json()
    assert cot["aplica_aiu"] is True
    assert cot["plantilla_snapshot"]["ambito"] == "AIU"
    assert Decimal(cot["total_con_impuestos"]) == Decimal("1439305.00")

    contexto = CotizacionPDFExportService.preparar_contexto(
        Cotizacion.objects.get(uuid=cot["uuid"])
    )
    assert contexto["total_neto"] == Decimal("1439305.00")
    assert contexto["base_aiu"] == Decimal("1190000.00") and contexto["iva_valor"] == Decimal(
        "11305.00"
    )
    # Una sola columna de valores, con el IVA incluido (el IVA del item no se muestra)
    item = contexto["capitulos"][0]["items"][0]
    assert item.total_mostrado == Decimal("714000.00")
    assert item.unitario_mostrado == Decimal("714000.00")
    assert contexto["capitulos"][0]["subtotal_mostrado"] == Decimal("714000.00")

    # Por defecto la utilidad no aparece: una linea AIU y el IVA sobre la utilidad
    from django.template.loader import render_to_string

    html = render_to_string("cotizaciones/pdf/formato_profesional.html", contexto)
    assert "Total + IVA" not in html
    assert "Utilidad (" not in html and "AIU (20%)" in html
    assert "sobre la utilidad" in html
    assert contexto["valor_aiu_total"] == Decimal("238000.00")

    # Opcional: el desglose A / I / U
    cot_obj = Cotizacion.objects.get(uuid=cot["uuid"])
    cot_obj.aiu_mostrar_desglose = True
    cot_obj.save(update_fields=["aiu_mostrar_desglose"])
    html = render_to_string(
        "cotizaciones/pdf/formato_profesional.html",
        CotizacionPDFExportService.preparar_contexto(cot_obj),
    )
    assert "Utilidad (5%)" in html and "Administración (10%)" in html


@pytest.mark.django_db
def test_desglose_se_guarda_por_api(api_admin, perfil):
    r = api_admin.post(
        COTIZACIONES, _cuerpo(perfil, **AIU_EJEMPLO, aiu_mostrar_desglose=True), format="json"
    )
    assert r.status_code == 201, r.content
    assert r.json()["aiu_mostrar_desglose"] is True
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", {"aiu_mostrar_desglose": False}, format="json")
    assert r.status_code == 200 and r.json()["aiu_mostrar_desglose"] is False


@pytest.mark.django_db
def test_switch_apagado_ignora_los_porcentajes(api_admin, perfil):
    r = api_admin.post(
        COTIZACIONES, _cuerpo(perfil, **{**AIU_EJEMPLO, "aplica_aiu": False}), format="json"
    )
    assert r.status_code == 201, r.content
    assert r.json()["aplica_aiu"] is False
    assert Decimal(r.json()["total_con_impuestos"]) == Decimal("1190000.00")
    assert r.json()["plantilla_snapshot"]["ambito"] == "MIXTO"


@pytest.mark.django_db
def test_cliente_api_previo_sin_marca_deduce_la_modalidad(api_admin, perfil):
    cuerpo = _cuerpo(perfil, **{k: v for k, v in AIU_EJEMPLO.items() if k != "aplica_aiu"})
    r = api_admin.post(COTIZACIONES, cuerpo, format="json")
    assert r.status_code == 201, r.content
    assert r.json()["aplica_aiu"] is True
    assert r.json()["plantilla_snapshot"]["ambito"] == "MIXTO"  # sin la marca, la de siempre


@pytest.mark.django_db
def test_cambiar_la_modalidad_revincula_la_plantilla(api_admin, perfil):
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil), format="json")
    uuid = r.json()["uuid"]
    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", AIU_EJEMPLO, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["plantilla_snapshot"]["ambito"] == "AIU"
    assert Decimal(r.json()["total_con_impuestos"]) == Decimal("1439305.00")

    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", {"aplica_aiu": False}, format="json")
    assert r.status_code == 200, r.content
    assert r.json()["plantilla_snapshot"]["ambito"] == "MIXTO"
    assert Decimal(r.json()["total_con_impuestos"]) == Decimal("1190000.00")

    # Un PATCH que no toca el AIU conserva la modalidad
    r = api_admin.patch(f"{COTIZACIONES}{uuid}/", {"dias_totales": 3}, format="json")
    assert r.json()["aplica_aiu"] is False


@pytest.mark.django_db
def test_tope_de_la_plantilla_aiu(api_admin, perfil):
    base = PlantillaCotizacion.objects.get(ambito="AIU", activa=True)
    parametros = {
        **base.parametros,
        "impuestos": {**base.parametros["impuestos"], "aiu_maximo_pct": 15},
    }
    nueva = PlantillaCotizacionService.crear(nombre="AIU tope", ambito="AIU", parametros=parametros)
    PlantillaCotizacionService.activar(nueva)
    r = api_admin.post(COTIZACIONES, _cuerpo(perfil, **AIU_EJEMPLO), format="json")
    assert r.status_code in (400, 422) and "AIU" in str(r.json()), r.content
    # La misma cotizacion sin AIU no choca con el tope (otra plantilla)
    r = api_admin.post(
        COTIZACIONES, _cuerpo(perfil, **{**AIU_EJEMPLO, "aplica_aiu": False}), format="json"
    )
    assert r.status_code == 201, r.content


@pytest.mark.django_db
def test_calcular_totales_usa_la_formula_unica(perfil):
    cot = CotizacionService.crear_preforma(
        {
            "configuracion": perfil,
            "tercero_nombre": "X",
            "aplica_aiu": True,
            "porcentaje_aiu_admin": 10,
            "porcentaje_aiu_imprevistos": 5,
            "porcentaje_aiu_utilidad": 5,
            "items": [
                {
                    "tipo_item": "MATERIAL",
                    "cantidad": 1,
                    "costo_unitario": 1000000,
                    "porcentaje_utilidad": 0,
                }
            ],
        }
    )
    assert cot.total_con_impuestos == Decimal("1439305.00")
    assert CotizacionService.calcular_totales(cot.id)["total_con_impuestos"] == Decimal(
        "1439305.00"
    )


@pytest.mark.django_db
def test_migracion_marca_las_que_traian_aiu(perfil):
    from importlib import import_module

    from django.apps import apps as django_apps

    con = Cotizacion.objects.create(
        configuracion=perfil,
        numero_cotizacion="M1",
        fecha_vencimiento="2026-12-31",
        porcentaje_aiu_utilidad=5,
    )
    sin = Cotizacion.objects.create(
        configuracion=perfil, numero_cotizacion="M2", fecha_vencimiento="2026-12-31"
    )
    import_module("apps.cotizaciones.migrations.0005_cotizacion_aplica_aiu").marcar_aiu(
        django_apps, None
    )
    con.refresh_from_db()
    sin.refresh_from_db()
    assert con.aplica_aiu is True and sin.aplica_aiu is False
