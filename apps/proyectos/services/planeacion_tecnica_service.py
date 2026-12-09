"""Fase 2: visita tecnica y planeacion de preinstalacion (lote 1).

La cotizacion es lo VENDIDO; aqui se documenta lo VERIFICADO en campo. Reglas de este servicio:
- Nada modifica la cotizacion ni el alcance de la Fase 1: las diferencias se calculan, se muestran
  y una persona las aprueba o rechaza con motivo.
- Sin precios: cantidades y enlaces (UUID) a la cotizacion/solicitud de compra de origen.
- El acta es una foto fija (sin fechas de calculo ni valores) de lo planeado; si despues cambia la
  visita, los recursos, las diferencias, los pendientes o el checklist, el acta aprobada deja de
  ser vigente y hay que generar y aprobar otra.
- El gate PLANEACION->EJECUCION lo agrega `bloqueos()`, en SUMA al checklist SST; la plantilla del
  tipo de servicio puede desactivarlo (`planeacion_exige_visita_acta`).
"""

from decimal import Decimal, InvalidOperation

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import (
    ActaPreinstalacion,
    DiferenciaPlaneacionProyecto,
    PendientePlaneacionProyecto,
    PuntoInstalacionProyecto,
    RecursoPlaneadoProyecto,
    VisitaAdjunto,
    VisitaTecnicaProyecto,
    ZonaAdjunto,
    ZonaInstalacionProyecto,
)

Estado = DiferenciaPlaneacionProyecto.Estado
TipoDif = DiferenciaPlaneacionProyecto.Tipo

# Tipos de item de la cotizacion que son "recursos a verificar" (la mano de obra/servicios no).
TIPOS_COTIZADOS_VERIFICABLES = ("PRODUCTO", "MATERIAL")
TIPO_RECURSO_POR_COTIZADO = {"PRODUCTO": "EQUIPO", "MATERIAL": "MATERIAL"}

EXT_ADJUNTO = {
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".pdf": (b"%PDF-",),
}
TAMANO_MAX_ADJUNTO = 10 * 1024 * 1024


def _borrar_archivo(archivo) -> None:
    """Quita el archivo del disco; si el sistema lo tiene tomado, el registro se borra igual
    (un archivo suelto no es un dato del negocio)."""
    try:
        archivo.delete(save=False)
    except OSError:
        pass


def _editable(proyecto) -> None:
    if proyecto.fase_actual in ("EJECUCION", "CIERRE"):
        raise ValidationError(
            {
                "detail": "La planeacion ya fue aprobada: es de solo consulta.",
                "error": "campo_fuera_de_fase",
            }
        )


def _txt(v) -> str:
    return (v or "").strip() if isinstance(v, str) else ("" if v is None else str(v))


def _fecha(valor, campo):
    if valor in (None, ""):
        return None
    if hasattr(valor, "isoformat"):
        return valor
    from django.utils.dateparse import parse_date

    try:
        f = parse_date(str(valor))
    except ValueError:
        f = None
    if f is None:
        raise ValidationError({campo: "Fecha no valida (use AAAA-MM-DD)."})
    return f


def _cantidad(valor, campo="cantidad_requerida") -> Decimal:
    try:
        c = Decimal(str(valor))
    except InvalidOperation, ValueError, TypeError:
        raise ValidationError({campo: "Cantidad no valida."}) from None
    if c <= 0 or c > Decimal("9999999999"):
        raise ValidationError({campo: "La cantidad debe ser mayor que cero."})
    return c.quantize(Decimal("0.01"))


# ------------------------------------------------------------------ visitas
CAMPOS_VISITA = (
    "fecha_visita",
    "tecnico_id",
    "tecnico_nombre",
    "asistentes",
    "hallazgos",
    "cond_energia",
    "cond_conectividad",
    "cond_obra_civil",
    "cond_acceso",
)


