"""Catalogos de la ficha de alcance del proyecto (Fase 1). Constantes puras: las importan el modelo, el
servicio, el serializer y las pruebas; ninguna regla de negocio vive aqui.

El nivel de riesgo NO esta en este catalogo a proposito: lo define y valida SST en la Fase 2
(`ChecklistPlaneacionProyecto.nivel_riesgo_cliente`); la Fase 1 solo declara lo que se sabe al vender.
"""

# (codigo, etiqueta)
RECEPTOR_TIPOS = [
    ("CLIENTE", "El cliente contractual"),
    ("TERCERO", "Un tercero"),
    ("SEDE_CLIENTE", "Una sede o ubicación del cliente"),
    ("OTRO", "Otro"),
]

TIPOS_TRABAJO = [
    ("INSTALACION", "Instalación"),
    ("MANTENIMIENTO_PREVENTIVO", "Mantenimiento preventivo"),
    ("MANTENIMIENTO_CORRECTIVO", "Mantenimiento correctivo"),
    ("ADECUACION_OBRA_CIVIL", "Adecuación / obra civil"),
    ("INSTALACION_ELECTRICA", "Instalación eléctrica"),
    ("CONFIGURACION", "Configuración / programación"),
    ("PUESTA_EN_MARCHA", "Puesta en marcha / pruebas"),
    ("INSPECCION", "Inspección / diagnóstico"),
    ("RETIRO", "Retiro / desmontaje"),
    ("OTRO", "Otro"),
]

MODALIDADES_TRABAJO = [
    ("NORMAL", "Normal, sin trabajo en alturas"),
    ("ALTURAS", "Trabajo en alturas"),
    ("MIXTO", "Mixto (normal y alturas)"),
]
MODALIDADES_CON_ALTURAS = {"ALTURAS", "MIXTO"}

PERMISOS_ESPECIALES = [
    ("ALTURAS", "Permiso de trabajo en alturas"),
    ("ELECTRICO", "Permiso de trabajo eléctrico"),
    ("CALIENTE", "Permiso de trabajo en caliente"),
    ("AREAS_RESTRINGIDAS", "Permiso de ingreso a áreas restringidas"),
    ("INTERVENCION_INFRAESTRUCTURA", "Permiso de intervención de infraestructura"),
    ("ESPACIOS_CONFINADOS", "Permiso de trabajo en espacios confinados"),
    ("OTRO", "Otro"),
]

DIAS_SEMANA = [
    ("LUN", "Lunes"),
    ("MAR", "Martes"),
    ("MIE", "Miércoles"),
    ("JUE", "Jueves"),
    ("VIE", "Viernes"),
    ("SAB", "Sábado"),
    ("DOM", "Domingo"),
]

TIPOS_CAMBIO_ALCANCE = [
    ("CONFIRMACION", "Confirmación inicial (línea base)"),
    ("ACLARACION", "Aclaración"),
    ("AJUSTE_APROBADO", "Ajuste aprobado por el cliente"),
    ("CAMBIO_ALCANCE", "Cambio de alcance"),
]
# Cambios que exigen evidencia o referencia de aprobacion del cliente (el sistema nunca la da por hecha).
TIPOS_CAMBIO_CON_REFERENCIA = {"AJUSTE_APROBADO", "CAMBIO_ALCANCE"}


def codigos(catalogo) -> set:
    return {c for c, _ in catalogo}
