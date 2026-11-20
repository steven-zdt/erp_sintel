"""
Parser para documentos XML (FASE 2.3).

WARNING: PRINCIPIOS:
- Migra pipeline UBL v2.34
- Soporta Invoice y CreditNote UBL 2.1
- Detecta documentos embebidos en AttachedDocument CDATA
- Retorna DTO JSON unificado según services/document_parser/dto.py
"""

import contextlib
import re
from decimal import Decimal
from typing import Any

from lxml import etree

# WARNING: REFACTOR: Eliminado normalize_encoding - solo se aplica a PDF/Excel en ingest_service.py
# Mantenemos sanitize_text, normalize_nit, normalize_currency porque son
# normalizaciones especificas de datos (no de encoding del archivo).
# normalize_numeric_to_decimal_string ya NO se usa aqui (bug real de
# escala x100, ver _decimal_desde_xml() mas abajo) -- los valores XML
# UBL/DIAN se parsean directo, sin pasar por ese normalizador compartido.
from services.document_parser.normalizers import (
    normalize_currency,
    normalize_nit,
    sanitize_text,
)
from services.document_parser.xml_parser.core import (
    attr,
    first,
    local_name,
    parse_xml_bytes,
    text,
    xpath,
)


def parse_to_dto(file_bytes: bytes, filename: str | None = None) -> dict[str, Any]:
    """
    Parsea un documento XML a DTO JSON unificado.

    WARNING: FASE 2.3: Migra pipeline UBL v2.34.

    Args:
        file_bytes: Contenido del archivo XML en bytes
        filename: Nombre del archivo (opcional)

    Returns:
        Dict con estructura DTO JSON unificado:
        {
            "document_type": "invoice.ubl21" | "creditnote.ubl21",
            "numero": str,
            "identificadores": {"cufe": str, "uuid": str},
            "fecha_emision": str (ISO 8601),
            "emisor": {"nit": str, "razon_social": str, ...},
            "receptor": {"nit": str, "razon_social": str, ...},
            "totales": {"moneda": str, "subtotal": str, "impuestos": str, "total": str},
            "referencia": {...} (solo para CreditNote),
            "motivo": str (solo para CreditNote),
        }

    Raises:
        ValueError: Si el XML no es válido o no se puede parsear
    """
    # WARNING: REFACTOR: NO normalizar encoding para XML - lxml maneja encoding automáticamente
    # La normalización solo se aplica a PDF y Excel en ingest_service.py
    # Parsear XML directamente (lxml detecta encoding desde declaración <?xml encoding="...">)
    try:
        xml_root = parse_xml_bytes(file_bytes)
    except Exception as e:
        raise ValueError(f"Error al parsear XML: {str(e)}") from e

    xml_root, root_tag = documento_ubl(xml_root)

    # Parsear según tipo
    if root_tag == "Invoice":
        return _parse_invoice_ubl21(xml_root)
    elif root_tag == "CreditNote":
        return _parse_credit_note_ubl21(xml_root)
    else:
        raise ValueError(f"Tipo de documento XML no soportado: {root_tag}")


def documento_ubl(xml_root: etree._Element) -> tuple[etree._Element, str]:
    """(raiz, tipo) del Invoice/CreditNote: el propio documento o el embebido en un AttachedDocument
    (directo o en el CDATA de un Description). Si no hay ninguno, devuelve la raiz y su tipo."""
    # Detectar tipo de documento (Invoice o CreditNote)
    root_tag = local_name(xml_root.tag)

    # Manejar AttachedDocument con documento embebido
    if root_tag == "AttachedDocument":
        # Buscar Invoice o CreditNote embebido directamente en el árbol
        invoice = first(xml_root, ".//*[local-name()='Invoice']")
        credit_note = first(xml_root, ".//*[local-name()='CreditNote']")

        if invoice:
            xml_root = invoice
            root_tag = "Invoice"
        elif credit_note:
            xml_root = credit_note
            root_tag = "CreditNote"
        else:
            # Buscar en CDATA dentro de Attachment/ExternalReference/Description
            # WARNING: PATRÓN REAL: Los XMLs de ejemplo tienen el Invoice/CreditNote embebido en CDATA
            # dentro de <cac:Attachment><cac:ExternalReference><cbc:Description><![CDATA[...]]>
            external_refs = xpath(xml_root, ".//*[local-name()='ExternalReference']")
            for ext_ref in external_refs:
                descriptions = xpath(ext_ref, ".//*[local-name()='Description']")
                for desc in descriptions:
                    if desc.text:
                        try:
                            cdata_text = desc.text.strip()
                            # Limpiar CDATA markers si existen
                            if cdata_text.startswith("<![CDATA["):
                                cdata_text = cdata_text[9:-3]
                            elif cdata_text.startswith("<?xml"):
                                # Ya es XML directo sin CDATA markers
                                pass
                            # Intentar parsear
                            embedded_root = parse_xml_bytes(cdata_text.encode("utf-8"))
                            embedded_tag = local_name(embedded_root.tag)
                            if embedded_tag in ("Invoice", "CreditNote"):
                                xml_root = embedded_root
                                root_tag = embedded_tag
                                break
                        except Exception:
                            continue
                    if root_tag in ("Invoice", "CreditNote"):
                        break
                if root_tag in ("Invoice", "CreditNote"):
                    break

            # Fallback: buscar en cualquier Description si no se encontró en ExternalReference
            if root_tag == "AttachedDocument":
                descriptions = xpath(xml_root, ".//*[local-name()='Description']")
                for desc in descriptions:
                    if desc.text:
                        try:
                            cdata_text = desc.text.strip()
                            if cdata_text.startswith("<![CDATA["):
                                cdata_text = cdata_text[9:-3]
                            elif (
                                cdata_text.startswith("<?xml")
                                or cdata_text.startswith("<Invoice")
                                or cdata_text.startswith("<CreditNote")
                            ):
                                embedded_root = parse_xml_bytes(cdata_text.encode("utf-8"))
                                embedded_tag = local_name(embedded_root.tag)
                                if embedded_tag in ("Invoice", "CreditNote"):
                                    xml_root = embedded_root
                                    root_tag = embedded_tag
                                    break
                        except Exception:
                            continue

    return xml_root, root_tag


