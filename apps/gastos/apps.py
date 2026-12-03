from django.apps import AppConfig


class GastosConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.gastos"
    label = "gastos"
    verbose_name = "Gastos"

    def ready(self) -> None:
        from apps.gastos.eliminacion import conectar
        from apps.gastos.reporting import register

        register()
        conectar()
