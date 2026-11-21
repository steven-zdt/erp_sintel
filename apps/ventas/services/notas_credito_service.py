"""
Notas credito desde el modulo Ventas (2026-11-21): cargar el XML (o el ZIP de la DIAN/Siigo), leerlo, vincularlo a su
factura y listar todas las notas (emitidas y recibidas) con la factura que afecta cada una.

No duplica la logica fiscal: el parseo es el pipeline universal (`FacturaBusinessService.importar_documento` con
preview) y la persistencia es la de Facturas (`guardar_desde_dto`: crea la `NotaCredito`, anula la factura si la
cubre, reversa retenciones y devuelve el inventario). Lo nuevo es el registro `CargaNotaCredito`, para que ninguna
nota se pierda ni se asuma (regla del proyecto: sin certeza, revision):
- la factura referida no esta en el ERP -> PENDIENTE_FACTURA (se vincula sola al sincronizar);
- la nota no trae factura referenciada (tipo DIAN 22) -> SIN_REFERENCIA (se lee el XML directamente para listarla
  y un ADMIN la asocia con motivo);
- la DIAN la reporta (reporte de documentos) pero no hay XML -> SIN_XML (solo se lista, no se contabiliza).
"""

from __future__ import annotations

import hashlib
import io
import logging
import zipfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError

from apps.core.ejercicios import aplicar_ejercicio
from apps.empresa.models import Empresa
from apps.ventas.models import CargaNotaCredito

logger = logging.getLogger("ventas.notas_credito")
E = CargaNotaCredito.Estado
N = CargaNotaCredito.Naturaleza
MAX_ARCHIVOS = 50
MAX_BYTES = 5 * 1024 * 1024
PROBLEMAS = (E.CONFLICTO, E.NO_ES_NOTA, E.AJENA, E.ERROR)


def _dec(valor: Any) -> Decimal:
    try:
        return Decimal(str(valor if valor not in (None, "") else "0"))
    except InvalidOperation:
        return Decimal("0")


def _facturas():
    # Import diferido: ventas ya depende de facturas en tiempo de ejecucion; evita ciclos de modulo.
    from apps.facturas.models import Factura, NotaCredito
    from apps.facturas.services.business_service import FacturaBusinessService, same_nit

    return Factura, NotaCredito, FacturaBusinessService, same_nit


def _fecha(valor) -> str | None:
    return timezone.localtime(valor).date().isoformat() if valor else None