_NS_UBL_CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"


def _party_ubl(root: etree._Element, rol: str) -> etree._Element | None:
    """Party de AccountingSupplierParty/AccountingCustomerParty, preferente del namespace UBL cac.

    Algunos proveedores tecnologicos agregan un elemento homonimo en un namespace propio
    (p. ej. dentro de un Header de extension) ANTES del estandar y sin PartyTaxScheme: tomar
    el primero por local-name() dejaba NIT y razon social vacios.
    """
    party = first(
        root,
        f".//*[local-name()='{rol}' and namespace-uri()='{_NS_UBL_CAC}']//*[local-name()='Party']",
    )
    if party is None:
        party = first(root, f".//*[local-name()='{rol}']//*[local-name()='Party']")
    return party


def _decimal_desde_xml(texto: str | None, default: str = "0.00") -> Decimal:
    """
    Parsea un valor numerico crudo de un nodo XML UBL/DIAN a Decimal.

    BUG REAL corregido (2026-09-18, reportado en produccion via "sincronizar
    factura -> Venta": una Factura con InvoicedQuantity=1 y PriceAmount=582992
    en el XML se persistio con cantidad=0.01 y valor_unitario=5829.92 --
    ambos divididos por 100). Causa raiz:
    `normalize_numeric_to_decimal_string()` (normalizers.py, compartida con
    csv/excel/pdf/txt) hace `value.replace('.', '')` y LUEGO comprueba
    `'.' not in value` para decidir si dividir por 100 -- esa comprobacion
    es SIEMPRE True (el punto ya fue eliminado en la linea anterior), asi
    que CUALQUIER valor sin separadores de miles (osea, cualquier numero
    XML valido: "1", "582992", "19.00"...) se divide por 100 sin condicion.
    Los valores con punto decimal ya presente "sobreviven" solo por
    coincidencia (str(Decimal) siempre lo reintroduce), lo cual oculto el
    bug en los totales de cabecera pero no en items con enteros puros.

    Los valores numericos UBL/DIAN son SIEMPRE decimales canonicos (xs:decimal,
    punto como separador decimal, NUNCA separadores de miles) -- no existe
    ninguna ambiguedad de locale que resolver aqui, a diferencia de texto
    extraido de CSV/Excel/PDF (que si puede traer "1.500.000" o "1,500,000").
    Por eso este parser NO debe reutilizar `normalize_numeric_to_decimal_string()`
    (que sigue intacta, sin tocar, para no arriesgar los otros parsers sin
    evidencia de que tambien esten rotos) -- basta un parseo directo.
    """
    if texto is None:
        return Decimal(default)
    texto = texto.strip()
    if not texto:
        return Decimal(default)
    try:
        return Decimal(texto)
    except Exception:
        return Decimal(default)


def _iva_de_linea(line_elem: etree._Element) -> tuple[Decimal, Decimal | None, str]:
    """
    (tarifa, valor, codigo_exencion) del IVA de una linea UBL. El valor es la suma de los `TaxAmount` de sus
    TaxSubtotal de IVA (esquema 01): en una factura con AIU el IVA va solo sobre la utilidad, asi que
    subtotal x tarifa lo infla (FST355: 19 % sobre $3.819.484 = $725.701,96 en vez de los $36.285,10
    facturados). None si la linea no trae el monto: entonces se calcula subtotal x tarifa.

    `codigo_exencion` (PLAN_ACCION_AUDITORIA_FACTURAS.md, Fase 2, decision explicita del usuario
    2026-11-03): el codigo crudo de `cbc:TaxExemptionReasonCode` tal como lo declara el XML, SIN
    interpretarlo. El sistema hoy no puede distinguir EXENTA/EXCLUIDA/NO_GRAVADA entre si (las 3 se ven
    igual, 0 % de IVA) sin este dato; capturarlo es el primer paso, clasificarlo requiere el mapeo de
    codigos DIAN confirmado por el contador (pendiente, ver CONTRATO_DATOS_FISCALES.md). Cadena vacia si
    el XML no lo trae -- nunca se infiere ni se adivina.
    """
    porcentaje = Decimal("0.00")
    valor: Decimal | None = None
    codigo_exencion = ""
    for ts in xpath(line_elem, ".//*[local-name()='TaxTotal']//*[local-name()='TaxSubtotal']"):
        tax_category = first(ts, ".//*[local-name()='TaxCategory']")
        tax_id = (
            text(first(tax_category, ".//*[local-name()='TaxScheme']//*[local-name()='ID']")) or ""
        )
        if tax_id != "01":  # IVA
            continue
        if porcentaje == 0:
            porcentaje = _decimal_desde_xml(text(first(ts, ".//*[local-name()='Percent']")) or "0")
        monto = text(first(ts, "./*[local-name()='TaxAmount']"))
        if monto:
            valor = (valor or Decimal("0")) + _decimal_desde_xml(monto)
        if not codigo_exencion:
            codigo_exencion = (
                text(first(tax_category, "./*[local-name()='TaxExemptionReasonCode']")) or ""
            ).strip()
    return porcentaje, valor, codigo_exencion


# Codigo del tributo en WithholdingTaxTotal (Anexo tecnico DIAN, tabla de tributos): 05 ReteIVA, 06 ReteRenta
# (retencion en la fuente), 07 ReteICA. Hasta 2026-10-31 el ERP tenia 05 y 06 invertidos ("mapeo legacy"):
# retenciones de renta al 5 % quedaron como ReteIVA y se contabilizaron en la 2367.
ESQUEMA_RETENCION = {"05": "reteiva", "06": "retefuente", "07": "reteica"}


