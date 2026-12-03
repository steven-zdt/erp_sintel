from django.apps import AppConfig


class EmpresaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.empresa"
    label = "empresa"
    verbose_name = "Empresa"

    def ready(self) -> None:
        from apps.empresa import eliminacion

        eliminacion.conectar()
