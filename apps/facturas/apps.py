from django.apps import AppConfig


class FacturasConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.facturas"
    label = "facturas"
    verbose_name = "Facturas"

    def ready(self) -> None:
        # El registro de InvoiceHandler en el Document Intake Service (MAIL-16)
        # vuelve con el maildigester en la Fase 6 (decision D4).
        from apps.facturas.reporting import register as register_reporting

        register_reporting()