def _extract_retentions(root: etree._Element) -> dict[str, str]:
    """
    Extrae retenciones (Retefuente, ReteICA, ReteIVA) de un XML UBL.

    Args:
        root: Element raíz (Invoice o CreditNote)

    Returns:
        Dict con strings normalizados: {"retefuente": "0.00", "reteica": "0.00", "reteiva": "0.00"}
    """
    montos = {clave: Decimal("0.00") for clave in ESQUEMA_RETENCION.values()}
    bases = dict(montos)
    porcentajes: dict[str, Decimal] = {}

    # # WARNING: DIAN UBL 2.1: Las retenciones suelen estar en cac:WithholdingTaxTotal
    # local-name() para robustez ante namespaces.
    withholding_tax_totals = xpath(root, ".//*[local-name()='WithholdingTaxTotal']")
    for w_tax in withholding_tax_totals:
        tax_subtotals = xpath(w_tax, ".//*[local-name()='TaxSubtotal']")
        for ts in tax_subtotals:
            tax_scheme_id = text(first(ts, ".//*[local-name()='TaxScheme']//*[local-name()='ID']"))
            tax_amount_str = text(first(ts, "./*[local-name()='TaxAmount']"))
            clave = ESQUEMA_RETENCION.get(tax_scheme_id or "")
            if not clave or not tax_amount_str:
                continue
            montos[clave] += _decimal_desde_xml(tax_amount_str)
            bases[clave] += _decimal_desde_xml(text(first(ts, "./*[local-name()='TaxableAmount']")))
            pct = text(first(ts, ".//*[local-name()='Percent']"))
            if pct and clave not in porcentajes:
                porcentajes[clave] = _decimal_desde_xml(pct)

    salida = {k: f"{v:.2f}" for k, v in montos.items()}
    for clave in montos:
        if montos[clave]:
            salida[f"{clave}_base"] = f"{bases[clave]:.2f}"
            salida[f"{clave}_porcentaje"] = f"{porcentajes.get(clave, Decimal('0')):.3f}"
    return salida


