import base64
import logging
import unicodedata
from decimal import Decimal
from io import BytesIO

from django.template.loader import get_template

try:
    from xhtml2pdf import pisa

    HAS_XHTML2PDF = True
except ImportError:
    HAS_XHTML2PDF = False
    pisa = None

from ..models import Cotizacion, CotizacionItem
from .item_service import CotizacionItemSelector

logger = logging.getLogger(__name__)


ESLOGAN = "Su seguridad, nuestra prioridad"

FIRMANTE = {
    "nombre": "Ing. Christian S. Domínguez",
    "cargo": "Ingeniero de Proyectos",
    "celular": "",
    "correo": "ceo@sintel.net.co",  # decision del usuario 2026-11-30: no el de facturacion
    "correo_alterno": "sintel.technology@gmail.com",  # opcional: vacio no se imprime
}

# Capitulos del documento: (tipo de item, titulo, muestra marca/referencia).
_CAPITULOS = (
    (CotizacionItem.TipoItem.PRODUCTO, "Dispositivos y equipos", True),
    (CotizacionItem.TipoItem.MATERIAL, "Transporte y canalización", True),
    (CotizacionItem.TipoItem.SERVICIO, "Montaje y puesta en marcha", False),
)

# Clausulas estandar (se leen de aqui hasta que existan campos propios en la cotizacion).
CONDICIONES = (
    (
        "Forma de pago",
        "Anticipo del 50 % al aprobar la propuesta y el saldo contra entrega y puesta en marcha, salvo pacto distinto por escrito.",
    ),
    ("Validez de la oferta", "{validez}"),
    (
        "Garantías",
        "Los equipos cuentan con la garantía del fabricante contra defectos de fabricación. La instalación y mano de obra tienen garantía de seis (6) meses desde la entrega.",
    ),
    (
        "Exclusiones",
        "No incluye obra civil, acometidas eléctricas, licencias de software de terceros, permisos o trámites ante entidades, ni trabajos no descritos en esta propuesta.",
    ),
    (
        "Normatividad técnica",
        "Las instalaciones se ejecutan conforme al RETIE, RITEL y la NTC 2050 cuando aplican.",
    ),
    (
        "Confidencialidad y datos",
        "La información de esta propuesta es confidencial. Los datos personales se tratan según la Ley 1581 de 2012 y sus decretos reglamentarios.",
    ),
)


def _texto_pdf(texto):
    """La fuente del PDF (Helvetica, cp1252) dibuja un cuadro donde no tiene el caracter: guiones y
    espacios especiales (llegan al pegar fichas tecnicas) se cambian por su equivalente."""
    salida = []
    for caracter in texto or "":
        if not caracter.encode("cp1252", "ignore"):
            categoria = unicodedata.category(caracter)
            if categoria == "Pd" or caracter == "−":
                caracter = "-"
            else:
                caracter = unicodedata.normalize("NFKC", caracter)
        salida.append(caracter)
    return "".join(salida)


