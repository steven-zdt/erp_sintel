from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status

from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
from apps.perfil.models import Perfil
from apps.proveedores.models import Proveedor

User = get_user_model()


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_creacion_gasto_completo_persistencia(client, empresa):
    """
    Validacion de Fase 9: Verifica que el flujo de creacion consolidado
    en GastoBusinessService funcione correctamente y persista todos los datos.
    """
    user = User.objects.create_user(
        username="auditor", email="auditor@sintel.net.co", password="password", rol="ADMIN"
    )
    Perfil.objects.get_or_create(user=user)

    # 2. Crear Resolucion DIAN
    res = ResolucionDIAN.objects.create(
        numero_resolucion="187640000001",
        prefijo="SETT",
        rango_desde=1,
        rango_hasta=1000,
        fecha_resolucion="2026-01-01",
        fecha_inicio="2026-01-01",
        fecha_fin="2027-12-31",
        vigente=True,
    )

    prov = Proveedor.objects.create(
        razon_social="PROVEEDOR DE PRUEBA SAS",
        numero_documento="900.123.456-7",
        tipo_documento="NIT",
    )

    # Crear configuracion de retenciones (v3.7.1 Pull Model)
    from apps.contabilidad.models import ConfiguracionRetenciones

    ConfiguracionRetenciones.objects.create(
        tipo_tercero="PROVEEDOR",
        nit_tercero="9001234567",
        tipo_retencion="RETEFUENTE",
        porcentaje_por_defecto=Decimal("4.00"),
        naturaleza="COMPRA",
        activa=True,
    )
    ConfiguracionRetenciones.objects.create(
        tipo_tercero="PROVEEDOR",
        nit_tercero="9001234567",
        tipo_retencion="RETEICA",
        porcentaje_por_defecto=Decimal("0.69"),
        naturaleza="COMPRA",
        activa=True,
    )

    # 2. Payload realista (basado en v2.62.1 y gasto_editor.js)
    payload = {
        "documento_soporte": {
            "resolucion": res.id,
            "fecha": "2026-05-06",
            "proveedor": prov.id,
            "numero_documento_proveedor": "FAC-12345",
            "subtotal": 100000.00,
            "retefuente_porcentaje": "0.04",
            "reteica_porcentaje": "0.0069",
            "total": 95310.00,  # 100000 - 4000 - 690 = 95310
        },
        "descripcion": "Gasto de prueba Fase 9",
        "observaciones": "Validacion de persistencia y documento soporte",
    }

    # 3. Ejecutar Peticion
    client.force_login(user)
    response = client.post(
        "/api/v1/gastos/",
        data=payload,
        content_type="application/json",
    )

    # 4. Validaciones de Respuesta
    assert response.status_code == status.HTTP_201_CREATED, f"Error: {response.data}"
    data = response.json()
    assert "id" in data
    assert data["descripcion"] == "Gasto de prueba Fase 9"

    # 5. Validaciones de Base de Datos (Persistencia Directa)
    ds = DocumentoSoporte.objects.get(id=data["id"])

    assert str(ds.fecha)[:7] == "2026-05"
    assert ds.vendedor_nit == "900.123.456-7"
    assert ds.consecutivo == 1
    assert ds.prefijo == "SETT"
    assert ds.subtotal == Decimal("100000.00")
    assert ds.total_retefuente == Decimal("4000.00")
    assert ds.total_reteica == Decimal("690.00")
    assert ds.total == Decimal("95310.00")
    assert ds.numero_documento == "SETT 1"


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_gasto_con_resolucion_vencida_es_rechazado(client, empresa):
    """
    G-11 (Lote 5): la fecha del DOCUMENTO del proveedor no se restringe por la resolucion, pero
    la EMISION (hoy) si exige una resolucion vigente y dentro de sus fechas de aplicacion.
    Una resolucion cuyas fechas son del pasado ya no sirve para emitir.
    """
    user = User.objects.create_user(
        username="auditor_fecha", email="fecha@sintel.net.co", password="password", rol="ADMIN"
    )
    Perfil.objects.get_or_create(user=user)

    # Resolucion con fechas en el pasado (pero valida)
    res = ResolucionDIAN.objects.create(
        numero_resolucion="ANTIGUA-001",
        prefijo="OLD",
        rango_desde=1,
        rango_hasta=100,
        fecha_resolucion="2020-01-01",
        fecha_inicio="2020-01-01",
        fecha_fin="2020-12-31",
        vigente=True,
    )

    prov = Proveedor.objects.create(
        razon_social="Proveedor Fecha Test",
        numero_documento="888",
        tipo_documento="NIT",
    )

    payload = {
        "documento_soporte": {
            "resolucion": res.id,
            "fecha": "2026-05-06",  # Fecha fuera del rango de la resolucion -> permitido
            "proveedor": prov.id,
            "subtotal": 100,
            "total": 100,
        }
    }

    client.force_login(user)
    response = client.post(
        "/api/v1/gastos/",
        data=payload,
        content_type="application/json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert "resolucion_no_vigente" in response.content.decode()

    # Con una resolucion vigente hoy, la fecha (pasada) del documento si es valida
    from datetime import timedelta

    from django.utils import timezone

    hoy = timezone.localdate()
    res.fecha_inicio = hoy - timedelta(days=30)
    res.fecha_fin = hoy + timedelta(days=300)
    res.save()
    response = client.post("/api/v1/gastos/", data=payload, content_type="application/json")
    assert response.status_code == status.HTTP_201_CREATED, (
        f"Se esperaba 201 pero se obtuvo {response.status_code}: {response.data}"
    )