class NotasCreditoVentaService:
    # ------------------------------------------------------------------ archivos
    @staticmethod
    def expandir_archivos(archivos: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
        """XML sueltos o ZIP (los de la DIAN/Siigo traen XML + PDF): devuelve solo los XML."""
        salida: list[tuple[str, bytes]] = []
        for nombre, contenido in archivos:
            if len(contenido) > MAX_BYTES:
                raise ValidationError({"archivos": f"{nombre}: supera 5 MB."})
            bajo = nombre.lower()
            if bajo.endswith(".zip"):
                try:
                    with zipfile.ZipFile(io.BytesIO(contenido)) as z:
                        for info in z.infolist():
                            if (
                                info.filename.lower().endswith(".xml")
                                and info.file_size <= MAX_BYTES
                            ):
                                salida.append((info.filename.rsplit("/", 1)[-1], z.read(info)))
                except zipfile.BadZipFile as exc:
                    raise ValidationError(
                        {"archivos": f"{nombre}: el ZIP no se puede abrir."}
                    ) from exc
            elif bajo.endswith(".xml"):
                salida.append((nombre, contenido))
            else:
                raise ValidationError({"archivos": f"{nombre}: solo se aceptan .xml o .zip."})
        if not salida:
            raise ValidationError({"archivos": "No llego ningun XML."})
        if len(salida) > MAX_ARCHIVOS:
            raise ValidationError({"archivos": f"Maximo {MAX_ARCHIVOS} notas por carga."})
        return salida

    # ------------------------------------------------------------------ parseo
    @staticmethod
    def leer_xml_directo(contenido: bytes) -> dict[str, Any] | None:
        """Respaldo cuando el pipeline rechaza la nota (p. ej. sin BillingReference): lee el CreditNote (suelto o
        dentro del AttachedDocument) con el parser seguro del proyecto. None si no es un CreditNote legible."""
        from services.document_parser.xml_parser.core import (
            first,
            local_name,
            parse_xml_bytes,
            text,
        )

        try:
            raiz = parse_xml_bytes(contenido)
        except ValueError:
            return None
        if local_name(raiz.tag) == "AttachedDocument":
            interno = None
            for desc in raiz.iter("{*}Description"):
                bruto = (desc.text or "").strip()
                if "CreditNote" in bruto[:2000]:
                    interno = bruto
                    break
            if not interno:
                return None
            try:
                raiz = parse_xml_bytes(interno.encode("utf-8"))
            except ValueError:
                return None
        if local_name(raiz.tag) != "CreditNote":
            return None

        def t(xp):
            # "./cac:A/cbc:B" -> "./*[local-name()='A']/*[local-name()='B']": independiente de los prefijos del XML
            pasos = [p.split(":", 1)[-1] for p in xp.lstrip("./").split("/")]
            ruta = "./" + "/".join(f"*[local-name()='{p}']" for p in pasos)
            return text(first(raiz, ruta)).strip()

        fecha = t("./cbc:IssueDate")
        hora = t("./cbc:IssueTime")
        fecha_dt = parse_datetime(f"{fecha}T{hora}") if fecha and hora else None
        if fecha and not fecha_dt:
            fecha_dt = parse_datetime(f"{fecha}T00:00:00-05:00")
        notas = [text(n).strip() for n in raiz.findall("{*}Note") if text(n).strip()]
        motivo = t("./cac:DiscrepancyResponse/cbc:Description")
        return {
            "numero": t("./cbc:ID")[:200],
            "cude": t("./cbc:UUID")[:200],
            "fecha_emision": fecha_dt,
            "tipo_operacion": t("./cbc:CustomizationID"),
            "emisor_nit": t(
                "./cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID"
            ),
            "emisor_nombre": t(
                "./cac:AccountingSupplierParty/cac:Party/cac:PartyTaxScheme/cbc:RegistrationName"
            ),
            "cliente_nit": t(
                "./cac:AccountingCustomerParty/cac:Party/cac:PartyTaxScheme/cbc:CompanyID"
            )[:40],
            "cliente_nombre": t(
                "./cac:AccountingCustomerParty/cac:Party/cac:PartyTaxScheme/cbc:RegistrationName"
            )[:255],
            "subtotal": _dec(t("./cac:LegalMonetaryTotal/cbc:LineExtensionAmount")),
            "impuestos": _dec(t("./cac:TaxTotal/cbc:TaxAmount")),
            "total": _dec(t("./cac:LegalMonetaryTotal/cbc:PayableAmount")),
            "motivo": " ".join(x for x in [motivo, *notas] if x),
            "ref_factura_numero": t("./cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID")[
                :200
            ],
            "ref_factura_cufe": t("./cac:BillingReference/cac:InvoiceDocumentReference/cbc:UUID")[
                :200
            ],
        }

    @staticmethod
    def parsear(contenido: bytes, nombre: str = "nota.xml") -> dict[str, Any]:
        """Lee el XML de una nota credito sin guardar nada.

        Devuelve {ok, estado?, mensaje?, dto?, datos}: `datos` son los campos que muestra la lista.
        """
        _, _, FacturaBS, same_nit = _facturas()
        empresa = Empresa.get_solo()
        resultado, code = FacturaBS.importar_documento(contenido, filename=nombre, preview=True)
        if code >= 400 or not isinstance(resultado, dict) or not resultado.get("dto"):
            mensaje = (
                (resultado or {}).get("message") if isinstance(resultado, dict) else None
            ) or "No se pudo leer el XML."
            directo = NotasCreditoVentaService.leer_xml_directo(contenido)
            if directo is None:
                return {"ok": False, "estado": E.ERROR, "mensaje": str(mensaje)[:500], "datos": {}}
            datos = {
                k: v
                for k, v in directo.items()
                if k not in ("emisor_nit", "emisor_nombre", "tipo_operacion")
            }
            if empresa is None or not same_nit(directo["emisor_nit"], empresa.nit):
                return {
                    "ok": False,
                    "estado": E.AJENA,
                    "mensaje": f"La emitio el NIT {directo['emisor_nit'] or '(sin NIT)'}.",
                    "datos": datos,
                }
            if not (directo["ref_factura_numero"] or directo["ref_factura_cufe"]):
                tipo22 = (
                    " (tipo DIAN 22: nota sin referencia a factura)"
                    if directo["tipo_operacion"] == "22"
                    else ""
                )
                return {
                    "ok": False,
                    "estado": E.SIN_REFERENCIA,
                    "mensaje": (
                        f"La nota no trae la factura que afecta{tipo22}. "
                        "Un ADMIN debe asociarla indicando la factura y el motivo (soporte)."
                    ),
                    "datos": datos,
                    "directo": directo,
                }
            return {"ok": False, "estado": E.ERROR, "mensaje": str(mensaje)[:500], "datos": datos}
        dto = resultado["dto"]
        tipo = f"{dto.get('document_type') or ''} {dto.get('type') or ''}".lower()
        emisor = dto.get("emisor") or {}
        receptor = dto.get("receptor") or {}
        totales = dto.get("totales") or {}
        ref = dto.get("referencia") or {}
        ident = dto.get("identificadores") or {}
        fecha = (
            parse_datetime(str(dto.get("fecha_emision") or ""))
            if dto.get("fecha_emision")
            else None
        )
        datos = {
            "numero": str(dto.get("numero") or ident.get("numero") or "")[:200],
            "cude": str(ident.get("cude") or ident.get("cufe") or "")[:200],
            "fecha_emision": fecha,
            "cliente_nit": str(receptor.get("nit") or "")[:40],
            "cliente_nombre": str(receptor.get("razon_social") or "")[:255],
            "subtotal": _dec(totales.get("subtotal")),
            "impuestos": _dec(totales.get("impuestos")),
            "total": _dec(totales.get("total")),
            "motivo": str(dto.get("motivo") or ""),
            "ref_factura_numero": str(ref.get("numero") or dto.get("ref_factura_numero") or "")[
                :200
            ],
            "ref_factura_cufe": str(ref.get("cufe") or dto.get("ref_factura_cufe") or "")[:200],
        }
        if "creditnote" not in tipo:
            return {
                "ok": False,
                "estado": E.NO_ES_NOTA,
                "mensaje": f"El archivo es un documento «{dto.get('type') or 'desconocido'}», no una nota credito.",
                "dto": dto,
                "datos": datos,
            }
        if empresa is None or not same_nit(emisor.get("nit"), empresa.nit):
            return {
                "ok": False,
                "estado": E.AJENA,
                "mensaje": f"La emitio el NIT {emisor.get('nit') or '(sin NIT)'}: no es una nota de venta de la empresa.",
                "dto": dto,
                "datos": datos,
            }
        if not datos["numero"]:
            return {
                "ok": False,
                "estado": E.ERROR,
                "mensaje": "La nota no trae su numero.",
                "dto": dto,
                "datos": datos,
            }
        return {"ok": True, "dto": dto, "datos": datos}

    # ------------------------------------------------------------------ procesamiento
    @staticmethod
    def _factura_referida(numero: str, cufe: str):
        Factura, *_ = _facturas()
        qs = Factura.objects.filter(naturaleza="VENTA").exclude(tipo="NC")
        if cufe:
            f = qs.filter(cufe=cufe).first()
            if f:
                return f
        if numero:
            return qs.filter(numero=numero).first()
        return None

    @staticmethod
    def _dto_desde_directo(directo: dict[str, Any], factura) -> dict[str, Any]:
        """DTO para `guardar_desde_dto` armado con lo leido del XML y la factura que asocio el ADMIN."""
        return {
            "document_type": "creditnote.ubl21",
            "type": "creditnote",
            "numero": directo["numero"],
            "identificadores": {
                "cude": directo["cude"],
                "cufe": directo["cude"],
                "numero": directo["numero"],
            },
            "fecha_emision": directo["fecha_emision"].isoformat()
            if directo["fecha_emision"]
            else None,
            "emisor": {"nit": directo["emisor_nit"], "razon_social": directo["emisor_nombre"]},
            "receptor": {"nit": directo["cliente_nit"], "razon_social": directo["cliente_nombre"]},
            "totales": {
                "moneda": "COP",
                "subtotal": str(directo["subtotal"]),
                "impuestos": str(directo["impuestos"]),
                "total": str(directo["total"]),
                "reteiva": "0.00",
                "retefuente": "0.00",
                "reteica": "0.00",
            },
            "referencia": {"numero": factura.numero, "cufe": factura.cufe or "", "tipo": "invoice"},
            "motivo": directo["motivo"],
            "formato_origen": "xml",
        }

    @staticmethod
    def _persistir(
        carga: CargaNotaCredito, dto: dict, contenido: bytes, factura
    ) -> CargaNotaCredito:
        _, NotaCredito, FacturaBS, _ = _facturas()
        otra = NotaCredito.objects.filter(factura=factura).first()
        if otra:
            carga.estado = E.CONFLICTO
            carga.mensaje = f"La factura {factura.numero} ya tiene la nota credito {otra.numero}; el ERP admite una por factura."
            carga.save()
            return carga
        payload, code = FacturaBS.guardar_desde_dto(
            dto, xml_text=contenido.decode("utf-8", errors="ignore"), file_bytes=contenido
        )
        nota = (
            NotaCredito.objects.filter(cude=carga.cude).first() if carga.cude else None
        ) or NotaCredito.objects.filter(numero=carga.numero).first()
        if code in (200, 201) and nota:
            carga.estado, carga.nota_credito = E.VINCULADA, nota
            carga.mensaje = f"Vinculada a la factura {factura.numero}" + (
                " (asociacion manual)." if carga.ref_manual else "."
            )
        else:
            carga.estado = E.CONFLICTO
            mensaje = payload.get("message") if isinstance(payload, dict) else None
            carga.mensaje = f"Facturas la rechazo: {mensaje or code}"[:500]
        carga.save()
        return carga

    @staticmethod
    def _procesar(carga: CargaNotaCredito, contenido: bytes) -> CargaNotaCredito:
        _, NotaCredito, _, _ = _facturas()
        leido = NotasCreditoVentaService.parsear(contenido, carga.nombre_archivo)
        ref_manual = (carga.ref_manual, carga.ref_factura_numero) if carga.ref_manual else None
        for campo, valor in leido.get("datos", {}).items():
            if valor is not None:
                setattr(carga, campo, valor)
        if ref_manual:
            carga.ref_factura_numero = ref_manual[1]
        carga.procesado_en = timezone.now()

        existente = None
        valida = leido["ok"] or leido.get("estado") == E.SIN_REFERENCIA
        if valida and carga.cude:
            existente = NotaCredito.objects.filter(cude=carga.cude).first()
        if existente is None and valida and carga.numero:
            existente = NotaCredito.objects.filter(numero=carga.numero).first()
        if existente:
            carga.estado, carga.nota_credito = E.VINCULADA, existente
            carga.mensaje = (
                f"La nota ya estaba en el ERP, vinculada a la factura {existente.factura.numero}."
            )
            carga.save()
            return carga

        if not leido["ok"]:
            if leido.get("estado") == E.SIN_REFERENCIA and carga.ref_manual:
                factura = NotasCreditoVentaService._factura_referida(carga.ref_factura_numero, "")
                if factura is None:
                    carga.estado = E.PENDIENTE_FACTURA
                    carga.mensaje = (
                        f"Asociada a mano a la factura {carga.ref_factura_numero}, que no esta en el ERP: "
                        "cargue su XML en Facturas y pulse «Sincronizar»."
                    )
                    carga.save()
                    return carga
                dto = NotasCreditoVentaService._dto_desde_directo(leido["directo"], factura)
                return NotasCreditoVentaService._persistir(carga, dto, contenido, factura)
            carga.estado, carga.mensaje = leido["estado"], leido["mensaje"]
            carga.save()
            return carga

        datos = leido["datos"]
        factura = NotasCreditoVentaService._factura_referida(
            datos["ref_factura_numero"], datos["ref_factura_cufe"]
        )
        if factura is None:
            carga.estado = E.PENDIENTE_FACTURA
            carga.mensaje = (
                f"La factura {datos['ref_factura_numero'] or datos['ref_factura_cufe'][:16]} no esta en el ERP: "
                "cargue su XML en Facturas y luego pulse «Sincronizar»."
            )
            carga.save()
            return carga
        return NotasCreditoVentaService._persistir(carga, leido["dto"], contenido, factura)

    @staticmethod
    def _limpiar_sin_xml(carga: CargaNotaCredito) -> None:
        """Si ya llego el XML de una nota que solo estaba en el reporte DIAN, el registro SIN_XML sobra."""
        if carga.cude:
            CargaNotaCredito.objects.filter(estado=E.SIN_XML, cude=carga.cude).exclude(
                pk=carga.pk
            ).delete()

    @staticmethod
    def cargar(archivos: list[tuple[str, bytes]], *, perfil=None) -> list[CargaNotaCredito]:
        """Procesa cada XML (los ZIP se abren). Idempotente por sha256: un archivo ya subido se reprocesa solo si no
        quedo vinculado; si ya quedo vinculado devuelve su registro sin repetir nada."""
        resultados = []
        for nombre, contenido in NotasCreditoVentaService.expandir_archivos(archivos):
            sha = hashlib.sha256(contenido).hexdigest()
            carga = CargaNotaCredito.objects.filter(sha256=sha).first()
            if carga and carga.estado == E.VINCULADA:
                resultados.append(carga)
                continue
            if carga is None:
                carga = CargaNotaCredito(
                    nombre_archivo=nombre[:255],
                    sha256=sha,
                    xml_content=contenido.decode("utf-8", errors="ignore"),
                    estado=E.ERROR,
                    naturaleza=N.VENTA,
                    subido_por=perfil,
                )
            carga = NotasCreditoVentaService._procesar(carga, contenido)
            NotasCreditoVentaService._limpiar_sin_xml(carga)
            resultados.append(carga)
        return resultados

    @staticmethod
    def asociar(
        carga: CargaNotaCredito, factura_numero: str, motivo: str, *, perfil=None
    ) -> CargaNotaCredito:
        """Asociacion manual de una nota sin factura referenciada (decision del ADMIN con su soporte)."""
        factura_numero = (factura_numero or "").strip().upper()
        motivo = (motivo or "").strip()
        if carga.estado not in (E.SIN_REFERENCIA, E.PENDIENTE_FACTURA) or (
            carga.estado == E.PENDIENTE_FACTURA and not carga.ref_manual
        ):
            raise ValidationError(
                {"estado": "Solo se asocian a mano las notas que no traen la factura referenciada."}
            )
        if not factura_numero:
            raise ValidationError(
                {"factura_numero": "Indique el numero de la factura (p. ej. FST316)."}
            )
        if len(motivo) < 10:
            raise ValidationError(
                {"motivo": "Explique el soporte de la asociacion (minimo 10 caracteres)."}
            )
        carga.ref_manual = True
        carga.ref_factura_numero = factura_numero[:200]
        carga.asociacion_motivo = motivo
        carga.asociado_por = perfil
        carga.save()
        return NotasCreditoVentaService._procesar(carga, carga.xml_content.encode("utf-8"))

    @staticmethod
    def sincronizar() -> dict[str, int]:
        """Reintenta las notas pendientes de factura y los conflictos (por si se resolvieron)."""
        conteo = {"revisadas": 0, "vinculadas": 0}
        for carga in CargaNotaCredito.objects.filter(
            estado__in=(E.PENDIENTE_FACTURA, E.CONFLICTO), origen=CargaNotaCredito.Origen.XML
        ).exclude(xml_content=""):
            conteo["revisadas"] += 1
            NotasCreditoVentaService._procesar(carga, carga.xml_content.encode("utf-8"))
            if carga.estado == E.VINCULADA:
                conteo["vinculadas"] += 1
        return conteo

    # ------------------------------------------------------------------ reporte DIAN
    @staticmethod
    def importar_reporte_dian(contenido: bytes, nombre: str = "reporte.xlsx") -> dict[str, int]:
        """Lista las notas credito que trae el reporte de documentos de la DIAN (xlsx) y que el ERP no tiene: quedan
        SIN_XML (solo se listan; no se contabilizan ni anulan nada hasta que llegue su XML)."""
        import openpyxl

        _, NotaCredito, _, same_nit = _facturas()
        empresa = Empresa.get_solo()
        if empresa is None:
            raise ValidationError({"empresa": "Configura primero los datos de la empresa."})
        try:
            libro = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        except Exception as exc:
            raise ValidationError({"archivo": f"{nombre}: no es un Excel legible."}) from exc
        filas = list(libro.worksheets[0].iter_rows(values_only=True))
        if not filas:
            raise ValidationError({"archivo": "El reporte esta vacio."})
        cab = {str(c or "").strip(): i for i, c in enumerate(filas[0])}
        requeridas = (
            "Tipo de documento",
            "CUFE/CUDE",
            "Folio",
            "Fecha Emisión",
            "NIT Emisor",
            "NIT Receptor",
            "Total",
        )
        faltan = [c for c in requeridas if c not in cab]
        if faltan:
            raise ValidationError(
                {
                    "archivo": f"No es el reporte de documentos de la DIAN: faltan {', '.join(faltan)}."
                }
            )

        def v(fila, col, defecto=""):
            i = cab.get(col)
            return fila[i] if i is not None and i < len(fila) and fila[i] is not None else defecto

        resumen = {"notas_en_reporte": 0, "ya_en_erp": 0, "agregadas": 0, "ya_listadas": 0}
        for fila in filas[1:]:
            if (
                "crédito" not in str(v(fila, "Tipo de documento")).lower()
                and "credito" not in str(v(fila, "Tipo de documento")).lower()
            ):
                continue
            resumen["notas_en_reporte"] += 1
            cude = str(v(fila, "CUFE/CUDE")).strip()
            if not cude:
                continue
            if NotaCredito.objects.filter(cude=cude).exists():
                resumen["ya_en_erp"] += 1
                continue
            if CargaNotaCredito.objects.filter(cude=cude).exists():
                resumen["ya_listadas"] += 1
                continue
            emisor, receptor = str(v(fila, "NIT Emisor")), str(v(fila, "NIT Receptor"))
            venta = same_nit(emisor, empresa.nit)
            if not venta and not same_nit(receptor, empresa.nit):
                continue
            fecha_txt = str(v(fila, "Fecha Emisión")).strip()
            try:
                fecha = timezone.make_aware(datetime.strptime(fecha_txt, "%d-%m-%Y"))
            except ValueError:
                fecha = None
            numero = f"{str(v(fila, 'Prefijo')).strip()}{str(v(fila, 'Folio')).strip()}".replace(
                " ", ""
            )
            CargaNotaCredito.objects.create(
                naturaleza=N.VENTA if venta else N.COMPRA,
                origen=CargaNotaCredito.Origen.DIAN_LISTADO,
                nombre_archivo=nombre[:255],
                sha256=hashlib.sha256(f"dian-listado:{cude}".encode()).hexdigest(),
                estado=E.SIN_XML,
                mensaje="Reportada por la DIAN; el ERP no tiene su XML. Cargue el XML para vincularla.",
                numero=numero[:200],
                cude=cude[:200],
                fecha_emision=fecha,
                cliente_nit=(receptor if venta else emisor)[:40],
                cliente_nombre=str(v(fila, "Nombre Receptor" if venta else "Nombre Emisor"))[:255],
                impuestos=_dec(v(fila, "IVA", 0)),
                total=_dec(v(fila, "Total", 0)),
                subtotal=_dec(v(fila, "Total", 0)) - _dec(v(fila, "IVA", 0)),
            )
            resumen["agregadas"] += 1
        return resumen

    # ------------------------------------------------------------------ lectura
    @staticmethod
    def _fila_nota(n, ventas: dict, cargadas_aqui: set) -> dict[str, Any]:
        f = n.factura
        v = ventas.get(f.id)
        venta = f.naturaleza == "VENTA"
        return {
            "uuid": str(n.uuid),
            "estado": E.VINCULADA,
            "numero": n.numero,
            "fecha": _fecha(n.fecha_emision),
            "tercero": f.receptor_razon_social if venta else f.emisor_razon_social,
            "tercero_nit": f.receptor_nit if venta else f.emisor_nit,
            "subtotal": str(n.subtotal),
            "impuestos": str(n.impuestos),
            "total": str(n.total),
            "motivo": n.motivo,
            "factura": {
                "uuid": str(f.uuid),
                "numero": f.numero,
                "fecha": _fecha(f.fecha_emision),
                "total": str(f.total),
                "estado": f.estado,
                "anulada_por_completo": n.total >= f.total,
            },
            "venta": {"uuid": str(v.uuid), "estado": v.estado} if v else None,
            "origen": "VENTAS" if n.id in cargadas_aqui else "FACTURAS",
            "mensaje": "",
            "puede_asociar": False,
        }

    @staticmethod
    def _fila_carga(c: CargaNotaCredito) -> dict[str, Any]:
        return {
            "uuid": str(c.uuid),
            "estado": c.estado,
            "numero": c.numero or c.nombre_archivo,
            "fecha": _fecha(c.fecha_emision),
            "tercero": c.cliente_nombre,
            "tercero_nit": c.cliente_nit,
            "subtotal": str(c.subtotal),
            "impuestos": str(c.impuestos),
            "total": str(c.total),
            "motivo": c.motivo,
            "factura": {
                "numero": c.ref_factura_numero,
                "cufe": c.ref_factura_cufe,
                "manual": c.ref_manual,
            }
            if (c.ref_factura_numero or c.ref_factura_cufe)
            else None,
            "venta": None,
            "origen": "DIAN" if c.origen == CargaNotaCredito.Origen.DIAN_LISTADO else "VENTAS",
            "mensaje": c.mensaje,
            "puede_asociar": c.estado == E.SIN_REFERENCIA
            or (c.estado == E.PENDIENTE_FACTURA and c.ref_manual),
        }

    @staticmethod
    def listado(buscar: str = "", naturaleza: str = "VENTA") -> dict[str, Any]:
        """Notas credito de la naturaleza pedida (emitidas o recibidas) del ejercicio + registros sin vincular."""
        _, NotaCredito, *_ = _facturas()
        from apps.ventas.models import Venta

        naturaleza = naturaleza if naturaleza in N.values else N.VENTA
        notas_qs = aplicar_ejercicio(
            NotaCredito.objects.filter(factura__naturaleza=naturaleza).select_related("factura"),
            "fecha_emision",
        )
        cargas_qs = aplicar_ejercicio(
            CargaNotaCredito.objects.filter(naturaleza=naturaleza).exclude(estado=E.VINCULADA),
            "fecha_emision",
            respaldo="created_at",
        )
        conteo = {
            nat: aplicar_ejercicio(
                NotaCredito.objects.filter(factura__naturaleza=nat), "fecha_emision"
            ).count()
            + aplicar_ejercicio(
                CargaNotaCredito.objects.filter(naturaleza=nat).exclude(estado=E.VINCULADA),
                "fecha_emision",
                respaldo="created_at",
            ).count()
            for nat in N.values
        }
        if buscar:
            notas_qs = notas_qs.filter(
                Q(numero__icontains=buscar)
                | Q(factura__numero__icontains=buscar)
                | Q(factura__receptor_razon_social__icontains=buscar)
                | Q(factura__emisor_razon_social__icontains=buscar)
            )
            cargas_qs = cargas_qs.filter(
                Q(numero__icontains=buscar)
                | Q(ref_factura_numero__icontains=buscar)
                | Q(cliente_nombre__icontains=buscar)
            )
        notas = list(notas_qs.order_by("-fecha_emision"))
        cargas = list(cargas_qs.order_by("-fecha_emision", "-created_at"))
        ventas = {
            v.factura_asociada_id: v
            for v in Venta.objects.filter(
                factura_asociada_id__in=[n.factura_id for n in notas]
            ).only("uuid", "estado", "factura_asociada_id")
        }
        cargadas_aqui = set(
            CargaNotaCredito.objects.filter(nota_credito__in=notas).values_list(
                "nota_credito_id", flat=True
            )
        )
        filas = [NotasCreditoVentaService._fila_nota(n, ventas, cargadas_aqui) for n in notas]
        filas += [NotasCreditoVentaService._fila_carga(c) for c in cargas]
        filas.sort(key=lambda f: f["fecha"] or "", reverse=True)
        pendientes = [
            c for c in cargas if c.estado in (E.PENDIENTE_FACTURA, E.SIN_REFERENCIA, E.SIN_XML)
        ]
        return {
            "naturaleza": naturaleza,
            "conteo": conteo,
            "kpis": {
                "notas": len(notas) + len(pendientes),
                "vinculadas": len(notas),
                "valor_total": str(sum((n.total for n in notas), Decimal("0"))),
                "facturas_anuladas": sum(1 for n in notas if n.total >= n.factura.total),
                "pendientes": len(pendientes),
                "valor_pendiente": str(sum((c.total for c in pendientes), Decimal("0"))),
                "con_problema": sum(1 for c in cargas if c.estado in PROBLEMAS),
            },
            "filas": filas,
        }
