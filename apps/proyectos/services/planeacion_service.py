"""
Fase 2 del flujo de proyectos: Planeacion operativa, abastecimiento y SST.

Agrupa dos responsabilidades de la misma fase (mismo criterio que inicio_service.py):

- ChecklistPlaneacionService -- checklist operativo/documental/SST y su gate
  `PLANEACION -> EJECUCION` ("Aprobar planeacion e iniciar ejecucion").
- AbastecimientoService      -- matriz de abastecimiento (proveedor sugerido y costo a la fecha por
  item del presupuesto) y generacion de solicitudes de compra desde la planeacion.

Reglas de arquitectura: los imports hacia `compras`, `clientes`, `empresa` van DENTRO de las
funciones (architecture_audit R1: sin ciclos a nivel de modulo).
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db import transaction
from rest_framework.exceptions import ValidationError

_TWO = Decimal("0.01")

CAMPOS_CHECKLIST = (
    "nivel_riesgo_cliente",
    "cantidad_personal",
    "requiere_alturas",
    "requiere_andamios",
    "requiere_escaleras",
    "herramientas_requeridas",
    "pila_verificada",
    "permisos_alturas",
    "permisos_trabajo",
    "epp_completo",
    "escaleras_andamios",
    "ats_charla",
    "observaciones",
)


def _q(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(_TWO)


class ChecklistPlaneacionService:
    @staticmethod
    def obtener_o_crear(proyecto):
        from ..models import ChecklistPlaneacionProyecto

        checklist, _creado = ChecklistPlaneacionProyecto.objects.get_or_create(proyecto=proyecto)
        return checklist

    @staticmethod
    def actualizar(proyecto, data: dict):
        """Guarda parcialmente el checklist (boton "Guardar borrador"). Solo en Planeacion o antes
        de Ejecucion; despues de Planeacion el checklist es de consulta."""
        from ..models import ChecklistPlaneacionProyecto as C

        if proyecto.fase_actual in ("EJECUCION", "CIERRE"):
            raise ValidationError(
                {
                    "detail": "La planeacion ya fue aprobada: el checklist es de solo consulta.",
                    "error": "campo_fuera_de_fase",
                }
            )
        errores = {}
        validos_verif = {v for v, _ in C.Verificacion.choices}
        validos_riesgo = {v for v, _ in C.Riesgo.choices}
        verificables = {k for k, _ in C.ITEMS_VERIFICABLES}
        cambios = {}
        for campo in CAMPOS_CHECKLIST:
            if campo not in data:
                continue
            valor = data[campo]
            if campo in verificables and valor not in validos_verif:
                errores[campo] = "Valor no valido (PENDIENTE, CUMPLIDO o NO_APLICA)."
            elif campo == "nivel_riesgo_cliente" and valor not in validos_riesgo:
                errores[campo] = "Valor no valido (BAJO, MEDIO, ALTO o CRITICO)."
            elif campo == "cantidad_personal":
                try:
                    valor = int(valor)
                    if valor < 0:
                        raise ValueError
                except TypeError, ValueError:
                    errores[campo] = "Debe ser un entero mayor o igual a cero."
                    continue
            elif campo.startswith("requiere_") and not isinstance(valor, bool):
                errores[campo] = "Debe ser verdadero o falso."
            cambios[campo] = valor
        if errores:
            raise ValidationError(errores)
        checklist = ChecklistPlaneacionService.obtener_o_crear(proyecto)
        for campo, valor in cambios.items():
            setattr(checklist, campo, valor)
        checklist.save()
        return checklist

    @staticmethod
    def items_criticos(checklist) -> list[tuple[str, str]]:
        """(clave, etiqueta) de los items del checklist que son criticos para este proyecto."""
        etiquetas = dict(type(checklist).ITEMS_VERIFICABLES)
        claves = ["pila_verificada", "epp_completo", "ats_charla"]
        if checklist.requiere_alturas:
            claves.append("permisos_alturas")
        if checklist.requiere_andamios or checklist.requiere_escaleras:
            claves.append("escaleras_andamios")
        if checklist.nivel_riesgo_cliente in ("ALTO", "CRITICO"):
            claves.append("permisos_trabajo")
        return [(c, etiquetas[c]) for c in claves]

    @staticmethod
    def bloqueos(proyecto) -> list[str]:
        """Razones por las que la planeacion no puede aprobarse todavia (vacio = lista)."""
        from ..models import AsignacionPersonal, ChecklistPlaneacionProyecto

        razones = []
        checklist = ChecklistPlaneacionProyecto.objects.filter(proyecto=proyecto).first()
        if checklist is None:
            return ["Falta diligenciar el checklist de planeacion y SST."]

        if not proyecto.responsable_operativo_id:
            razones.append("Falta definir el responsable operativo.")
        tiene_personal = (
            checklist.cantidad_personal > 0
            or AsignacionPersonal.objects.filter(proyecto=proyecto).exists()
        )
        if not tiene_personal:
            razones.append("Falta definir la cantidad de personal o asignar personal al proyecto.")

        for clave, etiqueta in ChecklistPlaneacionService.items_criticos(checklist):
            if getattr(checklist, clave) == "PENDIENTE":
                razones.append(f"Checklist pendiente: {etiqueta}.")
        return razones

    @staticmethod
    def validar_o_fallar(proyecto):
        """Invocado desde `business_service.cambiar_fase_proyecto()` (PLANEACION -> EJECUCION)."""
        razones = ChecklistPlaneacionService.bloqueos(proyecto)
        if razones:
            raise ValidationError(
                {
                    "detail": "La planeacion no esta lista para iniciar la ejecucion.",
                    "error": "planeacion_incompleta",
                    "bloqueos_planeacion": razones,
                }
            )

    @staticmethod
    def a_dict(checklist) -> dict:
        data = {c: getattr(checklist, c) for c in CAMPOS_CHECKLIST}
        data["uuid"] = str(checklist.uuid)
        data["items"] = [
            {
                "clave": clave,
                "etiqueta": etiqueta,
                "estado": getattr(checklist, clave),
                "critico": any(
                    c == clave for c, _ in ChecklistPlaneacionService.items_criticos(checklist)
                ),
            }
            for clave, etiqueta in type(checklist).ITEMS_VERIFICABLES
        ]
        data["bloqueos_planeacion"] = ChecklistPlaneacionService.bloqueos(checklist.proyecto)
        return data


class AbastecimientoService:
    @staticmethod
    def matriz(proyecto) -> dict:
        """Items del presupuesto con proveedor sugerido, valor vendido vs costo a la fecha y la
        desviacion (semaforo por item). Solo lectura: el calculo vive aqui, no en JavaScript."""
        from apps.core.tipos_suministro import ETIQUETA_SUMINISTRO, evaluar_suministro
        from apps.proveedores.models import Proveedor

        lista = list(proyecto.items_presupuesto.all().order_by("categoria", "id"))
        # Una sola consulta: tipos de suministro de los proveedores sugeridos (aviso, nunca bloqueo).
        tipos_por_proveedor = dict(
            Proveedor.objects.filter(
                id__in={i.proveedor_asignado_id for i in lista if i.proveedor_asignado_id}
            ).values_list("id", "tipos_suministro")
        )
        items = []
        vendido_total = Decimal("0.00")
        estimado_total = Decimal("0.00")
        for it in lista:
            vendido = _q(it.subtotal)
            if it.costo_planeado_fecha is not None:
                estimado = _q(it.costo_planeado_fecha * it.cantidad)
            else:
                estimado = vendido
            desviacion = _q(estimado - vendido)
            if desviacion > 0:
                alerta = "ROJO"
            elif vendido and desviacion * -1 < vendido * Decimal("0.05"):
                alerta = "AMARILLO"
            else:
                alerta = "VERDE"
            vendido_total += vendido
            estimado_total += estimado
            suministro = (
                evaluar_suministro(it.categoria, tipos_por_proveedor.get(it.proveedor_asignado_id))
                if it.proveedor_asignado_id in tipos_por_proveedor
                else None
            )
            items.append(
                {
                    "uuid": str(it.uuid),
                    "categoria": it.categoria,
                    "categoria_display": it.get_categoria_display(),
                    "descripcion": it.descripcion,
                    "cantidad": str(it.cantidad),
                    "valor_vendido": str(vendido),
                    "costo_planeado_fecha": (
                        str(_q(it.costo_planeado_fecha))
                        if it.costo_planeado_fecha is not None
                        else None
                    ),
                    "costo_estimado_total": str(estimado),
                    "desviacion": str(desviacion),
                    "alerta": alerta,
                    "proveedor_id": it.proveedor_asignado_id,
                    "proveedor_nombre": it.proveedor_asignado_nombre,
                    "proveedor_suministro": suministro,
                    "proveedor_suministro_aviso": ETIQUETA_SUMINISTRO.get(suministro, ""),
                    "requisicion_uuid": str(it.requisicion_uuid) if it.requisicion_uuid else None,
                }
            )
        margen = None
        if vendido_total:
            margen = str(_q((vendido_total - estimado_total) / vendido_total * 100))
        if estimado_total > vendido_total:
            semaforo = "ROJO"
        elif vendido_total and (vendido_total - estimado_total) / vendido_total < Decimal("0.10"):
            semaforo = "AMARILLO"
        else:
            semaforo = "VERDE"
        return {
            "items": items,
            "valor_vendido_total": str(_q(vendido_total)),
            "costo_estimado_total": str(_q(estimado_total)),
            "margen_estimado_pct": margen,
            "semaforo": semaforo,
        }

    @staticmethod
    @transaction.atomic
    def actualizar_item(proyecto, item_uuid, data: dict):
        """Asigna proveedor sugerido y/o costo estimado a la fecha de un item del presupuesto."""
        if proyecto.fase_actual in ("EJECUCION", "CIERRE"):
            raise ValidationError(
                {
                    "detail": "El abastecimiento solo se edita en Planeacion.",
                    "error": "campo_fuera_de_fase",
                }
            )
        item = proyecto.items_presupuesto.select_for_update().filter(uuid=item_uuid).first()
        if item is None:
            raise ValidationError({"detail": "El item de presupuesto no existe en este proyecto."})
        if item.requisicion_uuid:
            raise ValidationError(
                {
                    "detail": "El item ya tiene una solicitud de compra generada y no se puede modificar."
                }
            )
        if "costo_planeado_fecha" in data:
            valor = data["costo_planeado_fecha"]
            if valor in (None, ""):
                item.costo_planeado_fecha = None
            else:
                try:
                    valor = Decimal(str(valor))
                except Exception as exc:
                    raise ValidationError({"costo_planeado_fecha": "Debe ser un numero."}) from exc
                if valor < 0:
                    raise ValidationError({"costo_planeado_fecha": "No puede ser negativo."})
                item.costo_planeado_fecha = valor
        if "proveedor_id" in data:
            proveedor_id = data["proveedor_id"] or None
            nombre = ""
            if proveedor_id:
                from apps.proveedores.models import Proveedor

                proveedor = Proveedor.objects.filter(id=proveedor_id).first()
                if proveedor is None:
                    raise ValidationError({"proveedor_id": "El proveedor no existe."})
                nombre = (
                    getattr(proveedor, "razon_social", None)
                    or getattr(proveedor, "nombre", "")
                    or str(proveedor)
                )
            item.proveedor_asignado_id = proveedor_id
            item.proveedor_asignado_nombre = nombre[:255]
        item.save()
        return item

    @staticmethod
    @transaction.atomic
    def generar_requisiciones_desde_planeacion(proyecto, items_uuids, usuario=None):
        """Crea las solicitudes de compra de los items seleccionados, una por proveedor sugerido
        (los items sin proveedor van juntos). Cada item queda marcado con su solicitud de compra para que
        no se duplique. Devuelve la lista de solicitudes de compra creadas."""
        from apps.clientes.models import Cliente
        from apps.compras.models import PlantillaOrdenCompra
        from apps.compras.requisiciones.models import RequisicionCompra
        from apps.compras.requisiciones.services.business_service import (
            RequisicionCompraBusinessService,
        )
        from apps.empresa.models import Sede

        if proyecto.fase_actual != "PLANEACION":
            raise ValidationError(
                {
                    "detail": "Las solicitudes de compra se generan desde la Planeacion.",
                    "error": "campo_fuera_de_fase",
                }
            )
        if not items_uuids:
            raise ValidationError({"detail": "Seleccione al menos un item del presupuesto."})

        items = list(proyecto.items_presupuesto.select_for_update().filter(uuid__in=items_uuids))
        if len(items) != len(set(map(str, items_uuids))):
            raise ValidationError({"detail": "Algun item no pertenece a este proyecto."})
        ya = [i.descripcion or str(i.uuid) for i in items if i.requisicion_uuid]
        if ya:
            raise ValidationError(
                {"detail": f"Estos items ya tienen requisicion: {', '.join(ya)}."}
            )

        cliente = (
            Cliente.objects.filter(id=proyecto.cliente_id).first() if proyecto.cliente_id else None
        )
        if cliente is None:
            raise ValidationError({"detail": "El proyecto no tiene un cliente valido."})
        plantilla = (
            PlantillaOrdenCompra.objects.filter(
                tipo_documento=PlantillaOrdenCompra.TipoDocumento.REQUISICION, vigente=True
            )
            .order_by("id")
            .first()
        )
        if plantilla is None:
            raise ValidationError(
                {"detail": "No hay una plantilla de numeracion vigente para requisiciones."}
            )
        sede = proyecto.sede or Sede.objects.order_by("id").first()

        grupos = defaultdict(list)
        for it in items:
            grupos[it.proveedor_asignado_id].append(it)

        fecha_necesidad = proyecto.fecha_inicio or date.today()
        hoy = date.today()
        if fecha_necesidad < hoy:
            fecha_necesidad = hoy

        creadas = []
        for _proveedor_id, grupo in grupos.items():
            nombre_prov = grupo[0].proveedor_asignado_nombre
            items_data = []
            for it in grupo:
                unitario = (
                    it.costo_planeado_fecha
                    if it.costo_planeado_fecha is not None
                    else it.valor_unitario
                )
                items_data.append(
                    {
                        "descripcion": (it.descripcion or it.get_categoria_display())[:255],
                        "tipo_item": "SERVICIO" if it.categoria == "MANO_OBRA" else "BIEN",
                        "categoria_recurso": it.categoria,
                        "cantidad_solicitada": it.cantidad,
                        "unidad_medida": "UND",
                        "valor_unitario_estimado": unitario,
                        "porcentaje_iva": 0,
                    }
                )
            data = {
                "plantilla": plantilla,
                "cliente": cliente,
                "proyecto": proyecto,
                "tipo": RequisicionCompra.Tipo.MIXTO,
                "fecha_necesidad": fecha_necesidad,
                "justificacion": (
                    f"Planeacion del proyecto {proyecto.codigo} - {proyecto.nombre}"
                    + (f" (proveedor sugerido: {nombre_prov})" if nombre_prov else "")
                ),
            }
            ok, resultado, codigo = RequisicionCompraBusinessService.crear_requisicion(
                data, items_data, sede, usuario
            )
            if not ok:
                detalle = resultado if isinstance(resultado, dict) else {"detail": str(resultado)}
                raise ValidationError(
                    {
                        "detail": detalle.get("message")
                        or detalle.get("detail")
                        or "No se pudo crear la solicitud de compra.",
                        "error": detalle.get("error", "requisicion_no_creada"),
                    }
                )
            for it in grupo:
                it.requisicion_uuid = resultado.uuid
                it.save(update_fields=["requisicion_uuid", "updated_at"])
            creadas.append(resultado)
        return creadas
