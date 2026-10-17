"""
Serializers para Configuracion de Cotizaciones v2.60 - SIMPLIFICADO (User-Driven).

# WARNING: v2.60: Serializers simplificados para modo User-Driven.
Solo exponen: generacion de codigos y dias de validez.
"""

from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from .models import ConfiguracionCotizacion


class ConfiguracionCotizacionListSerializer(serializers.ModelSerializer):
    """
    Serializer optimizado para listado Tabulator v2.60.

    # WARNING: v2.60: Minima exposicion para alto rendimiento en grillas remotas.
    Solo campos esenciales: nombre, dias de validez, estado.
    """

    estado_display = serializers.SerializerMethodField()

    class Meta:
        model = ConfiguracionCotizacion
        fields = (
            "id",
            "uuid",
            "nombre_configuracion",
            "dias_validez",
            "es_activo",
            "estado_display",
            "ultimo_numero",
        )
        read_only_fields = (
            "id",
            "uuid",
            "estado_display",
            "ultimo_numero",
        )

    def get_estado_display(self, obj) -> str:
        """Retorna el estado en formato legible para el frontend."""
        return "Activo" if obj.es_activo else "Inactivo"


class ConfiguracionCotizacionDetailSerializer(serializers.ModelSerializer):
    """
    Serializer completo para detalle de perfil de configuracion v2.60 - SIMPLIFICADO.

    # WARNING: v2.60: CRUD completo de perfiles de configuracion.
    Solo incluye: generacion de codigos y dias de validez.
    """

    estado_display = serializers.SerializerMethodField()

    class Meta:
        model = ConfiguracionCotizacion
        # Sin empresa en uniq_configuracion_nombre, DRF generaria un
        # UniqueValidator automatico que se adelanta a validate() con un
        # mensaje generico; la unicidad se valida abajo con el mensaje de negocio.
        extra_kwargs = {"nombre_configuracion": {"validators": []}}
        fields = (
            "id",
            "uuid",
            "nombre_configuracion",
            "dias_validez",
            "es_activo",
            "estado_display",
            "prefijo_secuencia",
            "sufijo_secuencia",
            "semilla_inicial",
            "ultimo_numero",
        )
        read_only_fields = (
            "id",
            "uuid",
            "estado_display",
            "ultimo_numero",
        )

    def get_estado_display(self, obj) -> str:
        """Retorna el estado en formato legible para el frontend."""
        return "Activo" if obj.es_activo else "Inactivo"

    def validate_nombre_configuracion(self, value):
        """
        # WARNING: v2.60: Zero Trust - Sanitizacion de nombre de configuracion.
        - Eliminar espacios al inicio y final
        - Eliminar espacios multiples
        - Validar longitud minima y maxima
        """
        if not value:
            raise serializers.ValidationError(_("El nombre de configuracion es obligatorio."))

        # Sanitizacion: strip y normalizacion de espacios
        nombre_limpio = " ".join(str(value).strip().split())

        if len(nombre_limpio) < 3:
            raise serializers.ValidationError(_("El nombre debe tener al menos 3 caracteres."))

        if len(nombre_limpio) > 100:
            raise serializers.ValidationError(_("El nombre no puede exceder 100 caracteres."))

        return nombre_limpio

    def validate_dias_validez(self, value):
        """
        # WARNING: v2.60: Zero Trust - Validacion de dias de validez.
        Debe estar entre 1 y 30 dias.
        """
        if value is not None and (value < 1 or value > 30):
            raise serializers.ValidationError(
                _("Los dias de validez deben estar entre 1 y 30 dias.")
            )
        return value

    def validate(self, data):
        """
        # WARNING: SSoT v2.60: Validaciones del perfil de configuracion simplificado.
        - Validar unicidad de nombre_configuracion
        - Validar que dias_validez este entre 1 y 30 (ya validado en validate_dias_validez, pero por seguridad)
        """
        nombre_configuracion = data.get("nombre_configuracion")
        if nombre_configuracion:
            queryset = ConfiguracionCotizacion.objects.filter(
                nombre_configuracion=nombre_configuracion
            )
            if self.instance:
                queryset = queryset.exclude(pk=self.instance.pk)
            if queryset.exists():
                raise serializers.ValidationError(
                    {
                        "nombre_configuracion": _(
                            "Ya existe un perfil de configuracion con este nombre."
                        )
                    }
                )

        # Validar que dias_validez este entre 1 y 30 (validacion adicional por seguridad)
        dias_validez = data.get("dias_validez")
        if dias_validez is not None and (dias_validez < 1 or dias_validez > 30):
            raise serializers.ValidationError(
                {"dias_validez": _("Los dias de validez deben estar entre 1 y 30 dias.")}
            )

        return data