def _parse_invoice_ubl21(invoice_root: etree._Element) -> dict[str, Any]:
    """
    Parsea Invoice UBL 2.1 a DTO.

    Args:
        invoice_root: Element raíz de Invoice

    Returns:
        Dict con DTO JSON unificado
    """
    # Número (hijo directo primero: ".//" sin restricción puede capturar un
    # ID anidado --p.ej. PartyIdentification/ID con el NIT del emisor-- antes
    # que el cbc:ID real de la factura, si el documento no sigue el orden
    # canónico de UBL. BUG REAL confirmado con facturas de GRUPO EDS AUTOGAS
    # S.A.S.: "numero" resolvía al NIT del emisor en vez del consecutivo real,
    # causando colisión de unicidad en la 2da factura real del proveedor.)
    numero_elem = first(invoice_root, "*[local-name()='ID']")
    if numero_elem is None:
        numero_elem = first(invoice_root, ".//*[local-name()='ID']")
    numero = text(numero_elem)
    if not numero:
        raise ValueError("Falta campo obligatorio: ID (número de factura)")
    numero = sanitize_text(numero)

    # CUFE/UUID
    cufe = text(first(invoice_root, ".//*[local-name()='UUID']")) or ""
    cufe = sanitize_text(cufe)

    # Fecha de emisión
    issue_date = text(first(invoice_root, ".//*[local-name()='IssueDate']")) or ""
    issue_time = text(first(invoice_root, ".//*[local-name()='IssueTime']")) or ""

    fecha_emision = issue_date
    if (
        issue_time and issue_date
    ):  # sin IssueDate no hay fecha: una hora sola no se completa con nada
        fecha_emision = f"{issue_date}T{issue_time}"
    # WARNING: v2.61.3: Solo agregar timezone si no hay uno ya presente en la cadena
    # El issue_time puede incluir offset como "13:21:00-05:00" → ya tiene zona horaria
    if fecha_emision and "T" in fecha_emision:
        time_part = fecha_emision.split("T", 1)[1]
        # Verificar si ya tiene timezone: ±HH:MM al final, o Z
        has_tz = bool(re.search(r"[+-]\d{2}:\d{2}$", time_part)) or time_part.endswith("Z")
        if not has_tz:
            fecha_emision = f"{fecha_emision}-05:00"  # UTC-5 (Colombia)

    # Emisor
    supplier_party = _party_ubl(invoice_root, "AccountingSupplierParty")
    emisor_nit = ""
    emisor_razon_social = ""
    emisor_direccion = ""
    emisor_email = ""
    emisor_telefono = ""
    emisor_actividad_ciiu = ""

    if supplier_party is not None:
        tax_scheme = first(supplier_party, ".//*[local-name()='PartyTaxScheme']")
        if tax_scheme is not None:
            emisor_nit = text(first(tax_scheme, ".//*[local-name()='CompanyID']")) or ""
            # WARNING: FALLBACK: Algunos XMLs tienen RegistrationName directamente en PartyTaxScheme
            # (ej: <cac:PartyTaxScheme><cbc:RegistrationName>...</cbc:RegistrationName>)
            if not emisor_razon_social:
                emisor_razon_social = (
                    text(first(tax_scheme, ".//*[local-name()='RegistrationName']")) or ""
                )
        legal_entity = first(supplier_party, ".//*[local-name()='PartyLegalEntity']")
        if legal_entity is not None:
            razon_social_legal = (
                text(first(legal_entity, ".//*[local-name()='RegistrationName']")) or ""
            )
            if razon_social_legal:
                emisor_razon_social = razon_social_legal

        # Dirección del emisor
        physical_location = first(supplier_party, ".//*[local-name()='PhysicalLocation']")
        if physical_location is not None:
            address = first(physical_location, ".//*[local-name()='Address']")
            if address is not None:
                address_lines = xpath(
                    address, ".//*[local-name()='AddressLine']//*[local-name()='Line']"
                )
                if address_lines:
                    emisor_direccion = sanitize_text(
                        " ".join([text(line) for line in address_lines if text(line)])
                    )

        # Contacto (email, teléfono)
        contact = first(supplier_party, ".//*[local-name()='Contact']")
        if contact is not None:
            emisor_email = text(first(contact, ".//*[local-name()='ElectronicMail']")) or ""
            emisor_telefono = text(first(contact, ".//*[local-name()='Telephone']")) or ""

        # CIIU (IndustryClassificationCode)
        emisor_actividad_ciiu = (
            text(first(supplier_party, ".//*[local-name()='IndustryClassificationCode']")) or ""
        )

    emisor_nit = normalize_nit(emisor_nit) or ""
    emisor_razon_social = sanitize_text(emisor_razon_social)
    emisor_direccion = sanitize_text(emisor_direccion)
    emisor_email = sanitize_text(emisor_email)
    emisor_telefono = sanitize_text(emisor_telefono)
    emisor_actividad_ciiu = sanitize_text(emisor_actividad_ciiu)

    # Receptor
    customer_party = _party_ubl(invoice_root, "AccountingCustomerParty")
    receptor_nit = ""
    receptor_razon_social = ""
    receptor_direccion = ""
    receptor_email = ""
    receptor_telefono = ""

    if customer_party is not None:
        tax_scheme = first(customer_party, ".//*[local-name()='PartyTaxScheme']")
        if tax_scheme is not None:
            receptor_nit = text(first(tax_scheme, ".//*[local-name()='CompanyID']")) or ""
            # WARNING: FALLBACK: Algunos XMLs tienen RegistrationName directamente en PartyTaxScheme
            # (ej: <cac:PartyTaxScheme><cbc:RegistrationName>...</cbc:RegistrationName>)
            if not receptor_razon_social:
                receptor_razon_social = (
                    text(first(tax_scheme, ".//*[local-name()='RegistrationName']")) or ""
                )
        legal_entity = first(customer_party, ".//*[local-name()='PartyLegalEntity']")
        if legal_entity is not None:
            razon_social_legal = (
                text(first(legal_entity, ".//*[local-name()='RegistrationName']")) or ""
            )
            if razon_social_legal:
                receptor_razon_social = razon_social_legal

        # Dirección del receptor
        physical_location = first(customer_party, ".//*[local-name()='PhysicalLocation']")
        if physical_location is not None:
            address = first(physical_location, ".//*[local-name()='Address']")
            if address is not None:
                address_lines = xpath(
                    address, ".//*[local-name()='AddressLine']//*[local-name()='Line']"
                )
                if address_lines:
                    receptor_direccion = sanitize_text(
                        " ".join([text(line) for line in address_lines if text(line)])
                    )

        # Contacto (email, teléfono)
        contact = first(customer_party, ".//*[local-name()='Contact']")
        if contact is not None:
            receptor_email = text(first(contact, ".//*[local-name()='ElectronicMail']")) or ""
            receptor_telefono = text(first(contact, ".//*[local-name()='Telephone']")) or ""

    receptor_nit = normalize_nit(receptor_nit) or ""
    receptor_razon_social = sanitize_text(receptor_razon_social)
    receptor_direccion = sanitize_text(receptor_direccion)
    receptor_email = sanitize_text(receptor_email)
    receptor_telefono = sanitize_text(receptor_telefono)

    # Metadatos UBL
    ubl_version = text(first(invoice_root, ".//*[local-name()='UBLVersionID']")) or ""
    customization_id = text(first(invoice_root, ".//*[local-name()='CustomizationID']")) or ""
    profile_id = text(first(invoice_root, ".//*[local-name()='ProfileID']")) or ""
    profile_execution_id = (
        text(first(invoice_root, ".//*[local-name()='ProfileExecutionID']")) or ""
    )
    invoice_type_code = text(first(invoice_root, ".//*[local-name()='InvoiceTypeCode']")) or ""

    # Extraer prefijo y consecutivo del número (ej: "FST355" → prefijo="FST", consecutivo=355)
    prefijo = ""
    consecutivo = 0
    if numero:
        # Intentar separar prefijo y número
        match = re.match(r"^([A-Za-z]+)(\d+)$", numero.strip())
        if match:
            prefijo = match.group(1)
            with contextlib.suppress(ValueError):
                consecutivo = int(match.group(2))

    # Autorización DIAN (desde DianExtensions)
    autorizacion_numero = ""
    autorizacion_prefijo = ""
    autorizacion_rango_desde = None
    autorizacion_rango_hasta = None
    autorizacion_vigencia_inicio = None
    autorizacion_vigencia_fin = None

    dian_extensions = first(invoice_root, ".//*[local-name()='DianExtensions']")
    if dian_extensions is not None:
        invoice_control = first(dian_extensions, ".//*[local-name()='InvoiceControl']")
        if invoice_control is not None:
            autorizacion_numero = (
                text(first(invoice_control, ".//*[local-name()='InvoiceAuthorization']")) or ""
            )
            authorized_invoices = first(invoice_control, ".//*[local-name()='AuthorizedInvoices']")
            if authorized_invoices is not None:
                autorizacion_prefijo = (
                    text(first(authorized_invoices, ".//*[local-name()='Prefix']")) or ""
                )
                desde_str = text(first(authorized_invoices, ".//*[local-name()='From']")) or ""
                hasta_str = text(first(authorized_invoices, ".//*[local-name()='To']")) or ""
                try:
                    autorizacion_rango_desde = int(desde_str) if desde_str else None
                    autorizacion_rango_hasta = int(hasta_str) if hasta_str else None
                except ValueError:
                    pass
            auth_period = first(invoice_control, ".//*[local-name()='AuthorizationPeriod']")
            if auth_period is not None:
                autorizacion_vigencia_inicio = (
                    text(first(auth_period, ".//*[local-name()='StartDate']")) or ""
                )
                autorizacion_vigencia_fin = (
                    text(first(auth_period, ".//*[local-name()='EndDate']")) or ""
                )

    # QR Code y URL
    qr_code = ""
    qr_url = ""
    if dian_extensions is not None:
        qr_code_elem = first(dian_extensions, ".//*[local-name()='QRCode']")
        if qr_code_elem is not None:
            qr_code = text(qr_code_elem) or ""
            # Extraer URL del QR code si está presente
            if qr_code and "https://" in qr_code:
                url_match = re.search(r"https://[^\s]+", qr_code)
                if url_match:
                    qr_url = url_match.group(0)

    # Totales
    monetary_total = first(invoice_root, ".//*[local-name()='LegalMonetaryTotal']")
    subtotal_str = "0.00"
    impuestos_str = "0.00"
    total_str = "0.00"
    moneda = "COP"

    if monetary_total is not None:
        line_extension_amount = (
            text(first(monetary_total, ".//*[local-name()='LineExtensionAmount']")) or "0.00"
        )
        tax_inclusive_amount = (
            text(first(monetary_total, ".//*[local-name()='TaxInclusiveAmount']")) or "0.00"
        )
        payable_amount = text(first(monetary_total, ".//*[local-name()='PayableAmount']")) or "0.00"
        currency_id = (
            attr(first(monetary_total, ".//*[local-name()='LineExtensionAmount']"), "currencyID")
            or "COP"
        )

        # Normalizar valores (parseo directo -- ver _decimal_desde_xml())
        subtotal_decimal = _decimal_desde_xml(line_extension_amount)
        tax_inclusive_decimal = _decimal_desde_xml(tax_inclusive_amount)
        payable_decimal = _decimal_desde_xml(payable_amount)

        # Calcular impuestos: TaxInclusiveAmount - LineExtensionAmount
        # Esto es más preciso que PayableAmount - LineExtensionAmount porque
        # PayableAmount puede incluir descuentos/cargos adicionales
        impuestos_decimal = tax_inclusive_decimal - subtotal_decimal
        if impuestos_decimal < Decimal("0.00"):
            impuestos_decimal = Decimal("0.00")

        # Usar PayableAmount como total (puede incluir descuentos/cargos)
        # Si PayableAmount no está disponible, usar TaxInclusiveAmount
        if payable_decimal > Decimal("0.00"):
            total_decimal = payable_decimal
        else:
            total_decimal = tax_inclusive_decimal

        # Convertir a strings normalizados
        subtotal_str = f"{subtotal_decimal:.2f}"
        impuestos_str = f"{impuestos_decimal:.2f}"
        total_str = f"{total_decimal:.2f}"
        moneda = normalize_currency(currency_id)

    # Construir DTO (FASE 3: incluir type base para compatibilidad)
    # --- Items (InvoiceLine) ---
    items = []
    invoice_lines = xpath(invoice_root, ".//*[local-name()='InvoiceLine']")
    for line_elem in invoice_lines:
        linea_id = text(first(line_elem, ".//*[local-name()='ID']")) or ""
        descripcion = text(first(line_elem, ".//*[local-name()='Description']")) or ""
        cantidad_str = text(first(line_elem, ".//*[local-name()='InvoicedQuantity']")) or "1"
        qty_elem = first(line_elem, ".//*[local-name()='InvoicedQuantity']")
        unidad_medida = attr(qty_elem, "unitCode") or "UND" if qty_elem is not None else "UND"

        valor_unitario_str = (
            text(first(line_elem, ".//*[local-name()='Price']//*[local-name()='PriceAmount']"))
            or "0"
        )
        # Subtotal real de la linea: LineExtensionAmount del XML manda sobre cantidad x precio de
        # lista -- un AllowanceCharge a nivel de LINEA (descuento o cargo) hace que difieran
        # (hallazgo real 395A231913, 2026-11-03: Price=24990 pero LineExtensionAmount=17129.46 por
        # un descuento de linea en cac:AllowanceCharge que el XML ya aplico). Mismo principio ya
        # usado para el IVA: el monto que el XML ya calculo manda, no se recalcula. Sin el nodo, se
        # recalcula cantidad x precio (compatibilidad con XML sin este campo).
        linea_extension_str = text(first(line_elem, "./*[local-name()='LineExtensionAmount']"))
        sellers_id = first(
            line_elem, ".//*[local-name()='SellersItemIdentification']//*[local-name()='ID']"
        )
        codigo = text(sellers_id) or "" if sellers_id is not None else ""

        # IVA del item: el monto del XML manda (AIU); sin monto, subtotal x tarifa
        porcentaje_iva, iva_xml, codigo_exencion_iva = _iva_de_linea(line_elem)

        cantidad_dec = _decimal_desde_xml(cantidad_str, default="1")
        valor_unitario_dec = _decimal_desde_xml(valor_unitario_str, default="0")

        if linea_extension_str:
            subtotal_item = _decimal_desde_xml(linea_extension_str)
            if cantidad_dec:
                valor_unitario_dec = subtotal_item / cantidad_dec
        else:
            subtotal_item = cantidad_dec * valor_unitario_dec
        iva_item = (
            iva_xml if iva_xml is not None else subtotal_item * porcentaje_iva / Decimal("100")
        )
        total_item = subtotal_item + iva_item

        items.append(
            {
                "linea_id": sanitize_text(linea_id),
                "codigo": sanitize_text(codigo),
                "descripcion": sanitize_text(descripcion),
                "cantidad": cantidad_dec,
                "unidad_medida": sanitize_text(unidad_medida),
                "valor_unitario": valor_unitario_dec,
                "porcentaje_iva": porcentaje_iva,
                "valor_iva": iva_item,
                "codigo_exencion_iva": codigo_exencion_iva,
                "subtotal": subtotal_item,
                "total": total_item,
            }
        )

    dto = {
        "document_type": "invoice.ubl21",
        "type": "invoice",  # Tipo base para router de validaciones
        "numero": numero,
        "prefijo": prefijo,
        "consecutivo": consecutivo,
        "identificadores": {
            "cufe": cufe,
            "numero": numero,
        },
        "fecha_emision": fecha_emision,
        "emisor": {
            "nit": emisor_nit,
            "razon_social": emisor_razon_social,
            "direccion": emisor_direccion,
            "email": emisor_email,
            "telefono": emisor_telefono,
            "actividad_ciiu": emisor_actividad_ciiu,
        },
        "receptor": {
            "nit": receptor_nit,
            "razon_social": receptor_razon_social,
            "direccion": receptor_direccion,
            "email": receptor_email,
            "telefono": receptor_telefono,
        },
        "totales": {
            "moneda": moneda,
            "subtotal": subtotal_str,
            "impuestos": impuestos_str,
            "total": total_str,
            **_extract_retentions(invoice_root),
        },
        "items": items,
        # Metadatos UBL
        "ubl_version": ubl_version,
        "customization_id": customization_id,
        "profile_id": profile_id,
        "profile_execution_id": profile_execution_id,
        "invoice_type_code": invoice_type_code,
        # Autorización DIAN
        "autorizacion": {
            "numero": autorizacion_numero,
            "prefijo": autorizacion_prefijo,
            "rango_desde": autorizacion_rango_desde,
            "rango_hasta": autorizacion_rango_hasta,
            "vigencia_inicio": autorizacion_vigencia_inicio,
            "vigencia_fin": autorizacion_vigencia_fin,
        },
        # QR Code
        "qr_code": qr_code,
        "qr_url": qr_url,
    }

    return dto


