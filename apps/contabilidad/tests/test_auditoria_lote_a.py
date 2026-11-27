"""
Auditoria contable 2026-11-27, lote A:

- CTB-02: el admin de Django consulta el libro, no lo modifica.
- CTB-04: un asiento nace y se aprueba dentro de un periodo definido, y queda vinculado a el.
- CTB-13: la nota credito de compra separa el IVA (esquema 01) de los otros impuestos, como la factura.
- CTB-15: el filtro de cuentas por modulo incluye las cuentas de IVA que usan las reglas.
"""

import datetime as dt
from decimal import Decimal

import pytest
from django.contrib import admin
from django.test import RequestFactory
from django.utils import timezone

from apps.contabilidad.integracion.extractores.facturas import ExtractorFacturas
from apps.contabilidad.models import (
    AsientoContable,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)
from apps.contabilidad.services.selectors import APP_ORIGEN_PREFIJOS
from apps.facturas.models import Factura, NotaCredito

ASIENTOS = "/api/v1/contabilidad/asientos-contables/"
D = Decimal


@pytest.fixture
def cuentas(db):
    return (
        CuentaContable.objects.create(codigo="110505", nombre="Caja", tipo="ACTIVO", nivel=6),
        CuentaContable.objects.create(codigo="413505", nombre="Ingresos", tipo="INGRESO", nivel=6),
    )


@pytest.fixture
def periodo(db):
    return PeriodoContable.objects.create(
        periodo="2098-01",
        fecha_inicio=dt.date(2098, 1, 1),
        fecha_fin=dt.date(2098, 1, 31),
        estado="ABIERTO",
    )


def _payload(cuentas, fecha="2098-01-10", **extra):
    return {
        "fecha": fecha,
        "descripcion": "lote A",
        "movimientos": [
            {"cuenta_id": cuentas[0].id, "debe": "100", "haber": "0"},
            {"cuenta_id": cuentas[1].id, "debe": "0", "haber": "100"},
        ],
        **extra,
    }


def _asiento_orm(cuentas, fecha=dt.date(2098, 1, 10), estado="BORRADOR", numero="LA-1"):
    asiento = AsientoContable.objects.create(
        numero=numero, fecha=fecha, descripcion="lote A", estado=estado
    )
    for orden, (cuenta, debe, haber) in enumerate(
        ((cuentas[0], 100, 0), (cuentas[1], 0, 100)), start=1
    ):
        MovimientoContable.objects.create(
            asiento=asiento,
            cuenta=cuenta,
            cuenta_codigo=cuenta.codigo,
            debe=D(debe),
            haber=D(haber),
            orden=orden,
        )
    return asiento


