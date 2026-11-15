"""Helpers compartidos de los tests de proyectos."""

import datetime


def nueva_cotizacion_aprobada():
    """Crea una Cotizacion APROBADA fresca (con un item de SERVICIO y un cliente registrado) y la
    devuelve. Cada llamada crea una cotizacion NUEVA y unica, apta como cotizacion principal de un
    proyecto nuevo (D4, 2026-11-15: el alta por la UI exige una cotizacion APROBADA y deriva el
    cliente de ella). El cliente se reutiliza entre llamadas."""
    from apps.clientes.models import Cliente
    from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion
    from apps.cotizaciones.models import Cotizacion
    from apps.cotizaciones.services import CotizacionService

    ConfiguracionCotizacion.objects.get_or_create(
        defaults={"dias_validez": 15, "nombre_configuracion": "Perfil General", "es_activo": True},
    )
    cliente = Cliente.objects.first() or Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento="800123456",
        razon_social="CLIENTE PROY TEST S.A.S.",
        direccion="Calle de prueba",
        telefono="3111111111",
        email="cliente@test.com",
        regimen_tributario="ORDINARIO",
    )
    cot = CotizacionService.crear_preforma(
        {
            "cliente": cliente.id,
            "fecha_emision": datetime.date(2026, 3, 30),
            "items": [
                {
                    "tipo_item": "SERVICIO",
                    "descripcion": "Servicio",
                    "cantidad": 1,
                    "costo_unitario": 1000,
                    "porcentaje_utilidad": 30,
                    "unidad": "UND",
                    "orden": 1,
                }
            ],
        }
    )
    CotizacionService.cambiar_estado(cot, Cotizacion.Estado.ENVIADA)
    return CotizacionService.cambiar_estado(cot, Cotizacion.Estado.APROBADA)
