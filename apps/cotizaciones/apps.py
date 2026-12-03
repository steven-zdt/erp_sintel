from django.apps import AppConfig


class CotizacionesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.cotizaciones"
    label = "cotizaciones"
    verbose_name = "Cotizaciones"

    def ready(self) -> None:
        from apps.cotizaciones import eliminacion

        eliminacion.conectar()
