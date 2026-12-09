"""Reglas de la ficha de alcance del proyecto (Fase 1) y su control de cambios.

PLAN_ALCANCE_PROYECTO_ERP_SINTEL. Toda regla vive aqui (nunca en serializer, JS ni template):
- `validar_datos`: coherencia de lo que se escribe (catalogos, correo, horas, dependencias).
- `faltantes`: lo que exige el gate INICIO -> PLANEACION (ademas del responsable tecnico).
- `confirmar_linea_base`: version 1 del alcance al pasar a Planeacion.
- `registrar_cambio`: cambios posteriores, siempre con tipo, motivo y version nueva.

Un cambio de alcance NO invalida la aprobacion economica ni toca la cotizacion; solo queda versionado.
"""

import re

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .. import catalogos_alcance as cat
from ..models import AlcanceProyectoVersion, Proyecto

# Campos que forman la ficha. `alcance_vendido` y `fecha_fin_estimada` se reutilizan (ya existian).
CAMPOS_ALCANCE = (
    "alcance_vendido",
    "receptor_tipo",
    "receptor_nombre",
    "contacto_sitio_nombre",
    "contacto_sitio_cargo",
    "contacto_sitio_telefono",
    "contacto_sitio_email",
    "trabajo_presencial",
    "sitio_motivo_no_presencial",
    "sitio_direccion",
    "sitio_complemento",
    "sitio_municipio",
    "sitio_departamento",
    "sitio_pais",
    "sitio_area",
    "sitio_instrucciones_ingreso",
    "horario_inicio",
    "horario_fin",
    "dias_autorizados",
    "horario_por_coordinar",
    "horario_restricciones",
    "requiere_coordinacion_previa",
    "aviso_previo_horas",
    "tipos_trabajo",
    "tipo_trabajo_otro",
    "modalidad_trabajo",
    "condiciones_alturas",
    "requiere_permisos_especiales",
    "permisos_especiales",
    "permiso_otro",
    "observaciones_riesgo",
    "actividades_comprometidas",
    "responsabilidades_cliente",
    "exclusiones",
    "criterios_aceptacion",
    "supuestos_alcance",
)
# Las fechas comprometidas son las del proyecto; tambien quedan versionadas.
CAMPOS_VERSIONADOS = CAMPOS_ALCANCE + ("fecha_inicio", "fecha_fin_estimada")

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _txt(valor) -> str:
    return (
        (valor or "").strip() if isinstance(valor, str) else ("" if valor is None else str(valor))
    )


def _serializable(valor):
    if valor is None or isinstance(valor, (bool, int, float, str, list, dict)):
        return valor
    return str(valor)  # date, time


def contenido(proyecto) -> dict:
    return {c: _serializable(getattr(proyecto, c, None)) for c in CAMPOS_VERSIONADOS}


def _lista_en_catalogo(data, campo, catalogo, errores):
    if campo not in data:
        return
    valor = data[campo]
    if valor in (None, ""):
        data[campo] = []
        return
    if not isinstance(valor, list) or any(not isinstance(v, str) for v in valor):
        errores[campo] = "Debe ser una lista de opciones."
        return
    invalidos = sorted(set(valor) - cat.codigos(catalogo))
    if invalidos:
        errores[campo] = f"Opciones no validas: {', '.join(invalidos)}."
    else:
        data[campo] = list(dict.fromkeys(valor))


