"""
Selectors for ConfiguracionCotizacion v2.62.0 - Zero Waste Queries.
"""

from ..models import ConfiguracionCotizacion


class ConfiguracionSelector:
    @staticmethod
    def get_list():
        """Retorna listado optimizado de configuraciones."""
        return (
            ConfiguracionCotizacion.objects.all()
            .only(
                "id",
                "uuid",
                "nombre_configuracion",
                "es_activo",
                "dias_validez",
                "prefijo_secuencia",
                "sufijo_secuencia",
                "semilla_inicial",
                "ultimo_numero",
            )
            .order_by("nombre_configuracion")
        )

    @staticmethod
    def get_detail(config_uuid):
        """Retorna detalle de una configuracion por UUID."""
        return (
            ConfiguracionCotizacion.objects.filter(uuid=config_uuid)
            .only(
                "id",
                "uuid",
                "nombre_configuracion",
                "es_activo",
                "dias_validez",
                "prefijo_secuencia",
                "sufijo_secuencia",
                "semilla_inicial",
                "ultimo_numero",
            )
            .first()
        )

    @staticmethod
    def get_activas():
        """Retorna configuraciones activas."""
        return ConfiguracionCotizacion.objects.filter(es_activo=True).only(
            "id", "uuid", "nombre_configuracion"
        )
