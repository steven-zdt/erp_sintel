from django.apps import AppConfig


class BancosConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.bancos"
    label = "bancos"
    verbose_name = "Bancos"

    def ready(self) -> None:
        from apps.bancos import eliminacion

        eliminacion.conectar()
