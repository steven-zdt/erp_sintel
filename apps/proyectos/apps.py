from django.apps import AppConfig


class ProyectosConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.proyectos"
    label = "proyectos"
    verbose_name = "Proyectos"

    def ready(self) -> None:
        from apps.proyectos import eliminacion

        eliminacion.conectar()