class VisitaService:
    @staticmethod
    @transaction.atomic
    def guardar(proyecto, data: dict, visita=None):
        _editable(proyecto)
        if visita is None:
            visita = VisitaTecnicaProyecto(proyecto=proyecto)
        for campo in CAMPOS_VISITA:
            if campo in data:
                valor = data[campo]
                if campo == "fecha_visita":
                    valor = _fecha(valor, campo)
                elif campo == "tecnico_id":
                    valor = int(valor) if str(valor or "").isdigit() else None
                else:
                    valor = _txt(valor)
                setattr(visita, campo, valor)
        visita.save()
        return visita

    @staticmethod
    def faltantes_para_realizar(visita) -> list[str]:
        f = []
        if not visita.fecha_visita:
            f.append("la fecha de la visita")
        if not _txt(visita.tecnico_nombre):
            f.append("el tecnico que visito")
        if not _txt(visita.hallazgos):
            f.append("los hallazgos")
        if not visita.adjuntos.exists():
            f.append("al menos una fotografia o plano")
        return f

    @staticmethod
    @transaction.atomic
    def marcar_realizada(proyecto, visita):
        _editable(proyecto)
        faltan = VisitaService.faltantes_para_realizar(visita)
        if faltan:
            raise ValidationError(
                {
                    "detail": f"Para registrar la visita como realizada falta: {', '.join(faltan)}.",
                    "error": "visita_incompleta",
                }
            )
        visita.estado = VisitaTecnicaProyecto.Estado.REALIZADA
        visita.realizada_en = timezone.now()
        visita.save(update_fields=["estado", "realizada_en", "updated_at"])
        return visita

    @staticmethod
    def validar_adjunto(archivo) -> str:
        nombre = (archivo.name or "").lower()
        ext = next((e for e in EXT_ADJUNTO if nombre.endswith(e)), None)
        if ext is None:
            raise ValidationError({"archivo": "Solo se aceptan JPG, PNG o PDF."})
        if archivo.size > TAMANO_MAX_ADJUNTO:
            raise ValidationError({"archivo": "El archivo excede 10 MB."})
        archivo.seek(0)
        cabecera = archivo.read(8)
        archivo.seek(0)
        if not any(cabecera.startswith(f) for f in EXT_ADJUNTO[ext]):
            raise ValidationError(
                {"archivo": "El contenido del archivo no corresponde a su extension."}
            )
        return ext

    @staticmethod
    @transaction.atomic
    def agregar_adjunto(proyecto, visita, archivo, zona="", descripcion=""):
        _editable(proyecto)
        VisitaService.validar_adjunto(archivo)
        return VisitaAdjunto.objects.create(
            visita=visita,
            archivo=archivo,
            nombre=(archivo.name or "")[:200],
            zona=_txt(zona)[:150],
            descripcion=_txt(descripcion)[:300],
        )

    @staticmethod
    @transaction.atomic
    def quitar_adjunto(proyecto, adjunto):
        _editable(proyecto)
        _borrar_archivo(adjunto.archivo)
        adjunto.delete()


# ------------------------------------------------------------------ recursos
class RecursoService:
    @staticmethod
    def _validar(proyecto, data: dict, parcial: bool) -> dict:
        R = RecursoPlaneadoProyecto
        limpio = {}
        if not parcial or "tipo" in data:
            if data.get("tipo") not in R.Tipo.values:
                raise ValidationError({"tipo": "Tipo no valido (MATERIAL, EQUIPO o HERRAMIENTA)."})
            limpio["tipo"] = data["tipo"]
        if not parcial or "descripcion" in data:
            if not _txt(data.get("descripcion")):
                raise ValidationError({"descripcion": "La descripcion es obligatoria."})
            limpio["descripcion"] = _txt(data["descripcion"])[:250]
        if not parcial or "cantidad_requerida" in data:
            limpio["cantidad_requerida"] = _cantidad(data.get("cantidad_requerida"))
        if "disponibilidad" in data:
            if data["disponibilidad"] not in R.Disponibilidad.values:
                raise ValidationError({"disponibilidad": "Disponibilidad no valida."})
            limpio["disponibilidad"] = data["disponibilidad"]
        for campo, largo in (("unidad", 30), ("observaciones", 300)):
            if campo in data:
                limpio[campo] = _txt(data[campo])[:largo]
        if "cotizacion_item_uuid" in data:
            uid = data["cotizacion_item_uuid"] or None
            if uid:
                item = RecursoService._item_cotizacion(proyecto, uid)
                if item is None:
                    raise ValidationError(
                        {
                            "cotizacion_item_uuid": "El item no pertenece a la cotizacion vinculada "
                            "de este proyecto (o no es un material/equipo)."
                        }
                    )
            limpio["cotizacion_item_uuid"] = uid
        if "requisicion_uuid" in data:
            uid = data["requisicion_uuid"] or None
            if uid and RecursoService._requisicion(uid) is None:
                raise ValidationError({"requisicion_uuid": "La solicitud de compra no existe."})
            limpio["requisicion_uuid"] = uid
        return limpio

    @staticmethod
    def _items_cotizacion(proyecto):
        if not proyecto.cotizacion_id:
            return []
        return list(
            proyecto.cotizacion.items.filter(tipo_item__in=TIPOS_COTIZADOS_VERIFICABLES).order_by(
                "orden", "id"
            )
        )

    @staticmethod
    def _item_cotizacion(proyecto, uid):
        return next(
            (i for i in RecursoService._items_cotizacion(proyecto) if str(i.uuid) == str(uid)), None
        )

    @staticmethod
    def _requisicion(uid):
        from apps.compras.requisiciones.models import RequisicionCompra

        try:
            return (
                RequisicionCompra.objects.filter(uuid=uid).only("uuid", "numero_documento").first()
            )
        except ValidationError, ValueError:
            return None

    @staticmethod
    @transaction.atomic
    def crear(proyecto, data: dict):
        _editable(proyecto)
        limpio = RecursoService._validar(proyecto, data, parcial=False)
        return RecursoPlaneadoProyecto.objects.create(proyecto=proyecto, **limpio)

    @staticmethod
    @transaction.atomic
    def actualizar(proyecto, recurso, data: dict):
        _editable(proyecto)
        for k, v in RecursoService._validar(proyecto, data, parcial=True).items():
            setattr(recurso, k, v)
        recurso.save()
        return recurso

    @staticmethod
    @transaction.atomic
    def eliminar(proyecto, recurso):
        _editable(proyecto)
        recurso.delete()


