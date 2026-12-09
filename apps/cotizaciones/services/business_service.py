import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.clientes.models import Cliente
from apps.cotizaciones.configuracion.models import ConfiguracionCotizacion

from ..models import Cotizacion
from .crud_service import CotizacionCRUDService
from .item_service import CotizacionItemBusinessService
from .pdf_export_service import CotizacionPDFExportService
from .plantilla_service import GobernanzaCotizacion, reglas_de_snapshot, resolver, snapshot
from .totales import IVA_AIU_PCT, calcular_resumen

logger = logging.getLogger(__name__)


def _generar_pdf_sincronizado(cotizacion):
    """Genera PDF de forma sincrona despues de guardar cotizacion."""
    try:
        pdf_bytes = CotizacionPDFExportService.generar_pdf_publico(cotizacion)
        if pdf_bytes:
            logger.info(f"[PDF] Generado para cotizacion {cotizacion.uuid}")
            return pdf_bytes
        else:
            logger.warning(f"[PDF] Fallo generacion para cotizacion {cotizacion.uuid}")
    except Exception as e:
        logger.error(f"[PDF] Error generando PDF para {cotizacion.uuid}: {str(e)}", exc_info=True)


class CotizacionService:
    MONEY_Q = Decimal("0.01")
    HUNDRED = Decimal("100")

    # Datos del destinatario cuando no esta registrado como Cliente.
    CAMPOS_TERCERO = ("tercero_nombre", "tercero_documento", "tercero_email", "tercero_telefono")

    # COTIZACIONES-02: unica fuente de verdad de transiciones validas.
    # Reemplaza el mapa de 4 estados de COTIZACIONES-01 (mismo dia) --
    # ACEPTADA->APROBADA, CANCELADA->RECHAZADA, + ARCHIVADA nuevo (cierre
    # administrativo terminal). BORRADOR->ENVIADA solo ocurre via
    # generar_pdf_y_enviar() (gated por PDF exitoso, Fase 04) -- cambiar_estado()
    # la sigue validando aqui para que exista una unica fuente de verdad de
    # transiciones, pero el endpoint publico 'enviar/' esta reemplazado por
    # 'generar-pdf/'.
    TRANSICIONES_VALIDAS = {
        Cotizacion.Estado.BORRADOR: {Cotizacion.Estado.ENVIADA},
        Cotizacion.Estado.ENVIADA: {
            Cotizacion.Estado.BORRADOR,
            Cotizacion.Estado.APROBADA,
            Cotizacion.Estado.RECHAZADA,
        },
        Cotizacion.Estado.APROBADA: {Cotizacion.Estado.ARCHIVADA},
        Cotizacion.Estado.RECHAZADA: {Cotizacion.Estado.ARCHIVADA},
        Cotizacion.Estado.ARCHIVADA: set(),
    }

    @staticmethod
    def _to_decimal(value, field_name="value", default="0.00"):
        if value is None:
            return Decimal(default)
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError(f"Invalid decimal for {field_name}") from exc

    @staticmethod
    def _q(value):
        return value.quantize(CotizacionService.MONEY_Q, rounding=ROUND_HALF_UP)

    @classmethod
    def _get_payload_value(cls, datos, field_name, default_value):
        value = datos.get(field_name)
        if value is None:
            return default_value
        return value

    @staticmethod
    def get_configuracion(configuracion_input):
        if isinstance(configuracion_input, ConfiguracionCotizacion):
            return configuracion_input

        if not configuracion_input:
            configuracion = ConfiguracionCotizacion.objects.filter(es_activo=True).first()
            if not configuracion:
                configuracion = ConfiguracionCotizacion.objects.first()
            if not configuracion:
                configuracion = ConfiguracionCotizacion.objects.create(
                    nombre_configuracion="Perfil General",
                    es_activo=True,
                    dias_validez=15,
                    prefijo_secuencia="COT-",
                    sufijo_secuencia="",
                    semilla_inicial=1,
                    ultimo_numero=0,
                )
            return configuracion

        configuracion_id = int(configuracion_input)
        configuracion = ConfiguracionCotizacion.objects.filter(id=configuracion_id).first()
        if not configuracion:
            raise ValueError("configuracion not found")
        return configuracion

    @staticmethod
    def get_cliente(cliente_input):
        if not cliente_input:
            return None
        if isinstance(cliente_input, Cliente):
            return cliente_input

        cliente_id = int(cliente_input)
        cliente = Cliente.objects.filter(id=cliente_id).first()
        if not cliente:
            raise ValueError("cliente not found")
        return cliente

    CAMPOS_AIU = ("porcentaje_aiu_admin", "porcentaje_aiu_imprevistos", "porcentaje_aiu_utilidad")

    @classmethod
    def modalidad_aiu(cls, datos, instancia=None) -> bool:
        """`aplica_aiu` enviado; si no viene (clientes de la API previos a la marca) se deduce como
        siempre: algun % AIU final mayor que 0 (los de `datos` sobre los de la instancia). Sin % AIU
        en `datos`, editar conserva la modalidad de la instancia."""
        if datos.get("aplica_aiu") is not None:
            return bool(datos["aplica_aiu"])
        if instancia is not None and not any(c in datos for c in cls.CAMPOS_AIU):
            return bool(instancia.aplica_aiu)
        return any(
            Decimal(str((datos[c] if c in datos else getattr(instancia, c, 0)) or 0)) > 0
            for c in cls.CAMPOS_AIU
        )

    @staticmethod
    def _validar_vencimiento(emision, vencimiento):
        from rest_framework.exceptions import ValidationError

        if vencimiento < emision:
            raise ValidationError(
                {
                    "fecha_vencimiento": [
                        "«Válida hasta» no puede ser anterior a la fecha de emisión."
                    ]
                }
            )

    @classmethod
    def _build_header_fields(cls, configuracion, datos, reglas=None):
        dias_validez = int(getattr(configuracion, "dias_validez", 15) or 15)
        fecha_emision = cls._get_payload_value(datos, "fecha_emision", timezone.localdate())
        # El que escriba el usuario; sin el, emision + dias de validez del perfil
        fecha_vencimiento = cls._get_payload_value(datos, "fecha_vencimiento", None)
        if fecha_vencimiento:
            cls._validar_vencimiento(fecha_emision, fecha_vencimiento)
        else:
            fecha_vencimiento = fecha_emision + timedelta(days=dias_validez)

        tipo_default = getattr(configuracion, "tipo_cotizacion_default", "MIXTO")
        iva_default = getattr(configuracion, "iva_porcentaje_default", Decimal("19.00"))
        aiu_defecto = {"admin": 0, "imprevistos": 0, "utilidad": 0}
        if reglas is not None:  # los defaults de IVA y AIU son los de la plantilla del tipo
            iva_default = reglas.dec("impuestos", "iva_defecto_pct")
            for clave in aiu_defecto:
                aiu_defecto[clave] = reglas.dec("impuestos", f"aiu_{clave}_defecto_pct")

        campos = {
            "tipo_cotizacion": cls._get_payload_value(datos, "tipo_cotizacion", tipo_default),
            "fecha_emision": fecha_emision,
            "fecha_vencimiento": fecha_vencimiento,
            "porcentaje_aiu_admin": cls._to_decimal(
                datos.get(
                    "porcentaje_aiu_admin",
                    getattr(configuracion, "aiu_admin_default", aiu_defecto["admin"]),
                )
            ),
            "porcentaje_aiu_imprevistos": cls._to_decimal(
                datos.get(
                    "porcentaje_aiu_imprevistos",
                    getattr(configuracion, "aiu_imprevistos_default", aiu_defecto["imprevistos"]),
                )
            ),
            "porcentaje_aiu_utilidad": cls._to_decimal(
                datos.get(
                    "porcentaje_aiu_utilidad",
                    getattr(configuracion, "aiu_utilidad_default", aiu_defecto["utilidad"]),
                )
            ),
            "dias_totales": int(datos.get("dias_totales") or 1),
            "dias_infraestructura": int(datos.get("dias_infraestructura") or 0),
            "dias_instalacion": int(datos.get("dias_instalacion") or 0),
            "dias_configuracion": int(datos.get("dias_configuracion") or 0),
            "dias_pruebas": int(datos.get("dias_pruebas") or 0),
        }
        # Modalidad: la enviada; si no, la deducida de los % finales (incluidos los por defecto).
        campos["aplica_aiu"] = cls.modalidad_aiu(
            {"aplica_aiu": datos.get("aplica_aiu"), **{c: campos[c] for c in cls.CAMPOS_AIU}}
        )
        # Con AIU el IVA por defecto es el de la norma, diga lo que diga la plantilla o el perfil.
        if campos["aplica_aiu"]:
            iva_default = IVA_AIU_PCT
        campos["iva_porcentaje"] = cls._to_decimal(
            cls._get_payload_value(datos, "iva_porcentaje", iva_default)
        )
        return campos

    @classmethod
    @transaction.atomic
    def _sync_items(cls, cotizacion, items_data):
        """
        Sincroniza los items de la cotizacion (crea, actualiza o elimina).
        Matching: preferencia por uuid (si viene en payload), fallback a id.
        """

        # 1. Mapear items existentes por uuid y por id
        existing_by_uuid = {}
        existing_by_id = {}
        for item in cotizacion.items.all():
            existing_by_uuid[str(item.uuid)] = item
            existing_by_id[item.id] = item

        matched_pks = set()

        # 2. Procesar payload
        for item_data in items_data:
            item_uuid = str(item_data.get("uuid") or "")
            item_id = item_data.get("id")

            instance = None
            if item_uuid and item_uuid in existing_by_uuid:
                instance = existing_by_uuid[item_uuid]
            elif item_id and int(item_id) in existing_by_id:
                instance = existing_by_id[int(item_id)]

            if instance:
                matched_pks.add(instance.pk)
                CotizacionItemBusinessService.registrar(
                    item_data, instance=instance, recalcular=False
                )
            else:
                item_data["cotizacion"] = cotizacion
                new_item = CotizacionItemBusinessService.registrar(item_data, recalcular=False)
                matched_pks.add(new_item.pk)

        # 3. Eliminar remanentes (items que no vinieron en el payload)
        for item in list(existing_by_id.values()):
            if item.pk not in matched_pks:
                CotizacionItemBusinessService.eliminar_item(item, recalcular=False)

        # N+1 real corregido (auditoria de modernizacion, 2026-08-27): antes
        # cada registrar()/eliminar_item() del loop de arriba recalculaba
        # los totales por su cuenta (2 SELECT + 1 UPDATE cada uno,
        # descartados de inmediato). recalcular=False deja el unico
        # recalculo real a cargo de crear_preforma()/actualizar_cotizacion(),
        # que ya llaman cls.calcular_totales() justo despues de _sync_items()
        # -- no se duplica aqui.

    @classmethod
    @transaction.atomic
    def crear_preforma(cls, datos, gobernar=False):
        """Crea la cotizacion en BORRADOR.

        Gobernanza: toda cotizacion guarda la plantilla de su tipo (o la pedida con
        `plantilla_uuid`) y una copia de sus reglas, que ademas fijan el IVA y el AIU por defecto;
        con `gobernar=True` (captura manual por la API) se validan los datos contra ellas. Las que
        crea otro documento (desde una factura) no se validan."""
        configuracion = cls.get_configuracion(datos.get("configuracion"))
        cliente = cls.get_cliente(datos.get("cliente"))

        plantilla_uuid = datos.pop("plantilla_uuid", None)
        # Solo la marca explicita elige la plantilla «Cotizacion con AIU»; sin ella rige la de
        # siempre (los % AIU de un cliente de la API previo se gobiernan por la plantilla del tipo).
        plantilla, reglas = resolver(
            datos.get("tipo_cotizacion") or "MIXTO", plantilla_uuid, bool(datos.get("aplica_aiu"))
        )
        header_fields = cls._build_header_fields(configuracion, datos, reglas)
        datos.pop("aplica_aiu", None)
        items_data = datos.pop("items", [])
        if gobernar:
            GobernanzaCotizacion.validar_aiu(header_fields)
            GobernanzaCotizacion.validar_datos(
                reglas,
                {
                    "cliente": cliente,
                    "sede": datos.get("sede"),
                    "iva_porcentaje": header_fields["iva_porcentaje"],
                    "aplica_aiu": header_fields["aplica_aiu"],
                    **{
                        c: header_fields[c]
                        for c in (
                            "porcentaje_aiu_admin",
                            "porcentaje_aiu_imprevistos",
                            "porcentaje_aiu_utilidad",
                        )
                    },
                },
            )
            GobernanzaCotizacion.validar_utilidad_items(
                reglas,
                [i["porcentaje_utilidad"] for i in items_data if "porcentaje_utilidad" in i],
            )

        # Un solo numero por cotizacion: el mismo en la lista, el detalle y el PDF.
        codigo_unico = cls.generar_codigo_unico(configuracion.id)

        cotizacion = CotizacionCRUDService.create_cotizacion(
            cliente=cliente,
            **{c: (datos.get(c) or "") for c in cls.CAMPOS_TERCERO},
            configuracion=configuracion,
            sede=datos.get("sede"),
            numero_cotizacion=codigo_unico,
            codigo_unico=codigo_unico,
            estado=Cotizacion.Estado.BORRADOR,
            plantilla=plantilla,
            plantilla_snapshot=snapshot(plantilla, reglas),
            **header_fields,
        )

        # Sincronizar items
        if items_data:
            cls._sync_items(cotizacion, items_data)

        # Recalcular totales finales
        cls.calcular_totales(cotizacion.id)
        cotizacion.refresh_from_db()

        # Generar PDF sincronizado con datos guardados
        _generar_pdf_sincronizado(cotizacion)

        return cotizacion

    @classmethod
    def generar_codigo_unico(cls, perfil_id):
        """Reserva bajo bloqueo el siguiente numero de la configuracion, saltando los ya usados
        (por ejemplo, los de cotizaciones importadas)."""
        configuracion = (
            ConfiguracionCotizacion.objects.select_for_update().filter(id=perfil_id).first()
        )
        if not configuracion:
            raise ValueError("configuracion not found")

        prefijo = configuracion.prefijo_secuencia or ""
        sufijo = configuracion.sufijo_secuencia or ""
        siguiente = configuracion.ultimo_numero or 0
        while True:
            siguiente += 1
            codigo = f"{prefijo}{siguiente:04d}{sufijo}"
            usado = Q(codigo_unico=codigo) | Q(numero_cotizacion=codigo)
            if not Cotizacion.objects.filter(usado).exists():
                break
        configuracion.ultimo_numero = siguiente
        configuracion.save(update_fields=["ultimo_numero"])
        return codigo

    @staticmethod
    def resumen(cotizacion) -> dict:
        """Desglose de totales de la cotizacion con la unica formula (services/totales.py)."""
        return calcular_resumen(
            CotizacionCRUDService.get_items_subtotales_por_tipo(cotizacion.id),
            cotizacion.iva_porcentaje,
            cotizacion.aplica_aiu,
            cotizacion.porcentaje_aiu_admin,
            cotizacion.porcentaje_aiu_imprevistos,
            cotizacion.porcentaje_aiu_utilidad,
        )

    # Rubros del detalle, en el orden y con los nombres que ve el usuario en la cotizacion.
    RUBROS_UTILIDAD = (
        ("PRODUCTO", "Dispositivos"),
        ("MATERIAL", "Infraestructura"),
        ("SERVICIO", "Servicios"),
    )

    @classmethod
    def resumen_utilidad(cls, cotizacion) -> dict:
        """Utilidad de la cotizacion organizada y resumida (solo lectura, sin IVA).

        Parte de los mismos valores que el desglose (`resumen`): por rubro, lo que cuesta
        (cantidad x costo), lo que se cobra (subtotales de los items) y la diferencia. Con AIU,
        Administracion, Imprevistos y Utilidad se cobran ademas del valor de los items y se
        muestran aparte. El IVA nunca entra: no es ingreso de la empresa.
        """
        q = CotizacionItemBusinessService._q
        resumen = cls.resumen(cotizacion)
        costos = CotizacionCRUDService.get_items_costo_por_tipo(cotizacion.id)
        ventas = resumen["rubros"]

        def pct(parte, base):
            return (
                (parte / base * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                if base
                else None
            )

        filas = []
        conocidos = {t for t, _ in cls.RUBROS_UTILIDAD}
        rubros = list(cls.RUBROS_UTILIDAD) + [(t, t) for t in ventas if t not in conocidos]
        for tipo, titulo in rubros:
            venta = ventas.get(tipo, {}).get("valor", Decimal("0.00"))
            costo = q(costos.get(tipo, Decimal("0")))
            if not venta and not costo:
                continue
            utilidad = venta - costo
            filas.append(
                {
                    "tipo": tipo,
                    "titulo": titulo,
                    "costo": costo,
                    "venta": venta,
                    "utilidad": utilidad,
                    "margen_pct": pct(utilidad, venta),
                    "sobre_costo_pct": pct(utilidad, costo),
                }
            )

        costo_total = sum((f["costo"] for f in filas), Decimal("0.00"))
        venta_items = sum((f["venta"] for f in filas), Decimal("0.00"))
        utilidad_items = venta_items - costo_total
        aiu = resumen["admin"] + resumen["imprevistos"] + resumen["utilidad"]
        antes_iva = resumen["total"] - resumen["iva"]
        ganancia = antes_iva - costo_total
        return {
            "aplica_aiu": resumen["aplica_aiu"],
            "filas": filas,
            "costo_total": costo_total,
            "venta_items": venta_items,
            "utilidad_items": utilidad_items,
            "margen_items_pct": pct(utilidad_items, venta_items),
            "sobre_costo_items_pct": pct(utilidad_items, costo_total),
            "admin": resumen["admin"],
            "imprevistos": resumen["imprevistos"],
            "utilidad_aiu": resumen["utilidad"],
            "aiu_total": aiu,
            "valor_antes_iva": antes_iva,
            "ganancia": ganancia,
            "margen_pct": pct(ganancia, antes_iva),
            "sobre_costo_pct": pct(ganancia, costo_total),
            "sin_costos": costo_total == 0 and venta_items > 0,
        }

    @classmethod
    def verificar_integridad(cls, cotizacion) -> list[str]:
        """Diferencias entre lo guardado y la formula unica; lista vacia = los valores son exactos.

        Revisa cada item (precio y subtotal = costo x (1 + utilidad %), cantidad x precio) y el total
        de la cabecera contra `resumen`. Lo usa Proyectos antes de tomar valores de la cotizacion.
        """
        tolerancia = Decimal("0.01")
        problemas = []
        for item in cotizacion.items.all():
            precio, subtotal = CotizacionItemBusinessService.calcular_precios(
                item.cantidad or Decimal("0"),
                item.costo_unitario or Decimal("0"),
                item.porcentaje_utilidad or Decimal("0"),
            )
            if (
                abs(precio - (item.precio_unitario_venta or 0)) > tolerancia
                or abs(subtotal - (item.subtotal_linea or 0)) > tolerancia
            ):
                problemas.append(
                    f"El item «{(item.descripcion or '')[:40]}» guarda {item.subtotal_linea} y su "
                    f"costo y utilidad dan {subtotal}."
                )
        esperado = cls.resumen(cotizacion)["total"]
        if abs(esperado - (cotizacion.total_con_impuestos or 0)) > tolerancia:
            problemas.append(
                f"El total guardado ({cotizacion.total_con_impuestos}) no coincide con el que dan "
                f"sus items y porcentajes ({esperado})."
            )
        return problemas

    @staticmethod
    def calcular_totales(cotizacion_id):
        cotizacion = CotizacionCRUDService.get_cotizacion_for_totals(cotizacion_id)
        total_q = CotizacionService.resumen(cotizacion)["total"]
        cotizacion.total_con_impuestos = total_q
        cotizacion.save(update_fields=["total_con_impuestos"])

        return {"total_con_impuestos": total_q}

    @classmethod
    def exigir_editable(cls, instance):
        """Regla unica de edicion de una cotizacion y de sus items (cabecera y API de items).

        Solo BORRADOR es editable, y ademas sin una aprobacion pendiente: el gate de
        aprobacion no cambia `estado`, asi que sin este chequeo se podrian cambiar precios
        o items por debajo de una aprobacion ya solicitada (LOOP 5/§7 del plan).
        """
        from rest_framework.exceptions import ValidationError

        if instance.estado != Cotizacion.Estado.BORRADOR:
            raise ValidationError(
                {
                    "estado": [
                        f"Solo se puede editar una cotizacion en BORRADOR "
                        f"(estado actual: {instance.estado})."
                    ]
                }
            )
        if cls.tiene_aprobacion_pendiente(instance):
            raise ValidationError(
                {
                    "estado": [
                        "Esta cotización tiene una solicitud de aprobación pendiente -- "
                        "no se puede editar hasta que el administrador decida."
                    ]
                }
            )

    @classmethod
    @transaction.atomic
    def actualizar_cotizacion(cls, instance, datos):
        """
        Actualiza los campos de cabecera y los items de la cotizacion.
        Genera PDF sincronizado con datos guardados.
        """
        # COTIZACIONES-02 (Fase 12, proteccion de datos): solo BORRADOR es
        # editable. ENVIADA/APROBADA/RECHAZADA/ARCHIVADA no permiten cambios
        # de cabecera/items directos -- una ENVIADA que necesite correccion
        # debe volver a BORRADOR primero (POST .../volver-a-borrador/) para
        # que el cambio quede explicito, no silencioso. Evita exactamente lo
        # que el mandato prohibe: "cambios comerciales silenciosos que
        # alteren la propuesta aprobada" / "modificacion de importes en
        # ARCHIVADA".
        cls.exigir_editable(instance)

        items_data = datos.pop("items", None)

        # Gobernanza: rige la copia con la que nacio la cotizacion; si cambia el tipo, la plantilla
        # del tipo nuevo (y se evalua completa). Las anteriores a las plantillas no se validan.
        datos.pop("plantilla_uuid", None)
        enviada_aiu = datos.get("aplica_aiu") is not None
        enviados = set(datos)
        cambia_tipo = bool(datos.get("tipo_cotizacion")) and (
            datos["tipo_cotizacion"] != instance.tipo_cotizacion
        )
        # Cambiar la modalidad (normal <-> AIU) re-vincula la plantilla de la modalidad nueva.
        # La deducida (sin la marca) se guarda pero no cambia de plantilla, igual que al crear.
        aplica_aiu = cls.modalidad_aiu(datos, instance)
        datos["aplica_aiu"] = aplica_aiu
        cambia_modalidad = enviada_aiu and aplica_aiu != bool(instance.aplica_aiu)
        # Al pasar a AIU sin decir el IVA, queda el de la norma.
        if aplica_aiu and not instance.aplica_aiu and datos.get("iva_porcentaje") is None:
            datos["iva_porcentaje"] = IVA_AIU_PCT
        GobernanzaCotizacion.validar_aiu(
            GobernanzaCotizacion.datos_finales(instance, datos), enviados
        )
        if cambia_tipo or cambia_modalidad:
            enviados = None
            plantilla, reglas = resolver(
                datos.get("tipo_cotizacion") or instance.tipo_cotizacion, aplica_aiu=aplica_aiu
            )
        else:
            plantilla, reglas = None, reglas_de_snapshot(instance.plantilla_snapshot)
        if reglas is not None:
            GobernanzaCotizacion.validar_datos(
                reglas, GobernanzaCotizacion.datos_finales(instance, datos), enviados
            )
            if items_data is not None:
                GobernanzaCotizacion.validar_utilidad_items(
                    reglas,
                    [i["porcentaje_utilidad"] for i in items_data if "porcentaje_utilidad" in i],
                )

        # COTIZACIONES-01: 'estado' NO es editable via PATCH generico -- la
        # unica via para transicionar es cambiar_estado() (accion de dominio
        # explicita, con validacion de transicion). Antes estaba en esta
        # lista y se podia hacer PATCH {"estado": "ACEPTADA"} sin ninguna
        # validacion (deuda documentada en varias auditorias previas del
        # modulo, nunca cerrada hasta ahora).
        allowed_fields = [
            "cliente",
            *cls.CAMPOS_TERCERO,
            "configuracion",
            "sede",
            "tipo_cotizacion",
            "fecha_emision",
            "iva_porcentaje",
            "aplica_aiu",
            "porcentaje_aiu_admin",
            "porcentaje_aiu_imprevistos",
            "porcentaje_aiu_utilidad",
            "dias_totales",
            "dias_infraestructura",
            "dias_instalacion",
            "dias_configuracion",
            "dias_pruebas",
        ]

        update_data = {}
        for field in allowed_fields:
            if field in datos:
                val = datos[field]
                if field == "cliente":
                    update_data[field] = cls.get_cliente(val)
                elif field == "configuracion":
                    update_data[field] = cls.get_configuracion(val)
                else:
                    update_data[field] = val

        # Vencimiento: el que escriba el usuario. Si no lo manda, solo se recalcula cuando cambia la
        # emision o el perfil (emision + dias de validez); guardar sin cambiarlos no lo toca.
        config = update_data.get("configuracion") or instance.configuracion
        emision = update_data.get("fecha_emision") or instance.fecha_emision
        if datos.get("fecha_vencimiento"):
            cls._validar_vencimiento(emision, datos["fecha_vencimiento"])
            update_data["fecha_vencimiento"] = datos["fecha_vencimiento"]
        elif emision != instance.fecha_emision or config != instance.configuracion:
            dias_validez = int(getattr(config, "dias_validez", 15) or 15)
            update_data["fecha_vencimiento"] = emision + timedelta(days=dias_validez)

        if cambia_tipo or cambia_modalidad:
            update_data["plantilla"] = plantilla
            update_data["plantilla_snapshot"] = snapshot(plantilla, reglas)

        # Aplicar cambios via CRUD a la cabecera
        updated_instance = CotizacionCRUDService.update_cotizacion(instance, **update_data)

        # Sincronizar items si vienen en el payload
        if items_data is not None:
            cls._sync_items(updated_instance, items_data)

        # Recalcular totales
        cls.calcular_totales(updated_instance.id)
        updated_instance.refresh_from_db()

        # Generar PDF sincronizado con datos guardados
        _generar_pdf_sincronizado(updated_instance)

        return updated_instance

    # ==================================================================
    # Maquina de estados (COTIZACIONES-01, extendida en COTIZACIONES-02)
    # ==================================================================

    @classmethod
    @transaction.atomic
    def cambiar_estado(cls, instance, nuevo_estado, *, usuario=None, motivo=""):
        """
        Unica via para transicionar el estado de una Cotizacion. Nunca via
        PATCH generico -- 'estado' fue removido a proposito de
        allowed_fields en actualizar_cotizacion().

        select_for_update() serializa transiciones concurrentes sobre la
        MISMA cotizacion (2 clicks de "Aprobar" a la vez) -- mismo patron ya
        usado en generar_codigo_unico() para el consecutivo.

        Idempotente (mandato §10): repetir la transicion actual (ej.
        aprobar de nuevo algo que ya esta APROBADA) no es un error, devuelve
        la cotizacion tal cual sin tocarla NI escribir historial -- solo una
        transicion a un estado DISTINTO no permitido por
        TRANSICIONES_VALIDAS es rechazada.

        COTIZACIONES-02 (Fase 03): cada transicion real (no la idempotente)
        escribe una fila en CotizacionHistorialEstado -- append-only, usuario
        y timestamp reales.
        """
        from rest_framework.exceptions import ValidationError

        from ..models import CotizacionHistorialEstado

        # Bug real (2026-09-25, reportado en vivo: 500 en POST .../generar-pdf/,
        # "AssertionError: Header names/values must be of type str (got
        # Cotizacion.Estado.ENVIADA)"): algunos llamadores (generar_pdf_y_enviar(),
        # los 4 endpoints de atajo en viewsets.py:309-321) pasan el miembro del
        # enum TextChoices (ej. Cotizacion.Estado.ENVIADA) en vez de su valor
        # string. TextChoices SI es subclase de str (nuevo_estado in
        # Cotizacion.Estado.values funciona igual), pero wsgiref.headers exige
        # type(value) is str exacto -- una subclase la rechaza. Normalizar aqui,
        # en el unico punto de entrada real, evita que cualquier consumidor de
        # cotizacion.estado despues de este metodo (headers HTTP, cache keys,
        # etc.) vuelva a pisar el mismo problema.
        nuevo_estado = str(nuevo_estado)

        if nuevo_estado not in Cotizacion.Estado.values:
            raise ValidationError({"estado": [f"Estado '{nuevo_estado}' invalido."]})

        cotizacion = Cotizacion.objects.select_for_update().filter(pk=instance.pk).first()
        if not cotizacion:
            raise ValidationError({"cotizacion": ["No encontrada."]})

        actual = cotizacion.estado
        if nuevo_estado == actual:
            return cotizacion

        permitidos = cls.TRANSICIONES_VALIDAS.get(actual, set())
        if nuevo_estado not in permitidos:
            raise ValidationError(
                {"estado": [f"Transicion no permitida: {actual} -> {nuevo_estado}."]}
            )

        cotizacion.estado = nuevo_estado
        cotizacion.save(update_fields=["estado", "updated_at"])

        CotizacionHistorialEstado.objects.create(
            cotizacion=cotizacion,
            estado_anterior=actual,
            estado_nuevo=nuevo_estado,
            usuario=usuario,
            motivo=motivo or "",
        )

        logger.info(
            "[CotizacionService] estado %s -> %s (uuid=%s, usuario=%s)",
            actual,
            nuevo_estado,
            cotizacion.uuid,
            getattr(usuario, "id", None),
        )
        return cotizacion

    # ==================================================================
    # Aprobacion administrativa (LOOP 5, PLAN_MARCO_APROBACIONES_
    # EMPRESARIAL_SINTEL_LOOP.md) -- gate ANTES de enviar al cliente,
    # confirmado con el usuario: "ADMIN APPROVAL != CUSTOMER ACCEPTANCE"
    # (#4.1 del plan). Cotizacion.estado NUNCA gana un estado nuevo para
    # esto -- la decision PENDIENTE/APROBADA/DEVUELTA_CORRECCION vive
    # exclusivamente en SolicitudAprobacion (apps.approvals), leida
    # en vivo por generar_pdf_y_enviar() de abajo.
    # ==================================================================

    @classmethod
    def tiene_aprobacion_vigente(cls, cotizacion) -> bool:
        from apps.approvals.models import SolicitudAprobacion

        return SolicitudAprobacion.objects.filter(
            tipo_documento=SolicitudAprobacion.TipoDocumento.COTIZACION,
            objeto_uuid=cotizacion.uuid,
            estado=SolicitudAprobacion.Estado.APROBADA,
        ).exists()

    @classmethod
    def tiene_aprobacion_pendiente(cls, cotizacion) -> bool:
        from apps.approvals.models import SolicitudAprobacion

        return SolicitudAprobacion.objects.filter(
            tipo_documento=SolicitudAprobacion.TipoDocumento.COTIZACION,
            objeto_uuid=cotizacion.uuid,
            estado=SolicitudAprobacion.Estado.PENDIENTE,
        ).exists()

    @classmethod
    @transaction.atomic
    def solicitar_aprobacion(cls, instance, usuario):
        """Crea la SolicitudAprobacion real (idempotente -- reutiliza una
        PENDIENTE existente). Solo tiene sentido en BORRADOR (una cotizacion
        ya ENVIADA ya paso el gate, por definicion)."""
        from rest_framework.exceptions import ValidationError

        from apps.approvals.models import SolicitudAprobacion
        from apps.approvals.services.business_service import ApprovalBusinessService

        cotizacion = Cotizacion.objects.select_for_update().filter(pk=instance.pk).first()
        if not cotizacion:
            raise ValidationError({"cotizacion": ["No encontrada."]})
        if cotizacion.estado != Cotizacion.Estado.BORRADOR:
            raise ValidationError(
                {
                    "estado": [
                        f"Solo se puede solicitar aprobación desde BORRADOR "
                        f"(estado actual: {cotizacion.estado})."
                    ]
                }
            )
        GobernanzaCotizacion.validar_envio(
            reglas_de_snapshot(cotizacion.plantilla_snapshot), cotizacion
        )

        ok, resultado, status_code = ApprovalBusinessService.crear_solicitud(
            tipo_documento=SolicitudAprobacion.TipoDocumento.COTIZACION,
            objeto_uuid=cotizacion.uuid,
            solicitante=usuario,
        )
        if not ok:
            raise ValidationError({"solicitud_aprobacion": resultado})
        return cotizacion

    # ==================================================================
    # PDF -> ENVIADA (COTIZACIONES-02, Fase 04)
    # ==================================================================

    @classmethod
    @transaction.atomic
    def generar_pdf_y_enviar(cls, instance, *, usuario=None):
        """
        BORRADOR -> generar PDF -> exito: ENVIADA / error: se queda en
        BORRADOR. La transicion ocurre SOLO despues de comprobar que la
        generacion del PDF termino correctamente -- nunca antes.

        Si la cotizacion ya esta en ENVIADA/APROBADA/RECHAZADA/ARCHIVADA,
        genera el PDF igual (para descarga) pero NO toca el estado -- mismo
        criterio que el endpoint 'exportar-pdf' ya existente, que siempre
        pudo descargar sin importar el estado.

        A diferencia de `_generar_pdf_sincronizado()` (el wrapper "fire and
        forget" usado por crear_preforma()/actualizar_cotizacion(), que
        traga la excepcion y descarta el resultado), esta funcion SI
        propaga la señal real de exito/fallo -- necesaria para decidir la
        transicion. `generar_pdf_publico()` puede devolver bytes, None
        (fallo controlado xhtml2pdf) o lanzar una excepcion (fallo no
        controlado) -- los 3 casos se tratan aqui como "fallo" salvo bytes
        reales.
        """
        from rest_framework.exceptions import ValidationError

        cotizacion = Cotizacion.objects.select_for_update().filter(pk=instance.pk).first()
        if not cotizacion:
            raise ValidationError({"cotizacion": ["No encontrada."]})

        # LOOP 5 (PLAN_MARCO_APROBACIONES_EMPRESARIAL_SINTEL_LOOP.md): el
        # PRIMER envio (BORRADOR->ENVIADA) requiere aprobacion administrativa
        # vigente -- fail fast, antes de gastar una generacion de PDF.
        # Reenvios/descargas posteriores (estado ya != BORRADOR) no se
        # tocan, igual que el resto de este metodo.
        if cotizacion.estado == Cotizacion.Estado.BORRADOR and not cls.tiene_aprobacion_vigente(
            cotizacion
        ):
            raise ValidationError(
                {
                    "aprobacion": [
                        "Esta cotización requiere aprobación administrativa antes de enviarse "
                        "al cliente. Use 'Solicitar aprobación' primero."
                    ]
                }
            )

        if cotizacion.estado == Cotizacion.Estado.BORRADOR:
            GobernanzaCotizacion.validar_envio(
                reglas_de_snapshot(cotizacion.plantilla_snapshot), cotizacion
            )

        try:
            pdf_bytes = CotizacionPDFExportService.generar_pdf_publico(cotizacion)
        except Exception as exc:  # noqa: BLE001 -- clasificado abajo, nunca silenciado
            logger.error(
                "[PDF] Error generando PDF para %s: %s",
                cotizacion.uuid,
                exc,
                exc_info=True,
            )
            pdf_bytes = None

        if not pdf_bytes:
            if cotizacion.estado == Cotizacion.Estado.BORRADOR:
                logger.warning(
                    "[CotizacionService] PDF fallo para %s -- permanece BORRADOR",
                    cotizacion.uuid,
                )
            raise ValidationError(
                {"pdf": ["No se pudo generar el PDF. La cotizacion permanece en su estado actual."]}
            )

        if cotizacion.estado == Cotizacion.Estado.BORRADOR:
            cotizacion = cls.cambiar_estado(
                cotizacion,
                Cotizacion.Estado.ENVIADA,
                usuario=usuario,
                motivo="PDF generado exitosamente",
            )

        return cotizacion, pdf_bytes

    # ==================================================================
    # Cotizacion -> Venta (COTIZACIONES-01, extendido en COTIZACIONES-02 §6)
    # ==================================================================

    @classmethod
    @transaction.atomic
    def convertir_a_venta(cls, instance):
        """
        Convierte una Cotizacion APROBADA en una Venta. Venta pasa a ser
        dueña del proceso comercial desde aqui -- Cotizaciones no vuelve a
        tocar la Venta creada.

        Idempotente (mandato §14): si ya existe una Venta con este
        cotizacion_uuid, la devuelve tal cual en vez de crear una segunda.
        select_for_update() sobre la Cotizacion serializa conversiones
        concurrentes (doble click) igual que cambiar_estado().

        Los items se copian como snapshot (descripcion + cantidad + precio +
        IVA), SIN vincular producto/servicio de Inventario:
        CotizacionItem.producto/servicio apuntan al catalogo PROPIO de
        Cotizaciones (cotizaciones.Producto/Servicio), no a
        inventario.Producto/Servicio -- no existe un mapeo real entre ambos
        catalogos (ver docs/cotizaciones/COTIZACIONES_INTEGRATIONS.md).
        Inventar una correspondencia por nombre/codigo seria una regla no
        respaldada por evidencia real, con riesgo de vincular el producto
        de inventario incorrecto.
        """
        from rest_framework.exceptions import ValidationError

        from apps.ventas.models import Venta
        from apps.ventas.services.crud_service import VentaCRUDService

        cotizacion = Cotizacion.objects.select_for_update().filter(pk=instance.pk).first()
        if not cotizacion:
            raise ValidationError({"cotizacion": ["No encontrada."]})

        existente = Venta.objects.filter(cotizacion_uuid=cotizacion.uuid).first()
        if existente:
            return existente

        if cotizacion.estado != Cotizacion.Estado.APROBADA:
            raise ValidationError(
                {
                    "estado": [
                        f"Solo una cotizacion APROBADA puede convertirse en venta "
                        f"(estado actual: {cotizacion.estado})."
                    ]
                }
            )

        if not cotizacion.cliente_id:
            raise ValidationError(
                {
                    "cliente": [
                        "La cotizacion debe tener un cliente asignado para convertirla en venta."
                    ]
                }
            )

        items = list(cotizacion.items.select_related("producto", "servicio").all())
        if not items:
            raise ValidationError({"items": ["La cotizacion no tiene items para convertir."]})

        items_data = []
        for item in items:
            descripcion = (item.descripcion or "").strip()
            if not descripcion:
                if item.producto_id and item.producto:
                    descripcion = item.producto.nombre
                elif item.servicio_id and item.servicio:
                    descripcion = item.servicio.nombre
                else:
                    descripcion = "Item de cotizacion"
            items_data.append(
                {
                    "descripcion": descripcion,
                    "cantidad": item.cantidad,
                    "precio_unitario": item.precio_unitario_venta,
                    "porcentaje_iva": cotizacion.iva_porcentaje,
                }
            )

        venta = VentaCRUDService.crear_venta(
            cliente=cotizacion.cliente,
            data={
                "fecha_emision": timezone.localdate(),
                "observaciones": (
                    f"Generada desde Cotizacion "
                    f"{cotizacion.codigo_unico or cotizacion.numero_cotizacion}."
                ),
                # IVA AIU: la venta nace AIU con los mismos % y totales de la cotizacion
                "aplica_aiu": bool(cotizacion.aplica_aiu),
                **{c: getattr(cotizacion, c) for c in cls.CAMPOS_AIU},
            },
            items_data=items_data,
        )
        venta.cotizacion_uuid = cotizacion.uuid
        venta.save(update_fields=["cotizacion_uuid"])

        # Retenciones configuradas en el cliente (RUT), igual que una venta creada a mano
        from apps.ventas.services.retenciones import VentaRetencionesService

        VentaRetencionesService.sincronizar(venta)

        logger.info(
            "[CotizacionService] Venta uuid=%s creada desde Cotizacion uuid=%s",
            venta.uuid,
            cotizacion.uuid,
        )
        return venta

    # ==================================================================
    # Venta -> Factura VENTA (COTIZACIONES-02, Fase 07)
    # ==================================================================

    @classmethod
    def facturar_venta_de_cotizacion(cls, instance, *, sede_id=None):
        """
        Venta -> VentaFacturaDTO -> Factura VENTA, reutilizando el flujo
        OFICIAL ya existente (VentaBusinessService.procesar_y_facturar_venta,
        COMERCIAL-04) -- no reimplementa calculo de impuestos ni
        construccion del DTO UBL, eso pertenece integramente al bounded
        context de Ventas/Facturas.

        Requiere que ya exista una Venta para esta Cotizacion
        (convertir_a_venta() debe haberse llamado antes -- se rechaza
        explicitamente si no).

        Idempotente (mandato §7, "no duplicar Factura por doble click"):
        se le pasa `venta_existente=venta` a procesar_y_facturar_venta(),
        que ya tiene su propia proteccion real (COMERCIAL-04): si la Venta
        ya esta FACTURADA_DIAN, la devuelve tal cual sin crear una 2a
        Factura. `naturaleza=VENTA` queda fijado por
        FacturaBusinessService.crear_factura_desde_venta() (hardcodeado ahi,
        nunca calculado) -- no se reescribe manualmente ningun total: los
        montos vienen de la Venta ya persistida (subtotal/impuestos/
        total_neto calculados por VentaCRUDService.crear_venta()).
        """
        from rest_framework.exceptions import ValidationError

        from apps.ventas.models import Venta
        from apps.ventas.services.business_service import VentaBusinessService

        cotizacion = Cotizacion.objects.filter(pk=instance.pk).first()
        if not cotizacion:
            raise ValidationError({"cotizacion": ["No encontrada."]})

        venta = (
            Venta.objects.filter(cotizacion_uuid=cotizacion.uuid)
            .select_related("cliente")
            .prefetch_related("items__producto", "items__servicio")
            .first()
        )
        if not venta:
            raise ValidationError(
                {
                    "venta": [
                        "Esta cotizacion no tiene una Venta asociada. Conviertala a venta primero."
                    ]
                }
            )

        # Misma reconstruccion de payload que VentaViewSet.procesar_facturar()
        # ya hace a partir de una Venta existente cuando el body no trae items
        # (apps/ventas/api/viewsets.py) -- no se inventa un contrato nuevo.
        payload = {
            "cliente": str(venta.cliente.uuid),
            "fecha_emision": str(venta.fecha_emision),
            "items": [
                {
                    "descripcion": item.descripcion,
                    "cantidad": str(item.cantidad),
                    "precio_unitario": str(item.precio_unitario),
                    "porcentaje_iva": str(item.porcentaje_iva),
                    "producto_id": str(item.producto.uuid) if item.producto_id else None,
                    "servicio_id": str(item.servicio.uuid) if item.servicio_id else None,
                }
                for item in venta.items.all()
            ],
        }

        ok, resultado, status_code = VentaBusinessService.procesar_y_facturar_venta(
            payload=payload,
            sede_id=sede_id,
            venta_existente=venta,
        )
        if not ok:
            detalle = (
                resultado.get("detail", "No se pudo facturar la venta.")
                if isinstance(resultado, dict)
                else str(resultado)
            )
            raise ValidationError({"factura": [detalle]})

        return resultado, status_code

    # ==================================================================
    # Servicios -> Proyecto (COTIZACIONES-02, Fase 11)
    # ==================================================================

    @classmethod
    @transaction.atomic
    def convertir_a_proyecto(cls, instance):
        """
        Para cotizaciones cuyo contenido incluya items tipo SERVICIO:
        APROBADA -> crear/asociar Proyecto. Reutiliza el orquestador YA
        EXISTENTE de Proyectos (`orchestrate_create_proyecto`, apps/
        proyectos/services/business_service.py) -- no se crea un segundo
        modelo Proyecto ni un service paralelo.

        Señal usada para filtrar servicios: `CotizacionItem.tipo_item ==
        'SERVICIO'` (choices reales del modelo). `Cotizacion.tipo_cotizacion`
        NO se usa como filtro -- es texto libre sin choices, y en la
        practica queda casi siempre en 'MIXTO' por un bug ya documentado
        (lee un atributo `tipo_cotizacion_default` que fue eliminado de
        ConfiguracionCotizacion en v2.60) -- no es una señal confiable.

        Idempotente sin tocar el modelo `Proyecto` de otro dominio
        (Zero-Coupling, confirmado en auditoria previa -- no tiene campo
        `cotizacion_uuid` ni ninguna FK a Cotizaciones): el `codigo` del
        Proyecto se deriva deterministicamente de la Cotizacion (mismo
        criterio que `generar_codigo_unico`), y se busca por ese codigo
        antes de crear uno nuevo -- doble click / retry devuelve el mismo
        Proyecto en vez de crear uno hermano.
        """
        from rest_framework.exceptions import ValidationError

        from apps.proyectos.services.business_service import orchestrate_create_proyecto

        from .procesos_service import codigo_proyecto, proyecto_de

        cotizacion = Cotizacion.objects.select_related("cliente").filter(pk=instance.pk).first()
        if not cotizacion:
            raise ValidationError({"cotizacion": ["No encontrada."]})

        if cotizacion.estado != Cotizacion.Estado.APROBADA:
            raise ValidationError(
                {
                    "estado": [
                        f"Solo una cotizacion APROBADA puede asociarse a un proyecto "
                        f"(estado actual: {cotizacion.estado})."
                    ]
                }
            )

        items_servicio = list(cotizacion.items.filter(tipo_item="SERVICIO"))
        if not items_servicio:
            raise ValidationError(
                {
                    "items": [
                        "La cotizacion no tiene items de tipo SERVICIO -- no aplica crear un proyecto."
                    ]
                }
            )

        # Tambien cuenta el proyecto vinculado desde Proyectos: no se crea un segundo.
        existente = proyecto_de(cotizacion)
        if existente:
            return existente

        codigo_derivado = codigo_proyecto(cotizacion)
        valor_servicios = sum((item.subtotal_linea or Decimal("0")) for item in items_servicio)

        data = {
            "codigo": codigo_derivado,
            "nombre": f"Proyecto - {cotizacion.codigo_unico or cotizacion.numero_cotizacion}",
            "valor_contrato_proyectado": valor_servicios,
        }
        if cotizacion.cliente_id:
            data["cliente_id"] = cotizacion.cliente_id
            data["cliente_nombre"] = cotizacion.cliente.razon_social

        proyecto = orchestrate_create_proyecto(data)

        logger.info(
            "[CotizacionService] Proyecto uuid=%s creado desde Cotizacion uuid=%s",
            proyecto.uuid,
            cotizacion.uuid,
        )
        return proyecto
