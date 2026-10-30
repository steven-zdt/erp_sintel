"""
Regresion (2026-09-12, hallazgo C-1): los filtros (?estado_pago=) y los KPIs
de Cartera (pendiente_count, pagado_monto, vencidas_count) leian
Factura.estado_pago, que registrar_abono() entonces NUNCA escribia (solo
escribia Cartera.valor_pagado/saldo/estado_pago). El fix original de C-1 fue
hacer que los filtros/KPIs de Cartera lean Cartera.estado_pago directo --
ese fix sigue vigente y es lo que valida este test.

ACTUALIZADO (PLAN_SSOT_PAGOS_FACTURACION.md, Fase 2, 2026-10-30): la causa
raiz de C-1 (que registrar_abono() nunca tocaba Factura.estado_pago) ya se
corrigio de fondo -- Factura.valor_pagado/estado_pago son ahora la autoridad
real, Cartera queda como su espejo. La Factura se crea SIN forzar
estado_pago a mano -- se deja en su default real (NO_PAGADA) y es
registrar_abono() el UNICO mecanismo que cambia el estado, igual que en
produccion; con la Fase 2, eso ahora SI se refleja en la Factura tambien.

Ver docs/remediation/AUDIT_BASELINE_20260912.md hallazgo C-1.
"""

from decimal import Decimal

import pytest

from apps.clientes.models import Cartera, Cliente
from apps.clientes.services.business_service import CarteraBusinessService
from apps.empresa.models import Empresa
from apps.facturas.models import Factura


@pytest.mark.django_db
def test_factura_pagada_solo_via_abono_manual_aparece_en_filtros_y_kpis(
    client, admin_user, empresa
):
    client.force_login(admin_user)

    empresa = Empresa.objects.first()
    cliente = Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="900333444",
        razon_social="Cliente Pagado Solo Cartera",
        regimen_tributario="ORDINARIO",
        activo=True,
    )
    # Factura.estado_pago se deja en su default real (NO_PAGADA) -- como
    # en produccion, ningun proceso lo mueve fuera de la conciliacion
    # bancaria. El pago aqui es 100% manual via Cartera.
    factura = Factura.objects.create(
        numero="FE-C1-1",
        consecutivo=1001,
        naturaleza=Factura.Naturaleza.VENTA,
        emisor_nit=empresa.nit,
        emisor_razon_social=empresa.razon_social,
        receptor_nit=cliente.numero_documento,
        receptor_razon_social=cliente.razon_social,
        cliente_uuid=cliente.uuid,
        fecha_emision="2026-06-01T00:00:00Z",
        payment_due_date="2020-07-01",
        subtotal=Decimal("1000000.00"),
        total=Decimal("1000000.00"),
    )
    assert factura.estado_pago == Factura.EstadoPago.NO_PAGADA

    cartera = Cartera.objects.create(
        cliente=cliente,
        numero_factura="FE-C1-1",
        factura_uuid=str(factura.uuid),
        fecha_emision="2026-06-01",
        fecha_vencimiento="2020-07-01",
        valor_total=Decimal("1000000.00"),
    )
    CarteraBusinessService.registrar_abono(
        cartera_uuid=cartera.uuid,
        monto=Decimal("1000000.00"),
    )
    cartera.refresh_from_db()
    assert cartera.estado_pago == "PAGADA"
    # Fase 2: ahora SI se refleja en la Factura (antes quedaba en NO_PAGADA).
    factura.refresh_from_db()
    assert factura.estado_pago == Factura.EstadoPago.PAGADA
    assert factura.valor_pagado == Decimal("1000000.00")

    # 1) El filtro ?estado_pago=PAGADA debe incluirla.
    resp_pagada = client.get("/api/v1/clientes/cartera/?estado_pago=PAGADA")
    assert resp_pagada.status_code == 200
    numeros_pagada = [r["numero_factura"] for r in resp_pagada.json()["results"]]
    assert "FE-C1-1" in numeros_pagada

    # 2) Los filtros SIN_PAGO/PARCIAL deben excluirla.
    resp_sin_pago = client.get("/api/v1/clientes/cartera/?estado_pago=SIN_PAGO")
    assert "FE-C1-1" not in [r["numero_factura"] for r in resp_sin_pago.json()["results"]]

    resp_parcial = client.get("/api/v1/clientes/cartera/?estado_pago=PARCIAL")
    assert "FE-C1-1" not in [r["numero_factura"] for r in resp_parcial.json()["results"]]

    # 3) ?vencidas=1 debe excluirla aunque su fecha de vencimiento ya paso
    #    (2020-07-01) -- esta pagada, no es una cuenta por cobrar vencida.
    resp_vencidas = client.get("/api/v1/clientes/cartera/?vencidas=1")
    assert "FE-C1-1" not in [r["numero_factura"] for r in resp_vencidas.json()["results"]]

    # 4) KPIs: debe contar en pagado_monto, NUNCA en pendiente_count/vencidas_count.
    resp_kpis = client.get("/api/v1/clientes/cartera/kpis/")
    assert resp_kpis.status_code == 200
    kpis = resp_kpis.json()
    assert Decimal(kpis["pagado_monto"]) >= Decimal("1000000.00")
    assert kpis["pendiente_count"] == 0
    assert kpis["vencidas_count"] == 0