# ---------------------------------------------------------------- diferencias
class DiferenciaService:
    @staticmethod
    def calcular(proyecto) -> list[dict]:
        """Diferencias entre lo cotizado y lo verificado. Solo si hay cotizacion vinculada."""
        if not proyecto.cotizacion_id:
            return []
        items = RecursoService._items_cotizacion(proyecto)
        por_item = {str(i.uuid): i for i in items}
        recursos = list(proyecto.recursos_planeados.exclude(tipo="HERRAMIENTA"))
        verificado_por_item: dict[str, Decimal] = {}
        diffs = []
        for r in recursos:
            uid = str(r.cotizacion_item_uuid) if r.cotizacion_item_uuid else None
            if uid and uid in por_item:
                verificado_por_item[uid] = (
                    verificado_por_item.get(uid, Decimal("0")) + r.cantidad_requerida
                )
            elif not uid:
                diffs.append(
                    {
                        "clave": f"NUEVO:{r.uuid}",
                        "tipo": TipoDif.NUEVO,
                        "descripcion": r.descripcion,
                        "cantidad_cotizada": None,
                        "cantidad_verificada": r.cantidad_requerida,
                        "cotizacion_item_uuid": None,
                        "recurso_uuid": r.uuid,
                    }
                )
        for uid, item in por_item.items():
            cot = item.cantidad
            ver = verificado_por_item.get(uid)
            if ver is None:
                diffs.append(
                    {
                        "clave": f"SIN_VERIFICAR:{uid}",
                        "tipo": TipoDif.SIN_VERIFICAR,
                        "descripcion": item.descripcion or "",
                        "cantidad_cotizada": cot,
                        "cantidad_verificada": None,
                        "cotizacion_item_uuid": item.uuid,
                        "recurso_uuid": None,
                    }
                )
            elif ver != cot:
                diffs.append(
                    {
                        "clave": f"CANTIDAD:{uid}",
                        "tipo": TipoDif.CANTIDAD,
                        "descripcion": item.descripcion or "",
                        "cantidad_cotizada": cot,
                        "cantidad_verificada": ver,
                        "cotizacion_item_uuid": item.uuid,
                        "recurso_uuid": None,
                    }
                )
        return diffs

    @staticmethod
    @transaction.atomic
    def sincronizar(proyecto) -> list[DiferenciaPlaneacionProyecto]:
        """Deja la tabla igual al calculo: crea las nuevas, reinicia la decision de las que cambiaron
        de cantidades y borra las que ya no son diferencia. Nunca toca la cotizacion."""
        calculadas = {d["clave"]: d for d in DiferenciaService.calcular(proyecto)}
        existentes = {d.clave: d for d in proyecto.diferencias_planeacion.all()}
        for clave, fila in existentes.items():
            if clave not in calculadas:
                fila.delete()
        for clave, d in calculadas.items():
            fila = existentes.get(clave)
            if fila is None:
                DiferenciaPlaneacionProyecto.objects.create(proyecto=proyecto, **d)
                continue
            cambio = (fila.cantidad_cotizada, fila.cantidad_verificada) != (
                d["cantidad_cotizada"],
                d["cantidad_verificada"],
            )
            fila.descripcion = d["descripcion"]
            fila.cantidad_cotizada = d["cantidad_cotizada"]
            fila.cantidad_verificada = d["cantidad_verificada"]
            if cambio:
                fila.estado = Estado.PENDIENTE
                fila.decision_motivo = ""
                fila.decidido_por = None
                fila.decidido_en = None
            fila.save()
        return list(proyecto.diferencias_planeacion.all())

    @staticmethod
    @transaction.atomic
    def decidir(proyecto, diferencia_uuid, estado, motivo, usuario=None):
        _editable(proyecto)
        if estado not in (Estado.APROBADA, Estado.RECHAZADA):
            raise ValidationError({"estado": "Use APROBADA o RECHAZADA."})
        if not _txt(motivo):
            raise ValidationError({"motivo": "El motivo de la decision es obligatorio."})
        DiferenciaService.sincronizar(proyecto)
        dif = proyecto.diferencias_planeacion.filter(uuid=diferencia_uuid).first()
        if dif is None:
            raise ValidationError({"detail": "La diferencia ya no existe: actualice la pantalla."})
        dif.estado = estado
        dif.decision_motivo = _txt(motivo)
        dif.decidido_por = usuario
        dif.decidido_en = timezone.now()
        dif.save()
        return dif


