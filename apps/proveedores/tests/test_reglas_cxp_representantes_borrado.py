"""
Regresiones de la pasada de flujos de Proveedores:

- PRV-01: `representante` que no es objeto daba 500 al crear un proveedor.
- PRV-02: marcar es_principal=False al unico principal dejaba al proveedor sin principal.
- PRV-03: una CxP aceptaba valor_total <= 0, y `valor_pagado` se fijaba por PATCH/POST sin pasar
  por registrar-abono; el valor no se cambia con pagos registrados.
- PRV-04: `cuentas-pagar/dt/` con draw/start/length/order/search mal formados daba 500.
- PRV-05: borrar un proveedor borra su historial; desde 2026-11-30 es lo decidido, con vista
  previa de lo que se va a borrar.
"""

import datetime as dt
from decimal import Decimal

import pytest

from apps.proveedores.models import CuentasPagar, Proveedor, Representante

PRV = "/api/v1/proveedores/"
REP = PRV + "representantes/"
CXP = PRV + "cuentas-pagar/"


@pytest.fixture
def proveedor(db):
    p = Proveedor.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900555666",
        razon_social="Prov SAS",
    )
    Representante.objects.create(
        proveedor=p, numero_documento="1", nombre_completo="Rep Uno", es_principal=True
    )
    return p


def _cxp(proveedor, **extra):
    hoy = dt.date.today()
    datos = {
        "proveedor": proveedor,
        "numero_factura": "FC-1",
        "fecha_emision": hoy,
        "fecha_vencimiento": hoy + dt.timedelta(days=30),
        "valor_total": Decimal("1000"),
    }
    datos.update(extra)
    return CuentasPagar.objects.create(**datos)


@pytest.mark.django_db
class TestCreacion:
    @pytest.mark.parametrize("representante", [["x"], "x", 5])
    def test_representante_no_objeto_es_400(self, api_admin, representante):
        resp = api_admin.post(
            PRV,
            {
                "tipo_persona": "JURIDICA",
                "tipo_documento": "NIT",
                "numero_documento": "900777888",
                "razon_social": "X SAS",
                "representante": representante,
            },
            format="json",
        )
        assert resp.status_code == 400, resp.content
        assert not Proveedor.objects.filter(numero_documento="900777888").exists()


@pytest.mark.django_db
class TestRepresentantes:
    def test_no_se_deja_al_proveedor_sin_principal(self, api_admin, proveedor):
        rep = Representante.objects.get(proveedor=proveedor)
        resp = api_admin.patch(f"{REP}{rep.uuid}/", {"es_principal": False}, format="json")
        assert resp.status_code == 400, resp.content
        rep.refresh_from_db()
        assert rep.es_principal is True

    def test_con_otro_principal_si_se_puede_quitar(self, api_admin, proveedor):
        otro = Representante.objects.create(
            proveedor=proveedor, numero_documento="2", nombre_completo="Rep Dos", es_principal=False
        )
        rep = Representante.objects.get(proveedor=proveedor, numero_documento="1")
        # marcar al otro degrada al primero: siempre queda exactamente uno
        assert (
            api_admin.patch(f"{REP}{otro.uuid}/", {"es_principal": True}, format="json").status_code
            == 200
        )
        assert Representante.objects.filter(proveedor=proveedor, es_principal=True).count() == 1
        rep.refresh_from_db()
        assert rep.es_principal is False