def validar_datos(proyecto, data) -> None:
    """Valida los campos de alcance presentes en `data` contra el estado final (instancia + data)."""
    if not any(c in data for c in CAMPOS_ALCANCE + ("fecha_fin_estimada",)):
        return

    def final(campo):
        return data[campo] if campo in data else getattr(proyecto, campo, None)

    errores = {}
    _lista_en_catalogo(data, "tipos_trabajo", cat.TIPOS_TRABAJO, errores)
    _lista_en_catalogo(data, "dias_autorizados", cat.DIAS_SEMANA, errores)
    _lista_en_catalogo(data, "permisos_especiales", cat.PERMISOS_ESPECIALES, errores)
    for campo, catalogo in (
        ("receptor_tipo", cat.RECEPTOR_TIPOS),
        ("modalidad_trabajo", cat.MODALIDADES_TRABAJO),
    ):
        v = data.get(campo)
        if v and v not in cat.codigos(catalogo):
            errores[campo] = "Opcion no valida."
    email = _txt(data.get("contacto_sitio_email"))
    if email and not _EMAIL.match(email):
        errores["contacto_sitio_email"] = "Correo no valido."
    ini, fin = final("horario_inicio"), final("horario_fin")
    if ini and fin and fin <= ini:
        errores["horario_fin"] = "La hora de fin debe ser posterior a la de inicio."
    if bool(ini) != bool(fin):
        errores["horario_fin"] = "Indique la hora de inicio y la de fin."
    if final("requiere_permisos_especiales") is False and (
        final("permisos_especiales") or _txt(final("permiso_otro"))
    ):
        errores["permisos_especiales"] = (
            "Marco que no requiere permisos especiales pero hay permisos indicados: "
            "quitelos o cambie la respuesta a «Si»."
        )
    aviso = data.get("aviso_previo_horas")
    if aviso is not None and aviso > 720:
        errores["aviso_previo_horas"] = "El aviso previo no puede superar 720 horas."
    f_ini, f_fin = final("fecha_inicio"), final("fecha_fin_estimada")
    if f_ini and f_fin and f_fin < f_ini:
        errores["fecha_fin_estimada"] = "La fecha de fin no puede ser anterior a la de inicio."
    if errores:
        raise ValidationError(errores)


def faltantes(proyecto) -> list[str]:
    """Lo que la ficha debe tener para confirmar el alcance (se suma al responsable tecnico)."""
    g = lambda c: getattr(proyecto, c, None)  # noqa: E731
    f = []
    if not _txt(g("alcance_vendido")):
        f.append("el alcance detallado")
    if not _txt(g("actividades_comprometidas")):
        f.append("las actividades comprometidas")
    if not _txt(g("responsabilidades_cliente")):
        f.append("las responsabilidades del cliente")
    if not _txt(g("exclusiones")):
        f.append("las exclusiones (escriba «Ninguna» si no hay)")
    if not _txt(g("criterios_aceptacion")):
        f.append("los criterios de aceptacion")
    if g("trabajo_presencial") is not False:
        for campo, nombre in (
            ("sitio_direccion", "la direccion de la instalacion"),
            ("sitio_municipio", "el municipio del sitio"),
            ("sitio_departamento", "el departamento del sitio"),
        ):
            if not _txt(g(campo)):
                f.append(nombre)
    elif not _txt(g("sitio_motivo_no_presencial")):
        f.append("el motivo por el que el trabajo no es presencial")
    if not _txt(g("contacto_sitio_nombre")):
        f.append("el encargado en sitio")
    if not _txt(g("contacto_sitio_telefono")) and not _txt(g("contacto_sitio_email")):
        f.append("telefono o correo del encargado")
    if g("receptor_tipo") in ("TERCERO", "OTRO") and not _txt(g("receptor_nombre")):
        f.append("el nombre de quien recibe la instalacion")
    if not g("fecha_fin_estimada"):
        f.append("la fecha estimada de fin")
    if not g("horario_por_coordinar") and not (
        g("horario_inicio") and g("horario_fin") and (g("dias_autorizados") or [])
    ):
        f.append("el horario autorizado (o marque «por coordinar»)")
    tipos = g("tipos_trabajo") or []
    if not tipos:
        f.append("el tipo de trabajo")
    elif "OTRO" in tipos and not _txt(g("tipo_trabajo_otro")):
        f.append("la descripcion del otro tipo de trabajo")
    modalidad = g("modalidad_trabajo")
    if not modalidad:
        f.append("la modalidad de trabajo (normal o alturas)")
    elif modalidad in cat.MODALIDADES_CON_ALTURAS and not _txt(g("condiciones_alturas")):
        f.append("las condiciones del trabajo en alturas")
    req = g("requiere_permisos_especiales")
    if req is None:
        f.append("si requiere permisos especiales (si o no)")
    elif req:
        permisos = g("permisos_especiales") or []
        if not permisos:
            f.append("los permisos especiales requeridos")
        elif "OTRO" in permisos and not _txt(g("permiso_otro")):
            f.append("la descripcion del otro permiso")
    return f