class CotizacionPDFExportService:
    _LOGO_MIME_BY_EXT = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "svg": "image/svg+xml",
        "gif": "image/gif",
        "webp": "image/webp",
    }

    @staticmethod
    def _logo_data_uri(empresa):
        """Codifica el logo de la empresa como data URI para el PDF. Boundary de
        IO externo (storage) -- se guarda con try/except para no romper la
        generacion completa del PDF si el archivo no existe o esta corrupto."""
        if not empresa or not empresa.logo:
            return None
        try:
            with empresa.logo.open("rb") as f:
                raw = f.read()
            ext = empresa.logo.name.rsplit(".", 1)[-1].lower()
            mime = CotizacionPDFExportService._LOGO_MIME_BY_EXT.get(ext, "application/octet-stream")
            return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        except Exception:
            logger.warning("No se pudo leer el logo de la empresa para el PDF", exc_info=True)
            return None

    @staticmethod
    def render_to_pdf(template_path, context):
        if not HAS_XHTML2PDF:
            raise ImportError("xhtml2pdf no esta instalado.")

        try:
            template = get_template(template_path)
            html = template.render(context)

            result = BytesIO()
            pisa_status = pisa.pisaDocument(BytesIO(html.encode("UTF-8")), result, encoding="UTF-8")

            if pisa_status.err:
                logger.error(f"Error generando PDF: {pisa_status.err}")
                return None

            return result.getvalue()
        except Exception as e:
            logger.error(f"Error en render_to_pdf: {str(e)}", exc_info=True)
            raise

    @staticmethod
    def _nit_completo(empresa) -> str:
        nit = (empresa.nit or "").strip()
        dv = (empresa.dv or "").strip()
        return f"{nit}-{dv}" if nit and dv and "-" not in nit else nit

    @staticmethod
    def _fecha_larga(fecha) -> str:
        meses = (
            "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre"
        ).split()
        return f"{fecha.day} de {meses[fecha.month - 1]} de {fecha.year}"

    @staticmethod
    def contacto_comercial(cotizacion) -> dict:
        """Destinatario de la cotizacion: el contacto comercial del cliente (nombre y correo). Nunca el
        correo de facturacion del cliente. Un tercero no registrado usa los datos escritos en la cotizacion."""
        if cotizacion.cliente_id:
            contacto = cotizacion.cliente.contacto_comercial
            return {
                "nombre": contacto.nombre_completo if contacto else "",
                "email": contacto.email if contacto else "",
                "telefono": contacto.telefono if contacto else "",
            }
        return {
            "nombre": "",
            "email": cotizacion.tercero_email or "",
            "telefono": cotizacion.tercero_telefono or "",
        }

    @staticmethod
    def _firmante(empresa) -> dict:
        firmante = dict(FIRMANTE)
        firmante["celular"] = firmante["celular"] or empresa.telefono or ""
        firmante["correo"] = firmante["correo"] or empresa.email_contacto or empresa.email or ""
        return firmante

    @staticmethod
    def _condiciones_filas(cotizacion) -> list[list[dict]]:
        """Clausulas en pares (dos columnas); cada fila es atomica al paginar."""
        # Sale de las fechas del documento, no de la plantilla: el usuario puede cambiar «Válida hasta».
        dias = (cotizacion.fecha_vencimiento - cotizacion.fecha_emision).days
        validez = (
            f"Esta propuesta es válida por {dias} {'día' if dias == 1 else 'días'} calendario, hasta el "
            f"{cotizacion.fecha_vencimiento:%d/%m/%Y}."
        )
        clausulas = [
            {"titulo": titulo, "texto": texto.format(validez=validez)}
            for titulo, texto in CONDICIONES
        ]
        return [clausulas[i : i + 2] for i in range(0, len(clausulas), 2)]

    @staticmethod
    def _aprobacion(cotizacion):
        """Aprobacion registrada del cliente: fecha y documentos anexados (tipo y numero)."""
        if (
            cotizacion.estado != Cotizacion.Estado.APROBADA
            or not cotizacion.fecha_aprobacion_cliente
        ):
            return None
        documentos = []
        for soporte in cotizacion.soportes_aprobacion.order_by("created_at", "id"):
            documento = {"tipo": soporte.get_tipo_display(), "referencia": soporte.referencia}
            if documento not in documentos:
                documentos.append(documento)
        return {"fecha": cotizacion.fecha_aprobacion_cliente, "documentos": documentos}

    @staticmethod
    def _segun_factura(cotizacion, total_calculado):
        """Cotizaciones armadas desde su factura cuyo valor guardado no sale de los items (AIU o
        descuento de la factura): el PDF lleva las cifras de esa factura y la diferencia a la vista."""
        guardado = cotizacion.total_con_impuestos or Decimal("0")
        if cotizacion.estado != Cotizacion.Estado.APROBADA or abs(total_calculado - guardado) <= 1:
            return None
        from apps.facturas.models import Factura

        for factura in Factura.objects.filter(cotizacion_uuid=cotizacion.uuid).only(
            "numero", "subtotal", "impuestos", "total"
        ):
            if abs(factura.total - guardado) <= 1:
                return {
                    "numero": factura.numero,
                    "subtotal": factura.subtotal,
                    "iva": factura.impuestos,
                    "total": guardado,
                    # solo se desglosa si la propia factura cuadra
                    "desglose": abs(factura.subtotal + factura.impuestos - factura.total) <= 1,
                }
        return None

    @staticmethod
    def preparar_contexto(cotizacion, request=None):
        from apps.empresa.models import Empresa

        empresa = Empresa.get_solo()
        # import perezoso: business_service.py importa este modulo a nivel de
        # modulo (genera_pdf), un import directo aqui crearia un ciclo.
        from .business_service import CotizacionService

        items_qs = CotizacionItemSelector.get_list(cotizacion.id)

        items = list(items_qs)
        for item in items:  # solo en memoria: lo guardado no cambia
            for campo in ("descripcion", "marca", "referencia", "unidad"):
                setattr(item, campo, _texto_pdf(getattr(item, campo)))
        capitulos = []
        for tipo, titulo, con_referencia in _CAPITULOS:
            del_tipo = [i for i in items if i.tipo_item == tipo]
            if del_tipo:
                capitulos.append(
                    {
                        "numero": len(capitulos) + 1,
                        "titulo": titulo,
                        "con_referencia": con_referencia,
                        "items": del_tipo,
                        "subtotal": sum((i.subtotal_linea or Decimal("0")) for i in del_tipo),
                    }
                )

        # Q-3: misma formula y fuente que la SSoT (CotizacionService.resumen ->
        # services/totales.py, agregado en BD): el total del PDF es el persistido.
        # El IVA "or 0" (no "or 19"): una cotizacion exenta no lleva IVA (regresion 2026-09-12).
        resumen = CotizacionService.resumen(cotizacion)
        subtotal = resumen["neto"]
        iva_pct = Decimal(str(cotizacion.iva_porcentaje or 0))
        aiu_admin_pct = Decimal(str(cotizacion.porcentaje_aiu_admin or 0))
        aiu_imprevistos_pct = Decimal(str(cotizacion.porcentaje_aiu_imprevistos or 0))
        aiu_utilidad_pct = Decimal(str(cotizacion.porcentaje_aiu_utilidad or 0))
        aplicar_aiu = resumen["aplica_aiu"]
        v_admin = resumen["admin"]
        v_imprevistos = resumen["imprevistos"]
        v_utilidad = resumen["utilidad"]
        iva_valor = resumen["iva"]
        total = resumen["total"]
        segun_factura = CotizacionPDFExportService._segun_factura(cotizacion, total)
        if segun_factura:
            total = segun_factura["total"]
            diferencia = segun_factura["subtotal"] - subtotal
            segun_factura["diferencia"] = abs(diferencia)
            segun_factura["signo"] = "-" if diferencia < 0 else ""

        return {
            "aprobacion": CotizacionPDFExportService._aprobacion(cotizacion),
            "segun_factura": segun_factura,
            "cotizacion": cotizacion,
            # La plantilla usa empresa.razon_social/nit/direccion en cabecera y
            # pie; en el CRM nunca se pasaba (salian vacios).
            "empresa": empresa,
            # Q-5: branding real de la empresa en vez del literal "SINTEL"
            # hardcodeado (proveedor de la plataforma, no el emisor del
            # documento). Data URI en vez de empresa.logo.url porque
            # xhtml2pdf no resuelve rutas MEDIA relativas sin un
            # link_callback dedicado -- el data URI evita ese problema.
            "logo_data_uri": CotizacionPDFExportService._logo_data_uri(empresa),
            "capitulos": capitulos,
            "eslogan": ESLOGAN,
            "nit_completo": CotizacionPDFExportService._nit_completo(empresa),
            "fecha_larga": CotizacionPDFExportService._fecha_larga(cotizacion.fecha_emision),
            "contacto_cliente": CotizacionPDFExportService.contacto_comercial(cotizacion),
            "firmante": CotizacionPDFExportService._firmante(empresa),
            "condiciones_filas": CotizacionPDFExportService._condiciones_filas(cotizacion),
            "cronograma": [
                {"etiqueta": etq, "dias": dias}
                for etq, dias in (
                    ("Infraestructura", cotizacion.dias_infraestructura),
                    ("Instalación", cotizacion.dias_instalacion),
                    ("Configuración", cotizacion.dias_configuracion),
                    ("Pruebas finales", cotizacion.dias_pruebas),
                )
            ],
            "subtotal_items": subtotal,
            "base_aiu": resumen["base"],
            "aplicar_aiu": aplicar_aiu,
            "aiu_admin_porcentaje": aiu_admin_pct,
            "aiu_imprevistos_porcentaje": aiu_imprevistos_pct,
            "aiu_utilidad_porcentaje": aiu_utilidad_pct,
            "valor_administracion": v_admin,
            "valor_imprevistos": v_imprevistos,
            "valor_utilidad": v_utilidad,
            "iva_porcentaje": iva_pct,
            "iva_valor": iva_valor,
            "total_neto": total,
            "dias_totales": cotizacion.dias_totales,
            "dias_infraestructura": cotizacion.dias_infraestructura,
            "dias_instalacion": cotizacion.dias_instalacion,
            "dias_configuracion": cotizacion.dias_configuracion,
            "dias_pruebas": cotizacion.dias_pruebas,
        }

    @classmethod
    def generar_pdf_publico(cls, cotizacion, request=None):
        context = cls.preparar_contexto(cotizacion, request)
        return cls.render_to_pdf("cotizaciones/pdf/formato_profesional.html", context)
