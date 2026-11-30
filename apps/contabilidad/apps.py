from django.apps import AppConfig


class ContabilidadConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.contabilidad"
    verbose_name = "Contabilidad"

    def ready(self) -> None:
        from apps.contabilidad.reporting import register

        register()

        from apps.contabilidad.sincronizacion import conectar

        conectar()

        from apps.contabilidad import guarda

        guarda.conectar()

        from apps.contabilidad import eliminacion

        eliminacion.conectar()