# ── CTB-04 ───────────────────────────────────────────────────────────────────
@pytest.mark.django_db
class TestPeriodoObligatorio:
    def test_crear_sin_periodo_definido_se_rechaza(self, api_admin, cuentas):
        resp = api_admin.post(ASIENTOS, _payload(cuentas), format="json")

        assert resp.status_code == 422, resp.content
        assert "periodo contable" in str(resp.content, "utf-8")
        assert not AsientoContable.objects.exists()

    def test_crear_sin_fecha_se_rechaza(self, api_admin, cuentas, periodo):
        payload = _payload(cuentas)
        del payload["fecha"]

        resp = api_admin.post(ASIENTOS, payload, format="json")

        assert resp.status_code == 422, resp.content
        assert not AsientoContable.objects.exists()

    def test_crear_vincula_el_periodo_de_la_fecha(self, api_admin, cuentas, periodo):
        otro = PeriodoContable.objects.create(
            periodo="2098-02",
            fecha_inicio=dt.date(2098, 2, 1),
            fecha_fin=dt.date(2098, 2, 28),
            estado="ABIERTO",
        )

        # Lo que mande el cliente como periodo no cuenta: manda la fecha
        resp = api_admin.post(
            ASIENTOS, _payload(cuentas, periodo_contable_id=otro.id), format="json"
        )

        assert resp.status_code == 201, resp.content
        assert AsientoContable.objects.get().periodo_contable_id == periodo.id

    def test_cambiar_fecha_a_un_mes_sin_periodo_se_rechaza(self, api_admin, cuentas, periodo):
        asiento = _asiento_orm(cuentas)

        resp = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"fecha": "2098-03-01"}, format="json")

        assert resp.status_code == 422, resp.content
        asiento.refresh_from_db()
        assert asiento.fecha == dt.date(2098, 1, 10)

    def test_cambiar_fecha_mueve_el_periodo(self, api_admin, cuentas, periodo):
        febrero = PeriodoContable.objects.create(
            periodo="2098-02",
            fecha_inicio=dt.date(2098, 2, 1),
            fecha_fin=dt.date(2098, 2, 28),
            estado="ABIERTO",
        )
        asiento = _asiento_orm(cuentas)

        resp = api_admin.patch(f"{ASIENTOS}{asiento.uuid}/", {"fecha": "2098-02-03"}, format="json")

        assert resp.status_code == 200, resp.content
        asiento.refresh_from_db()
        assert asiento.periodo_contable_id == febrero.id

    def test_aprobar_sin_periodo_definido_se_rechaza(self, api_admin, cuentas):
        asiento = _asiento_orm(cuentas)

        resp = api_admin.post(f"{ASIENTOS}{asiento.uuid}/aprobar/", {}, format="json")

        assert resp.status_code == 422, resp.content
        asiento.refresh_from_db()
        assert asiento.estado == "BORRADOR"

    def test_aprobar_vincula_el_periodo_que_faltaba(self, api_admin, cuentas, periodo):
        asiento = _asiento_orm(cuentas)

        resp = api_admin.post(f"{ASIENTOS}{asiento.uuid}/aprobar/", {}, format="json")

        assert resp.status_code == 200, resp.content
        asiento.refresh_from_db()
        assert asiento.estado == "APROBADO"
        assert asiento.periodo_contable_id == periodo.id
        assert asiento.fecha_aprobacion is not None

    def test_patch_como_formulario(self, api_admin, cuentas, periodo):
        # request.data llega inmutable en un formulario: el servicio no puede escribir sobre el
        asiento = _asiento_orm(cuentas)

        resp = api_admin.patch(
            f"{ASIENTOS}{asiento.uuid}/", {"descripcion": "editado"}, format="multipart"
        )

        assert resp.status_code == 200, resp.content
        asiento.refresh_from_db()
        assert asiento.descripcion == "editado"
        assert asiento.periodo_contable_id == periodo.id


# ── CTB-02 ───────────────────────────────────────────────────────────────────
@pytest.mark.django_db
class TestAdminSoloLectura:
    @pytest.fixture
    def superusuario(self, client, django_user_model):
        usuario = django_user_model.objects.create_superuser(
            "admin_ctb", "admin_ctb@example.com", "clave-de-prueba"
        )
        client.force_login(usuario)
        return usuario

    @pytest.mark.parametrize("modelo", [AsientoContable, MovimientoContable])
    def test_ni_agrega_ni_cambia_ni_borra(self, superusuario, modelo):
        peticion = RequestFactory().get("/admin/")
        peticion.user = superusuario
        ma = admin.site._registry[modelo]

        assert not ma.has_add_permission(peticion)
        assert not ma.has_change_permission(peticion)
        assert not ma.has_delete_permission(peticion)
        assert ma.has_view_permission(peticion)
        assert "delete_selected" not in ma.get_actions(peticion)

    def test_se_consulta_pero_no_se_escribe(self, client, superusuario, cuentas):
        asiento = _asiento_orm(cuentas, estado="APROBADO")
        base = "/admin/contabilidad/asientocontable/"

        assert client.get(base).status_code == 200
        assert client.get(f"{base}{asiento.pk}/change/").status_code == 200
        assert client.get(f"{base}add/").status_code == 403
        assert client.get(f"{base}{asiento.pk}/delete/").status_code == 403
        assert client.post(f"{base}{asiento.pk}/change/", {"numero": "OTRO"}).status_code == 403
        movimiento = asiento.movimientos.first()
        assert (
            client.get(
                f"/admin/contabilidad/movimientocontable/{movimiento.pk}/change/"
            ).status_code
            == 200
        )
        asiento.refresh_from_db()
        assert asiento.numero == "LA-1"

    def test_el_formulario_de_cuenta_abre(self, client, superusuario, cuentas):
        url = f"/admin/contabilidad/cuentacontable/{cuentas[0].pk}/change/"

        assert client.get(url).status_code == 200


