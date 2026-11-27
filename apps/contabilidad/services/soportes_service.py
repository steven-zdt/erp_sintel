"""Soportes pendientes de los ajustes contables (SOP-xx): carga y consulta de sus archivos."""

from django.core.exceptions import ValidationError

from apps.contabilidad.models import SoporteContable, SoporteContableArchivo

EXTENSIONES_PERMITIDAS = (".pdf", ".xls", ".xlsx", ".csv", ".xml", ".png", ".jpg", ".jpeg", ".zip")
TAMANO_MAXIMO_BYTES = 15 * 1024 * 1024


class SoportesContablesService:
    @staticmethod
    def listar():
        return SoporteContable.objects.prefetch_related("archivos").order_by("orden", "codigo")

    @staticmethod
    def validar_archivo(archivo) -> None:
        nombre = (getattr(archivo, "name", "") or "").lower()
        if not nombre.endswith(EXTENSIONES_PERMITIDAS):
            raise ValidationError(
                {
                    "archivo": f"Extension no permitida. Se aceptan: {', '.join(EXTENSIONES_PERMITIDAS)}."
                }
            )
        if archivo.size > TAMANO_MAXIMO_BYTES:
            raise ValidationError(
                {"archivo": f"El archivo excede {TAMANO_MAXIMO_BYTES // (1024 * 1024)} MB."}
            )

    @staticmethod
    def subir(soporte: SoporteContable, archivo, perfil=None, observaciones: str = ""):
        SoportesContablesService.validar_archivo(archivo)
        return SoporteContableArchivo.objects.create(
            soporte=soporte,
            archivo=archivo,
            nombre=archivo.name[:255],
            observaciones=observaciones or "",
            subido_por=perfil,
        )

    @staticmethod
    def archivo_de(soporte: SoporteContable, archivo_uuid):
        return soporte.archivos.get(uuid=archivo_uuid)
