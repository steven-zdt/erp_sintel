from django.apps import AppConfig


class ComprasConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.compras"
    label = "compras"
    verbose_name = "Compras"
    # MAIL-16 (registro de PurchaseDocumentHandler en el DocumentDispatcher)
    # se difiere a Fase 6 junto con el resto de maildigester/document_intake.