def _parse_credit_note_ubl21(credit_note_root: etree._Element) -> dict[str, Any]:
    """
    Parsea CreditNote UBL 2.1 a DTO.

    Args:
        credit_note_root: Element raíz de CreditNote

    Returns:
        Dict con DTO JSON unificado
    """
    # Número (hijo directo primero, mismo bug real que _parse_invoice_ubl21:
    # ver comentario ahí -- ID anidado como PartyIdentification/ID puede
    # preceder al cbc:ID real de la nota crédito)
    numero_elem = first(credit_note_root, "*[local-name()='ID']")
    if numero_elem is None:
        numero_elem = first(credit_note_root, ".//*[local-name()='ID']")
    numero = text(numero_elem)
    if not numero:
        raise ValueError("Falta campo obligatorio: ID (número de nota crédito)")
    numero = sanitize_text(numero)

    # CUDE/UUID
    cude = text(first(credit_note_root, ".//*[local-name()='UUID']")) or ""
    cude = sanitize_text(cude)

    # Fecha de emisión
    issue_date = text(first(credit_note_root, ".//*[local-name()='IssueDate']")) or ""
    issue_time = text(first(credit_note_root, ".//*[local-name()='IssueTime']")) or ""

    fecha_emision = issue_date
    if (
        issue_time and issue_date
    ):  # sin IssueDate no hay fecha: una hora sola no se completa con nada
        fecha_emision = f"{issue_date}T{issue_time}"
    # WARNING: v2.61.3: Solo agregar timezone si no hay uno ya presente en la cadena
    # El issue_time puede incluir offset como "16:59:00-05:00" → ya tiene zona horaria
    if fecha_emision and "T" in fecha_emision:
        time_part = fecha_emision.split("T", 1)[1]
        has_tz = bool(re.search(r"[+-]\d{2}:\d{2}$", time_part)) or time_part.endswith("Z")
        if not has_tz:
            fecha_emision = f"{fecha_emision}-05:00"

    # Emisor
    supplier_party = _party_ubl(credit_note_root, "AccountingSupplierParty")
    emisor_nit = ""
    emisor_razon_social = ""
    emisor_direccion = ""
    emisor_email = ""
    emisor_telefono = ""

    if supplier_party is not None:
        tax_scheme = first(supplier_party, ".//*[local-name()='PartyTaxScheme']")
        if tax_scheme is not None:
            emisor_nit = text(first(tax_scheme, ".//*[local-name()='CompanyID']")) or ""
            # WARNING: FALLBACK: Algunos XMLs tienen RegistrationName directamente en PartyTaxScheme
            # (ej: <cac:PartyTaxScheme><cbc:RegistrationName>...</cbc:RegistrationName>)
            if not emisor_razon_social:
                emisor_razon_social = (
                    text(first(tax_scheme, ".//*[local-name()='RegistrationName']")) or ""
                )
        legal_entity = first(supplier_party, ".//*[local-name()='PartyLegalEntity']")
        if legal_entity is not None:
            razon_social_legal = (
                text(first(legal_entity, ".//*[local-name()='RegistrationName']")) or ""
            )
            if razon_social_legal:
                emisor_razon_social = razon_social_legal

        # Dirección del emisor
        physical_location = first(supplier_party, ".//*[local-name()='PhysicalLocation']")
        if physical_location is not None:
            address = first(physical_location, ".//*[local-name()='Address']")
            if address is not None:
                address_lines = xpath(
                    address, ".//*[local-name()='AddressLine']//*[local-name()='Line']"
                )
                if address_lines:
                    emisor_direccion = sanitize_text(
                        " ".join([text(line) for line in address_lines if text(line)])
                    )

        # Contacto (email, teléfono)
        contact = first(supplier_party, ".//*[local-name()='Contact']")
        if contact is not None:
            emisor_email = text(first(contact, ".//*[local-name()='ElectronicMail']")) or ""
            emisor_telefono = text(first(contact, ".//*[local-name()='Telephone']")) or ""

    emisor_nit = normalize_nit(emisor_nit) or ""
    emisor_razon_social = sanitize_text(emisor_razon_social)
    emisor_direccion = sanitize_text(emisor_direccion)
    emisor_email = sanitize_text(emisor_email)
    emisor_telefono = sanitize_text(emisor_telefono)

    # Receptor
    customer_party = _party_ubl(credit_note_root, "AccountingCustomerParty")
    receptor_nit = ""
    receptor_razon_social = ""
    receptor_direccion = ""
    receptor_email = ""
    receptor_telefono = ""

    if customer_party is not None:
        tax_scheme = first(customer_party, ".//*[local-name()='PartyTaxScheme']")
        if tax_scheme is not None:
            receptor_nit = text(first(tax_scheme, ".//*[local-name()='CompanyID']")) or ""
            # WARNING: FALLBACK: Algunos XMLs tienen RegistrationName directamente en PartyTaxScheme
            # (ej: <cac:PartyTaxScheme><cbc:RegistrationName>...</cbc:RegistrationName>)
            if not receptor_razon_social:
                receptor_razon_social = (
                    text(first(tax_scheme, ".//*[local-name()='RegistrationName']")) or ""
                )
        legal_entity = first(customer_party, ".//*[local-name()='PartyLegalEntity']")
        if legal_entity is not None:
            razon_social_legal = (
                text(first(legal_entity, ".//*[local-name()='RegistrationName']")) or ""
            )
            if razon_social_legal:
                receptor_razon_social = razon_social_legal

        # Dirección del receptor
        physical_location = first(customer_party, ".//*[local-name()='PhysicalLocation']")
        if physical_location is not None:
            address = first(physical_location, ".//*[local-name()='Address']")
            if address is not None:
                address_lines = xpath(
                    address, ".//*[local-name()='AddressLine']//*[local-name()='Line']"
                )
                if address_lines:
                    receptor_direccion = sanitize_text(
                        " ".join([text(line) for line in address_lines if text(line)])
                    )

        # Contacto (email, teléfono)
        contact = first(customer_party, ".//*[local-name()='Contact']")
        if contact is not None:
            receptor_email = text(first(contact, ".//*[local-name()='ElectronicMail']")) or ""
            receptor_telefono = text(first(contact, ".//*[local-name()='Telephone']")) or ""

    receptor_nit = normalize_nit(receptor_nit) or ""
    receptor_razon_social = sanitize_text(receptor_razon_social)
    receptor_direccion = sanitize_text(receptor_direccion)
    receptor_email = sanitize_text(receptor_email)
    receptor_telefono = sanitize_text(receptor_telefono)

    # Motivo completo (Note)
    motivo_completo = text(first(credit_note_root, ".//*[local-name()='Note']")) or ""
    motivo_completo = sanitize_text(motivo_completo)

    # Totales
    monetary_total = first(credit_note_root, ".//*[local-name()='LegalMonetaryTotal']")
    subtotal_str = "0.00"
    impuestos_str = "0.00"
    total_str = "0.00"
    moneda = "COP"

    if monetary_total is not None:
        line_extension_amount = (
            text(first(monetary_total, ".//*[local-name()='LineExtensionAmount']")) or "0.00"
        )
        tax_inclusive_amount = (
            text(first(monetary_total, ".//*[local-name()='TaxInclusiveAmount']")) or "0.00"
        )
        payable_amount = text(first(monetary_total, ".//*[local-name()='PayableAmount']")) or "0.00"
        currency_id = (
            attr(first(monetary_total, ".//*[local-name()='LineExtensionAmount']"), "currencyID")
            or "COP"
        )

        # Normalizar valores (parseo directo -- ver _decimal_desde_xml())
        subtotal_decimal = _decimal_desde_xml(line_extension_amount)
        tax_inclusive_decimal = _decimal_desde_xml(tax_inclusive_amount)
        payable_decimal = _decimal_desde_xml(payable_amount)

        # Calcular impuestos: TaxInclusiveAmount - LineExtensionAmount
        # Esto es más preciso que PayableAmount - LineExtensionAmount porque
        # PayableAmount puede incluir descuentos/cargos adicionales
        impuestos_decimal = tax_inclusive_decimal - subtotal_decimal
        if impuestos_decimal < Decimal("0.00"):
            impuestos_decimal = Decimal("0.00")

        # Usar PayableAmount como total (puede incluir descuentos/cargos)
        # Si PayableAmount no está disponible, usar TaxInclusiveAmount
        if payable_decimal > Decimal("0.00"):
            total_decimal = payable_decimal
        else:
            total_decimal = tax_inclusive_decimal

        # Convertir a strings normalizados
        subtotal_str = f"{subtotal_decimal:.2f}"
        impuestos_str = f"{impuestos_decimal:.2f}"
        total_str = f"{total_decimal:.2f}"
        moneda = normalize_currency(currency_id)

    # Retenciones
    retenciones = _extract_retentions(credit_note_root)

    # --- Items (CreditNoteLine) ---
    items = []
    credit_note_lines = xpath(credit_note_root, ".//*[local-name()='CreditNoteLine']")
    for line_elem in credit_note_lines:
        linea_id = text(first(line_elem, ".//*[local-name()='ID']")) or ""
        descripcion = text(first(line_elem, ".//*[local-name()='Description']")) or ""
        cantidad_str = text(first(line_elem, ".//*[local-name()='CreditedQuantity']")) or "1"
        qty_elem = first(line_elem, ".//*[local-name()='CreditedQuantity']")
        unidad_medida = attr(qty_elem, "unitCode") or "UND" if qty_elem is not None else "UND"

        valor_unitario_str = (
            text(first(line_elem, ".//*[local-name()='Price']//*[local-name()='PriceAmount']"))
            or "0"
        )
        # Subtotal real de la linea: LineExtensionAmount del XML manda sobre cantidad x precio de
        # lista -- un AllowanceCharge a nivel de LINEA (descuento o cargo) hace que difieran
        # (hallazgo real 395A231913, 2026-11-03: Price=24990 pero LineExtensionAmount=17129.46 por
        # un descuento de linea en cac:AllowanceCharge que el XML ya aplico). Mismo principio ya
        # usado para el IVA: el monto que el XML ya calculo manda, no se recalcula. Sin el nodo, se
        # recalcula cantidad x precio (compatibilidad con XML sin este campo).
        linea_extension_str = text(first(line_elem, "./*[local-name()='LineExtensionAmount']"))
        sellers_id = first(
            line_elem, ".//*[local-name()='SellersItemIdentification']//*[local-name()='ID']"
        )
        codigo = text(sellers_id) or "" if sellers_id is not None else ""

        # IVA del item: el monto del XML manda (AIU); sin monto, subtotal x tarifa
        porcentaje_iva, iva_xml, codigo_exencion_iva = _iva_de_linea(line_elem)

        cantidad_dec = _decimal_desde_xml(cantidad_str, default="1")
        valor_unitario_dec = _decimal_desde_xml(valor_unitario_str, default="0")

        if linea_extension_str:
            subtotal_item = _decimal_desde_xml(linea_extension_str)
            if cantidad_dec:
                valor_unitario_dec = subtotal_item / cantidad_dec
        else:
            subtotal_item = cantidad_dec * valor_unitario_dec
        iva_item = (
            iva_xml if iva_xml is not None else subtotal_item * porcentaje_iva / Decimal("100")
        )
        total_item = subtotal_item + iva_item

        items.append(
            {
                "linea_id": sanitize_text(linea_id),
                "codigo": sanitize_text(codigo),
                "descripcion": sanitize_text(descripcion),
                "cantidad": cantidad_dec,
                "unidad_medida": sanitize_text(unidad_medida),
                "valor_unitario": valor_unitario_dec,
                "porcentaje_iva": porcentaje_iva,
                "valor_iva": iva_item,
                "codigo_exencion_iva": codigo_exencion_iva,
                "subtotal": subtotal_item,
                "total": total_item,
            }
        )

    # Referencia a factura
    ref_factura_numero = ""
    ref_factura_cufe = ""
    motivo_discrepancy = ""

    # Buscar DiscrepancyResponse (referencia a factura - método alternativo)
    discrepancy = first(credit_note_root, ".//*[local-name()='DiscrepancyResponse']")
    if discrepancy is not None:
        ref_factura_numero = text(first(discrepancy, ".//*[local-name()='ReferenceID']")) or ""
        motivo_discrepancy = text(first(discrepancy, ".//*[local-name()='Description']")) or ""

    # Buscar InvoiceDocumentReference dentro de BillingReference (método principal UBL 2.1)
    # WARNING: PATRÓN: <cac:BillingReference><cac:InvoiceDocumentReference><cbc:ID>...</cbc:ID></cac:InvoiceDocumentReference></cac:BillingReference>
    # Usar xpath() directamente para mayor robustez
    try:
        billing_refs = xpath(credit_note_root, ".//*[local-name()='BillingReference']")
        if billing_refs:
            billing_ref = billing_refs[0]
            invoice_refs = xpath(billing_ref, ".//*[local-name()='InvoiceDocumentReference']")
            if invoice_refs:
                invoice_ref = invoice_refs[0]
                # Buscar ID dentro de InvoiceDocumentReference (hijo directo primero)
                id_elems = xpath(invoice_ref, "*[local-name()='ID']")
                if not id_elems:
                    id_elems = xpath(invoice_ref, ".//*[local-name()='ID']")
                if id_elems:
                    ref_id = text(id_elems[0])
                    if ref_id and ref_id.strip():
                        ref_factura_numero = ref_id.strip()
                # Buscar UUID dentro de InvoiceDocumentReference (hijo directo primero)
                uuid_elems = xpath(invoice_ref, "*[local-name()='UUID']")
                if not uuid_elems:
                    uuid_elems = xpath(invoice_ref, ".//*[local-name()='UUID']")
                if uuid_elems:
                    ref_uuid = text(uuid_elems[0])
                    if ref_uuid and ref_uuid.strip():
                        ref_factura_cufe = ref_uuid.strip()
    except Exception as e:
        import logging

        log_parser = logging.getLogger("document_parser.xml_parser")
        log_parser.warning(f"Error extrayendo referencia desde BillingReference: {e}")

    # Fallback: buscar InvoiceDocumentReference directamente (sin BillingReference)
    if not ref_factura_numero and not ref_factura_cufe:
        try:
            invoice_refs = xpath(credit_note_root, ".//*[local-name()='InvoiceDocumentReference']")
            if invoice_refs:
                invoice_ref = invoice_refs[0]
                # Buscar ID (hijo directo primero)
                id_elems = xpath(invoice_ref, "*[local-name()='ID']")
                if not id_elems:
                    id_elems = xpath(invoice_ref, ".//*[local-name()='ID']")
                if id_elems:
                    ref_id = text(id_elems[0])
                    if ref_id and ref_id.strip():
                        ref_factura_numero = ref_id.strip()
                # Buscar UUID (hijo directo primero)
                uuid_elems = xpath(invoice_ref, "*[local-name()='UUID']")
                if not uuid_elems:
                    uuid_elems = xpath(invoice_ref, ".//*[local-name()='UUID']")
                if uuid_elems:
                    ref_uuid = text(uuid_elems[0])
                    if ref_uuid and ref_uuid.strip():
                        ref_factura_cufe = ref_uuid.strip()
        except Exception as e:
            import logging

            log_parser = logging.getLogger("document_parser.xml_parser")
            log_parser.warning(
                f"Error extrayendo referencia desde InvoiceDocumentReference directo: {e}"
            )

    ref_factura_numero = sanitize_text(ref_factura_numero) if ref_factura_numero else ""
    ref_factura_cufe = sanitize_text(ref_factura_cufe) if ref_factura_cufe else ""
    motivo_discrepancy = sanitize_text(motivo_discrepancy) if motivo_discrepancy else ""

    # WARNING: DEBUG: Log para diagnóstico de extracción de referencia
    import logging

    log_parser = logging.getLogger("document_parser.xml_parser")
    if ref_factura_numero or ref_factura_cufe:
        log_parser.debug(
            f"Referencia extraída de CreditNote: numero='{ref_factura_numero}', cufe='{ref_factura_cufe}'"
        )
    else:
        log_parser.warning("No se pudo extraer referencia a factura desde CreditNote XML")
        # WARNING: DEBUG: Intentar extraer manualmente para diagnóstico
        try:
            billing_refs_debug = xpath(credit_note_root, ".//*[local-name()='BillingReference']")
            log_parser.debug(f"BillingReference encontrados: {len(billing_refs_debug)}")
            if billing_refs_debug:
                invoice_refs_debug = xpath(
                    billing_refs_debug[0], ".//*[local-name()='InvoiceDocumentReference']"
                )
                log_parser.debug(f"InvoiceDocumentReference encontrados: {len(invoice_refs_debug)}")
                if invoice_refs_debug:
                    id_elems_debug = xpath(invoice_refs_debug[0], ".//*[local-name()='ID']")
                    uuid_elems_debug = xpath(invoice_refs_debug[0], ".//*[local-name()='UUID']")
                    log_parser.debug(
                        f"ID elements: {len(id_elems_debug)}, UUID elements: {len(uuid_elems_debug)}"
                    )
        except Exception as e:
            log_parser.debug(f"Error en diagnóstico: {e}")

    # Usar motivo completo (Note) si está disponible, sino usar motivo de DiscrepancyResponse
    motivo_final = motivo_completo if motivo_completo else motivo_discrepancy

    # Construir DTO (FASE 3: incluir type base para compatibilidad)
    dto = {
        "document_type": "creditnote.ubl21",
        "type": "creditnote",  # Tipo base para router de validaciones
        "numero": numero,
        "identificadores": {
            "cude": cude,
            "cufe": cude,  # Alias para compatibilidad
            "numero": numero,
        },
        "fecha_emision": fecha_emision,
        "emisor": {
            "nit": emisor_nit,
            "razon_social": emisor_razon_social,
            "direccion": emisor_direccion,
            "email": emisor_email,
            "telefono": emisor_telefono,
        },
        "receptor": {
            "nit": receptor_nit,
            "razon_social": receptor_razon_social,
            "direccion": receptor_direccion,
            "email": receptor_email,
            "telefono": receptor_telefono,
        },
        "totales": {
            "moneda": moneda,
            "subtotal": subtotal_str,
            "impuestos": impuestos_str,
            "total": total_str,
            **retenciones,
        },
        "items": items,
        "referencia": {
            "numero": ref_factura_numero,
            "cufe": ref_factura_cufe,
            "tipo": "invoice",
        },
        "motivo": motivo_final,
    }

    return dto