# ----------------------------------------------------------------- pendientes
class PendienteService:
    @staticmethod
    @transaction.atomic
    def crear(proyecto, data: dict):
        _editable(proyecto)
        if not _txt(data.get("descripcion")):
            raise ValidationError({"descripcion": "La descripcion es obligatoria."})
        return PendientePlaneacionProyecto.objects.create(
            proyecto=proyecto,
            descripcion=_txt(data["descripcion"])[:300],
            responsable=_txt(data.get("responsable"))[:150],
            fecha_limite=_fecha(data.get("fecha_limite"), "fecha_limite"),
            critico=bool(data.get("critico", False)),
        )

    @staticmethod
    @transaction.atomic
    def actualizar(proyecto, pendiente, data: dict):
        _editable(proyecto)
        P = PendientePlaneacionProyecto
        if "estado" in data:
            if data["estado"] not in P.Estado.values:
                raise ValidationError({"estado": "Estado no valido."})
            pendiente.estado = data["estado"]
        if "descripcion" in data:
            if not _txt(data["descripcion"]):
                raise ValidationError({"descripcion": "La descripcion es obligatoria."})
            pendiente.descripcion = _txt(data["descripcion"])[:300]
        for campo, largo in (("responsable", 150),):
            if campo in data:
                setattr(pendiente, campo, _txt(data[campo])[:largo])
        if "fecha_limite" in data:
            pendiente.fecha_limite = _fecha(data["fecha_limite"], "fecha_limite")
        if "critico" in data:
            pendiente.critico = bool(data["critico"])
        pendiente.save()
        return pendiente

    @staticmethod
    @transaction.atomic
    def eliminar(proyecto, pendiente):
        _editable(proyecto)
        pendiente.delete()


# ---------------------------------------------------------------------- diseno
def _n(d: Decimal) -> str:
    return format(d.normalize(), "f")


def _decimal_opcional(valor, campo, maximo):
    if valor in (None, ""):
        return None
    try:
        v = Decimal(str(valor))
    except InvalidOperation, ValueError, TypeError:
        raise ValidationError({campo: "Numero no valido."}) from None
    if v < 0 or v > maximo:
        raise ValidationError({campo: f"Debe estar entre 0 y {maximo}."})
    return v.quantize(Decimal("0.01"))