@pytest.mark.django_db
class TestCuentasPagar:
    def _alta(self, api, proveedor, **extra):
        hoy = dt.date.today()
        cuerpo = {
            "proveedor_uuid": str(proveedor.uuid),
            "numero_factura": "FC-9",
            "fecha_emision": str(hoy),
            "fecha_vencimiento": str(hoy + dt.timedelta(days=30)),
            "valor_total": "1000",
        }
        cuerpo.update(extra)
        return api.post(CXP, cuerpo, format="json")

    @pytest.mark.parametrize("valor", ["0", "-5"])
    def test_valor_total_no_positivo(self, api_admin, proveedor, valor):
        resp = self._alta(api_admin, proveedor, valor_total=valor)
        assert resp.status_code == 400, resp.content
        assert not CuentasPagar.objects.exists()

    def test_valor_pagado_en_el_alta_se_ignora(self, api_admin, proveedor):
        resp = self._alta(api_admin, proveedor, valor_pagado="1000")
        assert resp.status_code == 201, resp.content
        cxp = CuentasPagar.objects.get()
        assert cxp.valor_pagado == 0
        assert cxp.estado_pago == "SIN_PAGO"

    def test_patch_valor_pagado_no_evade_los_abonos(self, api_admin, proveedor):
        cxp = _cxp(proveedor)
        api_admin.patch(f"{CXP}{cxp.uuid}/", {"valor_pagado": "1000"}, format="json")
        cxp.refresh_from_db()
        assert cxp.valor_pagado == 0
        assert cxp.estado_pago == "SIN_PAGO"

    def test_valor_total_no_cambia_con_pagos(self, api_admin, proveedor):
        cxp = _cxp(proveedor)
        assert (
            api_admin.post(
                f"{CXP}{cxp.uuid}/registrar-abono/", {"monto": "300"}, format="json"
            ).status_code
            == 200
        )
        resp = api_admin.patch(f"{CXP}{cxp.uuid}/", {"valor_total": "1"}, format="json")
        assert resp.status_code == 400, resp.content
        cxp.refresh_from_db()
        assert cxp.valor_total == Decimal("1000")

    def test_valor_total_si_cambia_sin_pagos(self, api_admin, proveedor):
        cxp = _cxp(proveedor)
        resp = api_admin.patch(f"{CXP}{cxp.uuid}/", {"valor_total": "1500"}, format="json")
        assert resp.status_code == 200, resp.content
        cxp.refresh_from_db()
        assert cxp.saldo == Decimal("1500")

    @pytest.mark.parametrize(
        "cuerpo",
        [
            {"draw": "x", "start": 0, "length": 10},
            {"draw": 1, "start": "x", "length": 10},
            {"draw": 1, "start": 0, "length": "x"},
            {"draw": 1, "start": 0, "length": 10, "order": "x"},
            {"draw": 1, "start": 0, "length": 10, "order": [{"column": "x"}]},
            {"draw": 1, "start": 0, "length": 10, "search": "x"},
        ],
    )
    def test_dt_con_cuerpo_mal_formado(self, api_admin, proveedor, cuerpo):
        _cxp(proveedor)
        resp = api_admin.post(CXP + "dt/", cuerpo, format="json")
        assert resp.status_code == 200, resp.content


@pytest.mark.django_db
class TestBorradoProveedor:
    def test_borrar_el_proveedor_borra_sus_cuentas_por_pagar(self, api_admin, proveedor):
        cxp = _cxp(proveedor)
        previa = api_admin.get(f"{PRV}{proveedor.uuid}/vista-previa-eliminacion/")
        assert previa.status_code == 200, previa.content
        assert "proveedores.CuentasPagar" in [r["modelo"] for r in previa.json()["registros"]]
        assert CuentasPagar.objects.filter(pk=cxp.pk).exists()  # la vista previa no borra

        resp = api_admin.delete(f"{PRV}{proveedor.uuid}/")
        assert resp.status_code == 200, resp.content
        assert not CuentasPagar.objects.filter(pk=cxp.pk).exists()
        assert not Proveedor.objects.filter(pk=proveedor.pk).exists()

    def test_solo_un_admin_borra_un_proveedor(self, api_operador, api_visor, proveedor):
        for api in (api_operador, api_visor):
            assert api.delete(f"{PRV}{proveedor.uuid}/").status_code == 403
        assert Proveedor.objects.filter(pk=proveedor.pk).exists()
