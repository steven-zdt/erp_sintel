from django.apps import AppConfig


class VentasConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.ventas"
    label = "ventas"
    verbose_name = "Ventas"

    def ready(self) -> None:
        from apps.ventas import eliminacion

        eliminacion.conectar()

        from apps.ventas.reporting import register

        register()
