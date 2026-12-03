"""
Regresiones de la pasada de flujos de Clientes:

- CLI-02: un id de contacto basura en `contactos` anidados daba 500; un correo invalido se aceptaba.
- CLI-03: un cliente tiene un solo contacto principal.
- CLI-04: editar contactos no deja a una persona juridica sin representante legal activo (eliminarlo si,
  con aviso: decision 2026-11-30).
- CLI-05: `gestor-offcanvas/?cliente_id=zz` daba 500.
- CLI-06: editar una obligacion no puede dejar el vencimiento antes de la emision.
- CLI-07 (reemplazada 2026-11-30): borrar un cliente borra su cartera, anunciandolo antes.
"""

import datetime as dt

import pytest

from apps.clientes.models import Cartera, Cliente, ContactoCliente

CLI = "/api/v1/clientes/"
CON = CLI + "contactos/"
CAR = CLI + "cartera/"


@pytest.fixture
def juridica(db):
    c = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900111222",
        razon_social="Empresa SAS",
        regimen_tributario="ORDINARIO",
    )
    ContactoCliente.objects.create(
        cliente=c,
        nombre_completo="Rep",
        email="rep@x.test",
        es_representante_legal=True,
        is_principal=True,
    )
    return c


@pytest.mark.django_db
class TestContactosAnidados:
    def _crear(self, api, contactos):
        return api.post(
            CLI,
            {
                "tipo_persona": "JURIDICA",
                "tipo_documento": "NIT",
                "numero_documento": "900333444",
                "razon_social": "Otra SAS",
                "regimen_tributario": "ORDINARIO",
                "contactos": contactos,
            },
            format="json",
        )

    def test_id_de_contacto_basura_es_400(self, api_admin):
        resp = self._crear(
            api_admin,
            [
                {
                    "id": "abc",
                    "nombre_completo": "A",
                    "email": "a@x.test",
                    "es_representante_legal": True,
                }
            ],
        )
        assert resp.status_code == 400, resp.content
        assert not Cliente.objects.filter(numero_documento="900333444").exists()

    def test_correo_invalido_es_400(self, api_admin):
        resp = self._crear(
            api_admin,
            [{"nombre_completo": "A", "email": "no-es-correo", "es_representante_legal": True}],
        )
        assert resp.status_code == 400, resp.content
        assert not Cliente.objects.filter(numero_documento="900333444").exists()


@pytest.mark.django_db
class TestContactos:
    def test_un_solo_principal(self, api_admin, juridica):
        resp = api_admin.post(
            CON,
            {
                "cliente": juridica.id,
                "nombre_completo": "Otro",
                "email": "otro@x.test",
                "is_principal": True,
            },
            format="json",
        )
        assert resp.status_code == 201, resp.content
        principales = ContactoCliente.objects.filter(cliente=juridica, is_principal=True)
        assert principales.count() == 1
        assert principales.first().email == "otro@x.test"

    def test_ultimo_representante_no_se_desactiva(self, api_admin, juridica):
        rep = ContactoCliente.objects.get(cliente=juridica)
        for cambio in ({"activo": False}, {"es_representante_legal": False}):
            resp = api_admin.patch(f"{CON}{rep.uuid}/", cambio, format="json")
            assert resp.status_code == 400, resp.content
        assert ContactoCliente.objects.filter(pk=rep.pk, activo=True, es_representante_legal=True)

    def test_ultimo_representante_se_elimina_con_aviso(self, api_admin, juridica):
        rep = ContactoCliente.objects.get(cliente=juridica)
        resp = api_admin.delete(f"{CON}{rep.uuid}/")
        assert resp.status_code == 200, resp.content
        assert any("representante legal" in a for a in resp.json()["avisos"])
        assert not ContactoCliente.objects.filter(pk=rep.pk).exists()

    def test_con_otro_representante_si_se_puede_quitar(self, api_admin, juridica):
        ContactoCliente.objects.create(
            cliente=juridica,
            nombre_completo="Rep2",
            email="rep2@x.test",
            es_representante_legal=True,
        )
        rep = ContactoCliente.objects.get(cliente=juridica, email="rep@x.test")
        assert api_admin.delete(f"{CON}{rep.uuid}/").status_code == 200

    def test_gestor_offcanvas_con_cliente_id_basura(self, api_admin):
        resp = api_admin.get(CON + "gestor-offcanvas/?cliente_id=zz")
        assert resp.status_code < 500


@pytest.mark.django_db
class TestCartera:
    @pytest.fixture
    def obligacion(self, juridica):
        hoy = dt.date.today()
        return Cartera.objects.create(
            cliente=juridica,
            numero_factura="F-1",
            fecha_emision=hoy,
            fecha_vencimiento=hoy + dt.timedelta(days=30),
            valor_total=1000,
        )

    def test_vencimiento_anterior_a_la_emision_al_editar(self, api_admin, obligacion):
        resp = api_admin.patch(
            f"{CAR}{obligacion.uuid}/",
            {"fecha_vencimiento": str(dt.date.today() - dt.timedelta(days=10))},
            format="json",
        )
        assert resp.status_code in (400, 422), resp.content

    def test_cliente_con_cartera_se_borra_con_ella(self, api_admin, juridica, obligacion):
        resp = api_admin.delete(f"{CLI}{juridica.uuid}/")
        assert resp.status_code == 200, resp.content
        assert not Cartera.objects.filter(pk=obligacion.pk).exists()
        assert not Cliente.objects.filter(pk=juridica.pk).exists()

    def test_cliente_sin_cartera_se_borra(self, api_admin, juridica):
        assert api_admin.delete(f"{CLI}{juridica.uuid}/").status_code == 200