class DisenoService:
    """Zonas del sitio, puntos (dispositivo + ubicacion exacta) y planos/fotos por zona."""

    @staticmethod
    @transaction.atomic
    def guardar_zona(proyecto, data: dict, zona=None):
        _editable(proyecto)
        if zona is None:
            if not _txt(data.get("nombre")):
                raise ValidationError({"nombre": "El nombre de la zona es obligatorio."})
            zona = ZonaInstalacionProyecto(proyecto=proyecto)
        if "nombre" in data:
            if not _txt(data["nombre"]):
                raise ValidationError({"nombre": "El nombre de la zona es obligatorio."})
            zona.nombre = _txt(data["nombre"])[:150]
        for campo, largo in (("ubicacion", 250), ("condiciones", None), ("observaciones", None)):
            if campo in data:
                zona.__setattr__(campo, _txt(data[campo])[:largo] if largo else _txt(data[campo]))
        if "altura_trabajo_m" in data:
            zona.altura_trabajo_m = _decimal_opcional(
                data["altura_trabajo_m"], "altura_trabajo_m", Decimal("999")
            )
        zona.save()
        return zona

    @staticmethod
    @transaction.atomic
    def eliminar_zona(proyecto, zona):
        _editable(proyecto)
        for adj in zona.adjuntos.all():
            _borrar_archivo(adj.archivo)
        zona.delete()

    @staticmethod
    def _item_valido(proyecto, uid):
        if not uid:
            return None
        if RecursoService._item_cotizacion(proyecto, uid) is None:
            raise ValidationError(
                {
                    "cotizacion_item_uuid": "El item no pertenece a la cotizacion vinculada "
                    "de este proyecto (o no es un material/equipo)."
                }
            )
        return uid

    @staticmethod
    @transaction.atomic
    def guardar_punto(proyecto, zona, data: dict, punto=None):
        _editable(proyecto)
        if punto is None:
            if not _txt(data.get("descripcion")):
                raise ValidationError({"descripcion": "Indique el dispositivo o elemento."})
            punto = PuntoInstalacionProyecto(zona=zona)
        if "descripcion" in data:
            if not _txt(data["descripcion"]):
                raise ValidationError({"descripcion": "Indique el dispositivo o elemento."})
            punto.descripcion = _txt(data["descripcion"])[:250]
        if "cantidad" in data or punto.pk is None:
            punto.cantidad = _cantidad(data.get("cantidad", 1), "cantidad")
        for campo, largo in (("ubicacion_exacta", 300), ("notas", 300)):
            if campo in data:
                setattr(punto, campo, _txt(data[campo])[:largo])
        if "cotizacion_item_uuid" in data:
            punto.cotizacion_item_uuid = DisenoService._item_valido(
                proyecto, data["cotizacion_item_uuid"] or None
            )
        punto.save()
        return punto

    @staticmethod
    @transaction.atomic
    def eliminar_punto(proyecto, punto):
        _editable(proyecto)
        punto.delete()

    @staticmethod
    @transaction.atomic
    def agregar_adjunto(proyecto, zona, archivo, descripcion=""):
        _editable(proyecto)
        VisitaService.validar_adjunto(archivo)
        return ZonaAdjunto.objects.create(
            zona=zona,
            archivo=archivo,
            nombre=(archivo.name or "")[:200],
            descripcion=_txt(descripcion)[:300],
        )

    @staticmethod
    @transaction.atomic
    def quitar_adjunto(proyecto, adjunto):
        _editable(proyecto)
        _borrar_archivo(adjunto.archivo)
        adjunto.delete()

    @staticmethod
    def alertas(proyecto) -> list[str]:
        """Cobertura del diseno frente a lo verificado: INFORMATIVO (no bloquea)."""
        zonas = list(proyecto.zonas_instalacion.prefetch_related("puntos"))
        if not zonas:
            return []
        puntos: dict[str, Decimal] = {}
        for z in zonas:
            for p in z.puntos.all():
                if p.cotizacion_item_uuid:
                    k = str(p.cotizacion_item_uuid)
                    puntos[k] = puntos.get(k, Decimal("0")) + p.cantidad
        verificado: dict[str, Decimal] = {}
        for r in proyecto.recursos_planeados.exclude(cotizacion_item_uuid=None):
            k = str(r.cotizacion_item_uuid)
            verificado[k] = verificado.get(k, Decimal("0")) + r.cantidad_requerida
        alertas = []
        for item in RecursoService._items_cotizacion(proyecto):
            k = str(item.uuid)
            ub, ver = puntos.get(k, Decimal("0")), verificado.get(k)
            if ub > 0 and ver is not None and ub != ver:
                alertas.append(
                    f"{item.descripcion}: {_n(ub)} ubicado(s) en el diseno y {_n(ver)} verificado(s) en recursos."
                )
            elif ub == 0 and ver is not None and item.tipo_item == "PRODUCTO":
                alertas.append(
                    f"{item.descripcion}: equipo verificado que aun no esta ubicado en el diseno."
                )
        return alertas

    @staticmethod
    def bloqueos(proyecto) -> list[str]:
        zonas = list(proyecto.zonas_instalacion.prefetch_related("puntos"))
        if not zonas:
            return ["Falta el diseno de instalacion: registre al menos una zona con sus puntos."]
        vacias = [z.nombre for z in zonas if not z.puntos.all()]
        if vacias:
            return [f"Hay zonas sin puntos de instalacion: {', '.join(vacias)}."]
        return []

    @staticmethod
    def contenido(proyecto) -> dict:
        return {
            "zonas": [
                {
                    "nombre": z.nombre,
                    "ubicacion": z.ubicacion,
                    "condiciones": z.condiciones,
                    "altura_m": str(z.altura_trabajo_m) if z.altura_trabajo_m is not None else "",
                    "observaciones": z.observaciones,
                    "puntos": [
                        {
                            "descripcion": p.descripcion,
                            "cantidad": str(p.cantidad),
                            "ubicacion": p.ubicacion_exacta,
                            "notas": p.notas,
                            "cotizacion_item_uuid": str(p.cotizacion_item_uuid or ""),
                        }
                        for p in z.puntos.all()
                    ],
                    "adjuntos": [
                        {"nombre": a.nombre, "descripcion": a.descripcion} for a in z.adjuntos.all()
                    ],
                }
                for z in proyecto.zonas_instalacion.prefetch_related("puntos", "adjuntos")
            ],
            "alertas": DisenoService.alertas(proyecto),
        }