def cambio_de_campos(proyecto, data) -> dict:
    """{campo: {antes, despues}} de los campos versionados que `data` realmente modifica."""
    cambios = {}
    for c in CAMPOS_VERSIONADOS:
        if c in data and data[c] != getattr(proyecto, c, None):
            cambios[c] = {
                "antes": _serializable(getattr(proyecto, c, None)),
                "despues": _serializable(data[c]),
            }
    return cambios


def bloquear_si_confirmado(proyecto, data) -> None:
    """Confirmado el alcance, un PATCH normal no lo modifica: va por `registrar_cambio`."""
    solo_alcance = {k: v for k, v in data.items() if k in CAMPOS_ALCANCE}
    if proyecto.alcance_version and cambio_de_campos(proyecto, solo_alcance):
        raise ValidationError(
            {
                "detail": (
                    "El alcance ya esta confirmado: los cambios se registran con motivo y "
                    "version en POST alcance-cambio/."
                ),
                "error": "alcance_confirmado",
            }
        )


@transaction.atomic
def confirmar_linea_base(proyecto, usuario=None) -> AlcanceProyectoVersion:
    """Version 1 (linea base) al pasar a Planeacion. Idempotente."""
    existente = proyecto.versiones_alcance.filter(version=1).first()
    if existente:
        return existente
    ahora = timezone.now()
    version = AlcanceProyectoVersion.objects.create(
        proyecto=proyecto,
        version=1,
        tipo_cambio="CONFIRMACION",
        motivo="Confirmacion del alcance al pasar a Planeacion.",
        usuario=usuario,
        contenido=contenido(proyecto),
    )
    proyecto.alcance_version = 1
    proyecto.alcance_confirmado_en = ahora
    proyecto.save(update_fields=["alcance_version", "alcance_confirmado_en", "updated_at"])
    return version


@transaction.atomic
def registrar_cambio(proyecto, data, tipo_cambio, motivo, referencia="", usuario=None):
    """Aplica un cambio al alcance ya confirmado y deja una version nueva con antes/despues."""
    if not proyecto.alcance_version:
        raise ValidationError(
            {
                "detail": "El alcance aun no esta confirmado; editelo directamente en la Fase 1.",
                "error": "alcance_sin_confirmar",
            }
        )
    proyecto = Proyecto.objects.select_for_update().get(pk=proyecto.pk)
    if tipo_cambio not in cat.codigos(cat.TIPOS_CAMBIO_ALCANCE) or tipo_cambio == "CONFIRMACION":
        raise ValidationError({"tipo_cambio": "Tipo de cambio no valido."})
    if not _txt(motivo):
        raise ValidationError({"motivo": "El motivo del cambio es obligatorio."})
    if tipo_cambio in cat.TIPOS_CAMBIO_CON_REFERENCIA and not _txt(referencia):
        raise ValidationError(
            {"referencia_aprobacion": "Indique la referencia de la aprobacion del cliente."}
        )
    datos = {k: v for k, v in data.items() if k in CAMPOS_VERSIONADOS}
    validar_datos(proyecto, datos)
    cambios = cambio_de_campos(proyecto, datos)
    if not cambios:
        raise ValidationError({"detail": "No hay cambios respecto al alcance vigente."})
    for campo in cambios:
        setattr(proyecto, campo, datos[campo])
    pendientes = faltantes(proyecto)
    if pendientes:
        raise ValidationError(
            {
                "detail": f"El alcance no puede quedar incompleto: falta {', '.join(pendientes)}.",
                "error": "alcance_incompleto",
            }
        )
    nueva = proyecto.alcance_version + 1
    proyecto.alcance_version = nueva
    proyecto.save(update_fields=[*cambios, "alcance_version", "updated_at"])
    return AlcanceProyectoVersion.objects.create(
        proyecto=proyecto,
        version=nueva,
        tipo_cambio=tipo_cambio,
        motivo=_txt(motivo),
        referencia_aprobacion=_txt(referencia),
        usuario=usuario,
        cambios=cambios,
        contenido=contenido(proyecto),
    )
