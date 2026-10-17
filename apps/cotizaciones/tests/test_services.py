import datetime
from decimal import Decimal

import pytest
from django.db import IntegrityError

from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services import CotizacionService


@pytest.mark.django_db
def test_crear_cotizacion_valida(empresa, factory_empresa, factory_cliente):
    empresa = factory_empresa()
    cliente = factory_cliente(empresa=empresa)

    payload = {
        "cliente": cliente.id,
        "fecha_emision": datetime.date(2026, 3, 30),
        "items": [
            {
                "tipo_item": "PRODUCTO",
                "descripcion": "Equipo de prueba",
                "cantidad": 2,
                "costo_unitario": 500,
                "porcentaje_utilidad": 10,
                "unidad": "UND",
                "orden": 1,
            }
        ],
    }
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={
            "dias_validez": 15,
            "nombre_configuracion": "Perfil General",
            "es_activo": True,
        },
    )

    cotizacion = CotizacionService.crear_preforma(payload)
    assert cotizacion.cliente_id == cliente.id
    assert cotizacion.total_con_impuestos == Decimal("1309.00")
    assert Cotizacion.objects.all().count() == 1
    # Regresion real (auditoria REL Cotizaciones FASE 0/6, 2026-08-26):
    # fecha_emision tenia auto_now_add=True en el modelo, asi que Django
    # ignoraba silenciosamente el valor calculado aqui y siempre
    # persistia timezone.now().date(). Este test ya mandaba una fecha
    # explicita en el payload (2026-03-30) pero nunca la aseveraba --
    # por eso el bug nunca se detecto.
    assert cotizacion.fecha_emision == datetime.date(2026, 3, 30)
    assert cotizacion.fecha_vencimiento == datetime.date(2026, 3, 30) + datetime.timedelta(
        days=15
    )


@pytest.mark.django_db
def test_cliente_inexistente_es_rechazado(empresa, factory_cliente):
    """El service re-resuelve el cliente por id en vez de confiar en el valor
    crudo del payload (antes ademas validaba la empresa del tenant)."""
    cliente = factory_cliente()
    assert CotizacionService.get_cliente(cliente) is cliente
    assert CotizacionService.get_cliente(cliente.id) == cliente

    with pytest.raises(ValueError, match="cliente not found"):
        CotizacionService.get_cliente(cliente.id + 999999)


@pytest.mark.django_db
def test_configuracion_inexistente_es_rechazada(empresa):
    """Mismo criterio que test_cliente_inexistente_es_rechazado."""
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    configuracion = ConfiguracionCotizacion.objects.create(
        nombre_configuracion="Perfil Test",
        dias_validez=15,
    )
    assert CotizacionService.get_configuracion(configuracion.id) == configuracion

    with pytest.raises(ValueError, match="configuracion not found"):
        CotizacionService.get_configuracion(configuracion.id + 999999)


@pytest.mark.django_db
def test_configuracion_nombre_duplicado_viola_constraint_de_bd(empresa, factory_empresa):
    """
    TOCTOU real (auditoria de modernizacion, FASE 45, 2026-08-27): mismo
    patron exacto que Producto.codigo antes del fix del CRUD audit de hoy
    -- la validacion de unicidad de nombre_configuracion solo vivia en
    ConfiguracionCotizacionDetailSerializer.validate() (query + exception,
    sin select_for_update). Ahora hay un UniqueConstraint de BD como ultima
    linea de defensa real contra la condicion de carrera.
    """
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

    factory_empresa()
    ConfiguracionCotizacion.objects.create(
        nombre_configuracion="Perfil Duplicado Test",
        dias_validez=15,
    )
    with pytest.raises(IntegrityError):
        ConfiguracionCotizacion.objects.create(
            nombre_configuracion="Perfil Duplicado Test",
            dias_validez=20,
        )