# ----------------------------------------------------------------------- acta
class ActaService:
    @staticmethod
    def visita_vigente(proyecto):
        return (
            proyecto.visitas_tecnicas.filter(estado="REALIZADA")
            .order_by("-fecha_visita", "-id")
            .first()
        )

    @staticmethod
    def contenido_actual(proyecto) -> dict:
        """Lo que diria el acta HOY. Determinista y sin precios (se compara con el acta guardada)."""
        from .planeacion_service import ChecklistPlaneacionService

        visita = ActaService.visita_vigente(proyecto)
        cot = proyecto.cotizacion if proyecto.cotizacion_id else None
        checklist = ChecklistPlaneacionService.obtener_o_crear(proyecto)
        requis = {}
        for r in proyecto.recursos_planeados.all():
            if r.requisicion_uuid and str(r.requisicion_uuid) not in requis:
                rq = RecursoService._requisicion(r.requisicion_uuid)
                requis[str(r.requisicion_uuid)] = rq.numero_documento if rq else ""
        items_cot = {str(i.uuid): i for i in RecursoService._items_cotizacion(proyecto)}
        return {
            "proyecto": {
                "uuid": str(proyecto.uuid),
                "codigo": proyecto.codigo or "",
                "nombre": proyecto.nombre,
                "cliente": proyecto.cliente_nombre or "",
            },
            "alcance": {
                "version": proyecto.alcance_version,
                "descripcion": proyecto.alcance_vendido or "",
                "actividades": proyecto.actividades_comprometidas or "",
                "exclusiones": proyecto.exclusiones or "",
                "criterios_aceptacion": proyecto.criterios_aceptacion or "",
                "direccion": proyecto.sitio_direccion or "",
                "municipio": proyecto.sitio_municipio or "",
                "contacto": proyecto.contacto_sitio_nombre or "",
                "inicio": str(proyecto.fecha_inicio or ""),
                "fin": str(proyecto.fecha_fin_estimada or ""),
            },
            "cotizacion": (
                {"uuid": str(cot.uuid), "numero": cot.numero_cotizacion or ""} if cot else None
            ),
            "visita": (
                {
                    "uuid": str(visita.uuid),
                    "fecha": str(visita.fecha_visita or ""),
                    "tecnico": visita.tecnico_nombre,
                    "asistentes": visita.asistentes,
                    "hallazgos": visita.hallazgos,
                    "energia": visita.cond_energia,
                    "conectividad": visita.cond_conectividad,
                    "obra_civil": visita.cond_obra_civil,
                    "acceso": visita.cond_acceso,
                    "adjuntos": [
                        {"nombre": a.nombre, "zona": a.zona, "descripcion": a.descripcion}
                        for a in visita.adjuntos.all()
                    ],
                }
                if visita
                else None
            ),
            "diseno": DisenoService.contenido(proyecto),
            "recursos": [
                {
                    "uuid": str(r.uuid),
                    "tipo": r.tipo,
                    "descripcion": r.descripcion,
                    "cantidad": str(r.cantidad_requerida),
                    "unidad": r.unidad,
                    "disponibilidad": r.disponibilidad,
                    "cotizado": (
                        str(items_cot[str(r.cotizacion_item_uuid)].cantidad)
                        if r.cotizacion_item_uuid and str(r.cotizacion_item_uuid) in items_cot
                        else None
                    ),
                    "cotizacion_item_uuid": str(r.cotizacion_item_uuid or ""),
                    "requisicion_uuid": str(r.requisicion_uuid or ""),
                    "requisicion_numero": requis.get(str(r.requisicion_uuid), ""),
                    "observaciones": r.observaciones,
                }
                for r in proyecto.recursos_planeados.all()
            ],
            "diferencias": [
                {
                    "tipo": d.tipo,
                    "descripcion": d.descripcion,
                    "cotizada": str(d.cantidad_cotizada) if d.cantidad_cotizada is not None else "",
                    "verificada": str(d.cantidad_verificada)
                    if d.cantidad_verificada is not None
                    else "",
                    "estado": d.estado,
                    "motivo": d.decision_motivo,
                }
                for d in proyecto.diferencias_planeacion.all()
            ],
            "pendientes": [
                {
                    "descripcion": p.descripcion,
                    "responsable": p.responsable,
                    "fecha_limite": str(p.fecha_limite or ""),
                    "critico": p.critico,
                    "estado": p.estado,
                }
                for p in proyecto.pendientes_planeacion.all()
            ],
            "ejecucion_seguridad": {
                "nivel_riesgo": checklist.nivel_riesgo_cliente,
                "personal": checklist.cantidad_personal,
                "alturas": checklist.requiere_alturas,
                "andamios": checklist.requiere_andamios,
                "escaleras": checklist.requiere_escaleras,
                "herramientas": checklist.herramientas_requeridas or "",
                "equipo": [
                    f"{a.nombre_colaborador} ({a.get_rol_display()})"
                    for a in proyecto.equipo_trabajo.filter(activo=True)
                ],
            },
        }

    @staticmethod
    def vigente(proyecto):
        return proyecto.actas_preinstalacion.filter(
            estado=ActaPreinstalacion.Estado.APROBADA
        ).first()

    @staticmethod
    @transaction.atomic
    def generar(proyecto, usuario=None):
        _editable(proyecto)
        if ActaService.visita_vigente(proyecto) is None:
            raise ValidationError(
                {
                    "detail": "Para generar el acta primero registre la visita tecnica como realizada.",
                    "error": "acta_sin_visita",
                }
            )
        DiferenciaService.sincronizar(proyecto)
        ultima = proyecto.actas_preinstalacion.order_by("-version").first()
        proyecto.actas_preinstalacion.filter(estado=ActaPreinstalacion.Estado.BORRADOR).update(
            estado=ActaPreinstalacion.Estado.REEMPLAZADA
        )
        return ActaPreinstalacion.objects.create(
            proyecto=proyecto,
            version=(ultima.version + 1) if ultima else 1,
            contenido=ActaService.contenido_actual(proyecto),
            generada_por=usuario,
        )

    @staticmethod
    def bloqueos_para_aprobar(proyecto) -> list[str]:
        razones = []
        if ActaService.visita_vigente(proyecto) is None:
            razones.append("Falta registrar la visita tecnica como realizada.")
        pend = proyecto.diferencias_planeacion.exclude(estado=Estado.APROBADA).count()
        if pend:
            razones.append(f"Hay {pend} diferencia(s) frente a la cotizacion sin aprobar.")
        crit = proyecto.pendientes_planeacion.filter(critico=True, estado="ABIERTO").count()
        if crit:
            razones.append(f"Hay {crit} pendiente(s) critico(s) abierto(s).")
        return razones

    @staticmethod
    @transaction.atomic
    def aprobar(proyecto, usuario=None):
        _editable(proyecto)
        DiferenciaService.sincronizar(proyecto)
        razones = ActaService.bloqueos_para_aprobar(proyecto)
        if razones:
            raise ValidationError(
                {
                    "detail": "No se puede aprobar el acta: " + " ".join(razones),
                    "error": "acta_no_aprobable",
                    "bloqueos": razones,
                }
            )
        acta = proyecto.actas_preinstalacion.filter(
            estado=ActaPreinstalacion.Estado.BORRADOR
        ).first()
        if acta is None:
            raise ValidationError(
                {"detail": "Genere el acta antes de aprobarla.", "error": "acta_sin_borrador"}
            )
        if acta.contenido != ActaService.contenido_actual(proyecto):
            raise ValidationError(
                {
                    "detail": "La planeacion cambio despues de generar el acta: genere una nueva.",
                    "error": "acta_desactualizada",
                }
            )
        proyecto.actas_preinstalacion.filter(estado=ActaPreinstalacion.Estado.APROBADA).update(
            estado=ActaPreinstalacion.Estado.REEMPLAZADA
        )
        acta.estado = ActaPreinstalacion.Estado.APROBADA
        acta.aprobada_por = usuario
        acta.aprobada_en = timezone.now()
        acta.save()
        pdf = ActaService.pdf_bytes(acta)
        if pdf:
            acta.pdf.save(f"acta_preinstalacion_v{acta.version}.pdf", ContentFile(pdf), save=True)
        return acta

    @staticmethod
    def pdf_bytes(acta) -> bytes | None:
        from io import BytesIO

        from django.template.loader import render_to_string
        from xhtml2pdf import pisa

        from apps.empresa.models import Empresa

        html = render_to_string(
            "proyectos/pdf/acta_preinstalacion.html",
            {"acta": acta, "c": acta.contenido, "empresa": Empresa.objects.first()},
        )
        salida = BytesIO()
        estado = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), salida, encoding="UTF-8")
        return salida.getvalue() if not estado.err else None


