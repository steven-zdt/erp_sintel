"""Al registrar un proveedor se enlazan sus compras ya cargadas y nacen sus cuentas por pagar (2026-11-28)."""

import itertools
from decimal import Decimal as D

import pytest
from django.utils import timezone

from apps.facturas.models import Factura
from apps.facturas.services.crud_service import FacturaCRUDService
from apps.proveedores.models import CuentasPagar, Proveedor
from apps.proveedores.services.business_service import ProveedorBusinessService

pytestmark = pytest.mark.django_db
NIT = "900556591"
_contador = itertools.count(1)


def _factura(numero, emisor=NIT, **campos):
    datos = {
        "numero": numero,
        "consecutivo": next(_contador),
        "tipo": "FE",
        "estado": "ACEPTADA",
        "naturaleza": "COMPRA",
        "fecha_emision": timezone.now(),
        "emisor_nit": emisor,
        "emisor_razon_social": "Centro",
        "receptor_nit": "901000000",
        "receptor_razon_social": "Empresa",
        "subtotal": D("100"),
        "total": D("100"),
    }
    return Factura.objects.create(**{**datos, **campos})


def _registrar(documento=NIT, tipo="NIT"):
    return ProveedorBusinessService().crear_proveedor(
        data={
            "tipo_persona": "JURIDICA",
            "tipo_documento": tipo,
            "numero_documento": documento,
            "razon_social": "Centro SAS",
            "regimen_tributario": "ORDINARIO",
        },
        exigir_representante=False,
    )


def _con_cuenta():
    return sorted(CuentasPagar.objects.values_list("numero_factura", flat=True))


def test_enlaza_las_compras_de_su_nit_y_crea_la_deuda_que_corresponde():
    _factura("C-1")
    _factura("C-2", emisor=f"{NIT}-1")  # con digito de verificacion
    _factura("C-NC", tipo="NC")
    _factura("C-ANULADA", estado="ANULADA")
    _factura("C-VIEJA", fecha_emision=timezone.now().replace(year=2025, month=6, day=1))
    _factura("C-PAGADA", estado_pago="PAGADA", valor_pagado=D("100"))
    _factura("C-ABONADA", estado_pago="PAGO_PARCIAL", valor_pagado=D("40"))
    ajena = _factura("C-OTRA", emisor="800111222")
    venta = _factura("V-1", naturaleza="VENTA")

    proveedor = _registrar()

    assert _con_cuenta() == ["C-1", "C-2"]
    propias = Factura.objects.filter(naturaleza="COMPRA", proveedor_uuid=proveedor.uuid)
    assert propias.count() == 7
    for otra in (ajena, venta):
        otra.refresh_from_db()
        assert otra.proveedor_uuid is None
    cuenta = CuentasPagar.objects.get(numero_factura="C-1")
    assert (cuenta.proveedor, cuenta.valor_total, cuenta.saldo) == (proveedor, 100, 100)


def test_no_cambia_una_compra_que_ya_tiene_proveedor():
    otro = Proveedor.objects.create(
        razon_social="Otro", numero_documento="800999888", tipo_documento="NIT"
    )
    factura = _factura("C-3", proveedor_uuid=otro.uuid)

    _registrar()

    factura.refresh_from_db()
    assert factura.proveedor_uuid == otro.uuid and _con_cuenta() == []


def test_un_documento_que_no_es_nit_no_enlaza():
    factura = _factura("C-4")

    _registrar(tipo="CC")

    factura.refresh_from_db()
    assert factura.proveedor_uuid is None and _con_cuenta() == []


def test_un_fallo_al_enlazar_no_impide_registrar_el_proveedor(monkeypatch):
    factura = _factura("C-5")

    def _falla(*args, **kwargs):
        raise RuntimeError("sin base")

    monkeypatch.setattr(FacturaCRUDService, "actualizar", _falla)

    proveedor = _registrar()

    factura.refresh_from_db()
    assert Proveedor.objects.filter(pk=proveedor.pk).exists()
    assert factura.proveedor_uuid is None and _con_cuenta() == []
