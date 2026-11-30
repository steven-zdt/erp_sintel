from django.apps import AppConfig


class ApprovalsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.approvals"
    label = "approvals"
    verbose_name = "Motor de Aprobaciones"

    def ready(self) -> None:
        from apps.approvals import eliminacion

        eliminacion.conectar()