# ------------------------------------------------------------------ gate/resumen
class PlaneacionTecnicaService:
    @staticmethod
    def exigencias(proyecto) -> dict:
        """Que exige la plantilla del proyecto. Sin plantilla (proyectos anteriores) no se exige nada."""
        from .plantilla_service import reglas_de_snapshot

        reglas = reglas_de_snapshot(proyecto.plantilla_snapshot)
        if reglas is None:
            return {"visita_acta": False, "diseno": False}
        return {
            "visita_acta": reglas.flag("fases", "planeacion_exige_visita_acta"),
            "diseno": reglas.flag("fases", "planeacion_exige_diseno"),
        }

    @staticmethod
    def _bloqueos_visita_acta(proyecto) -> list[str]:
        razones = []
        if ActaService.visita_vigente(proyecto) is None:
            razones.append("Falta registrar la visita tecnica como realizada.")
        DiferenciaService.sincronizar(proyecto)
        pend = proyecto.diferencias_planeacion.exclude(estado=Estado.APROBADA).count()
        if pend:
            razones.append(f"Hay {pend} diferencia(s) frente a la cotizacion sin aprobar.")
        crit = proyecto.pendientes_planeacion.filter(critico=True, estado="ABIERTO").count()
        if crit:
            razones.append(f"Hay {crit} pendiente(s) critico(s) abierto(s).")
        acta = ActaService.vigente(proyecto)
        if acta is None:
            razones.append("Falta el acta de preinstalacion aprobada.")
        elif acta.contenido != ActaService.contenido_actual(proyecto):
            razones.append(
                "El acta aprobada quedo desactualizada: la planeacion cambio, genere y apruebe otra."
            )
        return razones

    @staticmethod
    def bloqueos(proyecto, solo_exigidos: bool = False) -> list[str]:
        """Lo que falta de la parte tecnica para pasar a Ejecucion (vacio = lista). Por defecto es
        informativo (todo lo que falta); con `solo_exigidos` solo lo que pide la plantilla."""
        exige = (
            PlaneacionTecnicaService.exigencias(proyecto)
            if solo_exigidos
            else {"visita_acta": True, "diseno": True}
        )
        razones = DisenoService.bloqueos(proyecto) if exige["diseno"] else []
        if exige["visita_acta"]:
            razones += PlaneacionTecnicaService._bloqueos_visita_acta(proyecto)
        return razones

    @staticmethod
    def validar_o_fallar(proyecto) -> None:
        razones = PlaneacionTecnicaService.bloqueos(proyecto, solo_exigidos=True)
        if razones:
            raise ValidationError(
                {
                    "detail": "El diseno, la visita tecnica y el acta de preinstalacion no estan listas.",
                    "error": "preinstalacion_incompleta",
                    "bloqueos_preinstalacion": razones,
                }
            )

    @staticmethod
    def resumen(proyecto) -> dict:
        """Todo lo que pinta el tablero, calculado aqui (nunca en JavaScript)."""
        diffs = DiferenciaService.sincronizar(proyecto)
        items_cot = {str(i.uuid): i for i in RecursoService._items_cotizacion(proyecto)}
        acta_vig = ActaService.vigente(proyecto)
        borrador = proyecto.actas_preinstalacion.filter(estado="BORRADOR").first()
        actual = ActaService.contenido_actual(proyecto)
        return {
            "editable": proyecto.fase_actual not in ("EJECUCION", "CIERRE"),
            "cotizacion": (
                {
                    "uuid": str(proyecto.cotizacion.uuid),
                    "numero": proyecto.cotizacion.numero_cotizacion,
                }
                if proyecto.cotizacion_id
                else None
            ),
            "items_cotizacion": [
                {
                    "uuid": str(u),
                    "descripcion": i.descripcion or "",
                    "cantidad": str(i.cantidad),
                    "tipo_item": i.tipo_item,
                }
                for u, i in items_cot.items()
            ],
            "visitas": [
                {
                    "uuid": str(v.uuid),
                    "estado": v.estado,
                    "fecha_visita": str(v.fecha_visita or ""),
                    "tecnico_nombre": v.tecnico_nombre,
                    "asistentes": v.asistentes,
                    "hallazgos": v.hallazgos,
                    "cond_energia": v.cond_energia,
                    "cond_conectividad": v.cond_conectividad,
                    "cond_obra_civil": v.cond_obra_civil,
                    "cond_acceso": v.cond_acceso,
                    "faltantes": VisitaService.faltantes_para_realizar(v)
                    if v.estado == "BORRADOR"
                    else [],
                    "adjuntos": [
                        {
                            "uuid": str(a.uuid),
                            "nombre": a.nombre,
                            "zona": a.zona,
                            "descripcion": a.descripcion,
                        }
                        for a in v.adjuntos.all()
                    ],
                }
                for v in proyecto.visitas_tecnicas.all()
            ],
            "zonas": [
                {
                    "uuid": str(z.uuid),
                    "nombre": z.nombre,
                    "ubicacion": z.ubicacion,
                    "condiciones": z.condiciones,
                    "altura_trabajo_m": str(z.altura_trabajo_m)
                    if z.altura_trabajo_m is not None
                    else "",
                    "observaciones": z.observaciones,
                    "puntos": [
                        {
                            "uuid": str(p.uuid),
                            "descripcion": p.descripcion,
                            "cantidad": str(p.cantidad),
                            "ubicacion_exacta": p.ubicacion_exacta,
                            "notas": p.notas,
                            "cotizacion_item_uuid": str(p.cotizacion_item_uuid or ""),
                        }
                        for p in z.puntos.all()
                    ],
                    "adjuntos": [
                        {"uuid": str(a.uuid), "nombre": a.nombre, "descripcion": a.descripcion}
                        for a in z.adjuntos.all()
                    ],
                }
                for z in proyecto.zonas_instalacion.prefetch_related("puntos", "adjuntos")
            ],
            "diseno_alertas": DisenoService.alertas(proyecto),
            "exigencias": PlaneacionTecnicaService.exigencias(proyecto),
            "recursos": actual["recursos"],
            "diferencias": [
                {
                    "uuid": str(d.uuid),
                    "tipo": d.tipo,
                    "tipo_display": d.get_tipo_display(),
                    "descripcion": d.descripcion,
                    "cantidad_cotizada": str(d.cantidad_cotizada)
                    if d.cantidad_cotizada is not None
                    else "",
                    "cantidad_verificada": str(d.cantidad_verificada)
                    if d.cantidad_verificada is not None
                    else "",
                    "estado": d.estado,
                    "decision_motivo": d.decision_motivo,
                }
                for d in diffs
            ],
            "pendientes": [
                {
                    "uuid": str(p.uuid),
                    "descripcion": p.descripcion,
                    "responsable": p.responsable,
                    "fecha_limite": str(p.fecha_limite or ""),
                    "critico": p.critico,
                    "estado": p.estado,
                }
                for p in proyecto.pendientes_planeacion.all()
            ],
            "acta": {
                "vigente": (
                    {
                        "uuid": str(acta_vig.uuid),
                        "version": acta_vig.version,
                        "aprobada_en": str(acta_vig.aprobada_en),
                    }
                    if acta_vig
                    else None
                ),
                "desactualizada": bool(acta_vig and acta_vig.contenido != actual),
                "borrador": (
                    {"uuid": str(borrador.uuid), "version": borrador.version} if borrador else None
                ),
                "bloqueos_para_aprobar": ActaService.bloqueos_para_aprobar(proyecto),
            },
            "bloqueos": PlaneacionTecnicaService.bloqueos(proyecto),
        }
