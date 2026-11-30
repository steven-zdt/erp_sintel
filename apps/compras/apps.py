from django.apps import AppConfig


class ComprasConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.compras"
    label = "compras"
    verbose_name = "Compras"

    def ready(self) -> None:
        from apps.compras import eliminacion

        eliminacion.conectar()

        # Registro explicito (sin signals) de PurchaseDocumentHandler en el Document Intake Service.
        from apps.compras.document_intake import register

        register()
