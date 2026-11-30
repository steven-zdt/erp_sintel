from django.apps import AppConfig


class EmpleadosConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.empleados"
    label = "empleados"
    verbose_name = "Empleados"

    def ready(self) -> None:
        from apps.empleados import eliminacion

        eliminacion.conectar()
