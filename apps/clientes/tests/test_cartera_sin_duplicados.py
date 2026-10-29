"""
Cartera no debe mostrar dos veces la misma factura ni cuentas que no lo son: las notas credito, las
anuladas y las rechazadas quedan fuera; el mismo numero escrito con otro formato no se importa dos
veces; y los posibles repetidos que ya existan se avisan.
"""

from datetime import UTC, date, datetime, time
from decimal import Decimal

import pytest

from apps.clientes.models import Cliente
from apps.clientes.services.selectors import CarteraSelector
from apps.empresa.models import Empresa
from apps.facturas.models import Factura
from apps.facturas.services.business_service import FacturaBusinessService
from apps.facturas.services.duplicados import clave_numero


def _cliente(doc="900666111"):
    return Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=doc,
        razon_social=f"Cliente {doc}",
        regimen_tributario="ORDINARIO",
    )


def _factura(
    cliente, numero, *, tipo="FE", estado="ACEPTADA", total="1000.00", dia=date(2026, 3, 1)
):
    empresa = Empresa.objects.first()
    return Factura.objects.create(
        numero=numero,
        consecutivo=abs(hash(numero)) % 10_000_000,
        tipo=tipo,
        estado=estado,
        naturaleza=Factura.Naturaleza.VENTA,
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision=datetime.combine(dia, time(12), UTC),
        subtotal=Decimal(total),
        total=Decimal(total),
    )


def test_clave_numero_iguala_formatos():
    assert clave_numero("fe-123") == clave_numero("FE 123") == clave_numero("FE123") == "FE123"
    assert clave_numero(None) == ""


@pytest.mark.django_db
def test_cartera_excluye_notas_credito_anuladas_y_rechazadas(client, admin_user, empresa):
    client.force_login(admin_user)
    cliente = _cliente()
    _factura(cliente, "FE-OK", total="1000.00")
    _factura(cliente, "NC-1", tipo="NC", total="1000.00", dia=date(2026, 3, 2))
    _factura(cliente, "FE-ANU", estado="ANULADA", total="2000.00", dia=date(2026, 3, 3))
    _factura(cliente, "FE-REC", estado="RECHAZADA", total="3000.00", dia=date(2026, 3, 4))

    filas = client.get("/api/v1/clientes/cartera/").json()["results"]
    assert [f["numero_factura"] for f in filas] == ["FE-OK"]

    kpis = client.get("/api/v1/clientes/cartera/kpis/").json()
    assert kpis["total_count"] == 1
    assert Decimal(kpis["pendiente_monto"]) == Decimal("1000.00")


@pytest.mark.django_db
def test_posibles_duplicados_detecta_formato_y_mismo_cliente_total_fecha(
    client, admin_user, empresa
):
    client.force_login(admin_user)
    cliente = _cliente()
    _factura(cliente, "FE-100", total="500.00", dia=date(2026, 4, 1))
    _factura(cliente, "FE 100", total="999.00", dia=date(2026, 4, 5))  # mismo numero, otro formato
    _factura(cliente, "FE-200", total="700.00", dia=date(2026, 4, 9))
    _factura(cliente, "FE-201", total="700.00", dia=date(2026, 4, 9))  # mismo cliente+total+fecha
    _factura(cliente, "FE-300", total="10.00", dia=date(2026, 4, 12))  # unica

    grupos = CarteraSelector.posibles_duplicados()
    por_criterio = {g["criterio"]: sorted(f["numero"] for f in g["facturas"]) for g in grupos}
    assert por_criterio["numero"] == ["FE 100", "FE-100"]
    assert por_criterio["cliente_total_fecha"] == ["FE-200", "FE-201"]
    assert len(grupos) == 2

    assert client.get("/api/v1/clientes/cartera/kpis/").json()["posibles_duplicados"] == 2
    assert len(client.get("/api/v1/clientes/cartera/posibles-duplicados/").json()) == 2


@pytest.mark.django_db
def test_cartera_sin_repetidos_no_avisa(client, admin_user, empresa):
    client.force_login(admin_user)
    cliente = _cliente()
    _factura(cliente, "FE-1", total="100.00", dia=date(2026, 5, 1))
    _factura(cliente, "FE-2", total="200.00", dia=date(2026, 5, 2))

    assert CarteraSelector.posibles_duplicados() == []
    assert client.get("/api/v1/clientes/cartera/kpis/").json()["posibles_duplicados"] == 0


def _dto(empresa, numero, cufe):
    return {
        "document_type": "Invoice",
        "numero": numero,
        "fecha_emision": "2026-03-10T09:00:00-05:00",
        "emisor": {"nit": empresa.nit, "razon_social": "Emisor"},
        "receptor": {"nit": "900111222", "razon_social": "Receptor"},
        "totales": {"subtotal": 100, "impuestos": 19, "total": 119, "moneda": "COP"},
        "identificadores": {"cufe": cufe},
    }


@pytest.mark.django_db
def test_la_carga_rechaza_el_mismo_numero_con_otro_formato(empresa):
    res, st = FacturaBusinessService.guardar_desde_dto(
        _dto(empresa, "FE-777", "CUFE-A-" + "x" * 20)
    )
    assert st in (200, 201), res

    res, st = FacturaBusinessService.guardar_desde_dto(
        _dto(empresa, "fe 777", "CUFE-B-" + "y" * 20)
    )

    assert st == 409
    assert res["error"] == "numero_duplicado"
    assert Factura.objects.filter(numero__iregex=r"^fe.?777$").count() == 1
