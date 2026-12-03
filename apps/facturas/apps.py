from django.apps import AppConfig


class FacturasConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.facturas"
    label = "facturas"
    verbose_name = "Facturas"

    def ready(self) -> None:
        from apps.facturas import eliminacion

        eliminacion.conectar()

        # Registro explicito (sin signals) de InvoiceHandler en el Document Intake Service.
        from apps.facturas.document_intake import register as register_intake

        register_intake()

        from apps.facturas.reporting import register as register_reporting

        register_reporting()
