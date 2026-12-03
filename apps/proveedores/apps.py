from django.apps import AppConfig


class ProveedoresConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.proveedores"
    label = "proveedores"
    verbose_name = "Proveedores"

    def ready(self) -> None:
        from apps.proveedores.eliminacion import conectar

        conectar()