# ── CTB-13 ───────────────────────────────────────────────────────────────────
def _xml_nota(esquemas: dict[str, str]) -> str:
    subtotales = "".join(
        f"<cac:TaxTotal><cbc:TaxAmount>{monto}</cbc:TaxAmount><cac:TaxSubtotal>"
        f"<cbc:TaxAmount>{monto}</cbc:TaxAmount><cac:TaxCategory><cac:TaxScheme>"
        f"<cbc:ID>{esquema}</cbc:ID></cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>"
        for esquema, monto in esquemas.items()
    )
    return (
        '<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2" '
        'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        f"{subtotales}</CreditNote>"
    )


@pytest.mark.django_db
class TestNotaCreditoDeCompra:
    def _nota(self, xml):
        factura = Factura.objects.create(
            numero="LA-FC1",
            prefijo="LA",
            consecutivo=1,
            tipo="FE",
            estado="ACEPTADA",
            naturaleza="COMPRA",
            fecha_emision=timezone.now(),
            emisor_nit="900555001",
            emisor_razon_social="Proveedor",
            receptor_nit="800555001",
            receptor_razon_social="Empresa",
            subtotal=D("1000"),
            impuestos=D("230"),
            total=D("1230"),
        )
        nota = NotaCredito.objects.create(
            factura=factura,
            numero="LA-NC1",
            cude="c" * 40,
            fecha_emision=timezone.now(),
            subtotal=D("100"),
            impuestos=D("23"),
            total=D("123"),
            xml_content=xml,
        )
        dto = ExtractorFacturas()._mapear_nota_a_dto(nota, {})
        return {(ln.concepto, ln.lado): ln.monto for ln in dto.lineas}

    def test_el_inc_es_menor_valor_del_gasto(self):
        lineas = self._nota(_xml_nota({"01": "19.00", "04": "4.00"}))

        assert lineas[("IVA_DESCONTABLE", "HABER")] == D("19.00")
        assert lineas[("DEVOLUCION_COMPRA", "HABER")] == D("104.00")
        assert lineas[("PASIVO_COMPRA_GASTO", "DEBE")] == D("123")

    def test_sin_iva_en_el_xml_no_hay_linea_de_iva(self):
        lineas = self._nota(_xml_nota({"04": "23.00"}))

        assert ("IVA_DESCONTABLE", "HABER") not in lineas
        assert lineas[("DEVOLUCION_COMPRA", "HABER")] == D("123.00")

    @pytest.mark.parametrize("xml", ["", "<no-es-ubl/>"])
    def test_sin_xml_legible_manda_la_cabecera(self, xml):
        lineas = self._nota(xml)

        assert lineas[("IVA_DESCONTABLE", "HABER")] == D("23")
        assert lineas[("DEVOLUCION_COMPRA", "HABER")] == D("100")


# ── CTB-15 ───────────────────────────────────────────────────────────────────
def test_prefijos_incluyen_las_cuentas_de_iva_en_uso():
    assert {"240801", "240802"} <= set(APP_ORIGEN_PREFIJOS["facturas"])
    assert "240802" in APP_ORIGEN_PREFIJOS["gastos"]
