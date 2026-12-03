"""
Estructura del IVA de la factura (decision del usuario 2026-12-03): el sistema identifica siempre si el IVA es
normal (19 %, 5 %, mixto con lineas sin IVA) o AIU (IVA solo sobre la utilidad, o AIU con IVA cobrado sobre todo el
valor), leyendo el XML linea por linea. Los XML de prueba reproducen FST355 (AIU), FST365 (nota AIU, IVA pleno) y
una compra mixta de supermercado con impuesto a las bolsas.
"""

from decimal import Decimal

from apps.facturas.services.estructura_iva_service import analizar_xml

_NS = (
    'xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'
)


def _impuesto(esquema, tarifa, base, valor):
    return (
        f"<cac:TaxSubtotal><cbc:TaxableAmount>{base}</cbc:TaxableAmount><cbc:TaxAmount>{valor}</cbc:TaxAmount>"
        f"<cac:TaxCategory><cbc:Percent>{tarifa}</cbc:Percent>"
        f"<cac:TaxScheme><cbc:ID>{esquema}</cbc:ID></cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal>"
    )


def _linea(n, descripcion, valor, impuestos):
    total = sum(Decimal(v) for _, _, _, v in impuestos)
    subs = "".join(_impuesto(*i) for i in impuestos)
    return (
        f"<cac:InvoiceLine><cbc:ID>{n}</cbc:ID><cbc:InvoicedQuantity>1</cbc:InvoicedQuantity>"
        f"<cbc:LineExtensionAmount>{valor}</cbc:LineExtensionAmount>"
        f"<cac:TaxTotal><cbc:TaxAmount>{total}</cbc:TaxAmount>{subs}</cac:TaxTotal>"
        f"<cac:Item><cbc:Description>{descripcion}</cbc:Description></cac:Item></cac:InvoiceLine>"
    )


def _xml(lineas, *, nota=""):
    subtotal = sum(Decimal(v) for _, v, _ in lineas)
    todos = [i for _, _, imps in lineas for i in imps]
    esquemas = sorted({i[0] for i in todos})
    cab = ""
    for e in esquemas:
        grupo = [i for i in todos if i[0] == e]
        cab += "".join(_impuesto(*i) for i in grupo)
    total_imp = sum(Decimal(i[3]) for i in todos)
    nota_xml = f"<cbc:Note>{nota}</cbc:Note>" if nota else ""
    return (
        f"<Invoice {_NS}><cbc:ID>T1</cbc:ID>{nota_xml}"
        f"<cac:TaxTotal><cbc:TaxAmount>{total_imp}</cbc:TaxAmount>{cab}</cac:TaxTotal>"
        f"<cac:LegalMonetaryTotal><cbc:LineExtensionAmount>{subtotal}</cbc:LineExtensionAmount>"
        f"</cac:LegalMonetaryTotal>"
        + "".join(_linea(n, d, v, imps) for n, (d, v, imps) in enumerate(lineas, 1))
        + "</Invoice>"
    )


AIU = "Contrato de servicios AIU por concepto de: obra civil"


def test_sin_xml_no_se_infiere_nada():
    r = analizar_xml(None)
    assert r["tipo"] == "SIN_XML"


def test_factura_normal_19():
    r = analizar_xml(
        _xml([("Obra civil", "435667.00", [("01", "19.00", "435667.00", "82776.73")])])
    )
    assert r["tipo"] == "NORMAL_19"
    assert r["iva_cabecera"] == "82776.73" and r["aiu"] is None and r["alertas"] == []


def test_factura_mixta_con_lineas_sin_iva_y_bolsas_no_es_iva():
    r = analizar_xml(
        _xml(
            [
                ("Gaseosa", "10000.00", [("01", "19.00", "10000.00", "1900.00")]),
                ("Leche", "20000.00", [("01", "0.00", "20000.00", "0.00")]),
                ("Bolsa", "0.00", [("22", "0.00", "0.00", "73.00")]),
            ]
        )
    )
    assert r["tipo"] == "NORMAL_MIXTA"
    assert r["iva_cabecera"] == "1900.00"
    assert r["por_tarifa"]["19"]["iva"] == "1900.00" and r["por_tarifa"]["0"]["lineas"] == 2
    assert r["otros_impuestos"] == {"BOLSAS": "73.00"}
    assert any("NO son IVA" in a for a in r["alertas"])


def test_lineas_al_19_y_al_5_es_mixta_no_atipica():
    r = analizar_xml(
        _xml(
            [
                ("Aseo", "100.00", [("01", "19.00", "100.00", "19.00")]),
                ("Cafe", "100.00", [("01", "5.00", "100.00", "5.00")]),
            ]
        )
    )
    assert r["tipo"] == "NORMAL_MIXTA"


def test_tarifa_atipica():
    r = analizar_xml(_xml([("Servicio", "100.00", [("01", "8.00", "100.00", "8.00")])]))
    assert r["tipo"] == "TARIFA_ATIPICA"


def test_aiu_con_iva_solo_sobre_la_utilidad():
    r = analizar_xml(
        _xml([("Mano de obra", "3819484.00", [("01", "19.00", "190974.20", "36285.10")])], nota=AIU)
    )
    assert r["tipo"] == "AIU_IVA_SOBRE_UTILIDAD"
    assert r["aiu"]["base_gravable_iva"] == "190974.20"
    assert r["aiu"]["parte_no_gravada_a_mas_i"] == "3628509.80"
    assert r["aiu"]["utilidad_sobre_contrato_pct"] == "5.00"


def test_aiu_con_iva_sobre_todo_el_valor_se_identifica_y_avisa():
    r = analizar_xml(
        _xml(
            [
                ("Suministro", "3193516.00", [("01", "19.00", "3193516.00", "606768.04")]),
                ("Mano de obra", "3595279.00", [("01", "19.00", "3595279.00", "683103.01")]),
            ],
            nota=AIU,
        )
    )
    assert r["tipo"] == "AIU_IVA_PLENO"
    assert r["aiu"]["parte_no_gravada_a_mas_i"] == "0.00"
    assert any("TODO el valor" in a or "todo el valor" in a for a in r["alertas"])
    assert any("no desglosan" in a for a in r["alertas"])


def test_aiu_con_lineas_administracion_imprevistos_utilidad():
    r = analizar_xml(
        _xml(
            [
                ("Obra civil muros", "1000.00", [("01", "0.00", "0.00", "0.00")]),
                ("Administracion 10%", "100.00", [("01", "0.00", "0.00", "0.00")]),
                ("Imprevistos 5%", "50.00", [("01", "0.00", "0.00", "0.00")]),
                ("Utilidad 5%", "50.00", [("01", "19.00", "50.00", "9.50")]),
            ],
            nota=AIU,
        )
    )
    assert r["tipo"] == "AIU_IVA_SOBRE_UTILIDAD"
    comp = r["aiu"]["componentes_en_lineas"]
    assert comp == {"ADMINISTRACION": "100.00", "IMPREVISTOS": "50.00", "UTILIDAD": "50.00"}
    assert r["aiu"]["costo_directo"] == "1000.00"
    assert r["aiu"]["porcentajes_sobre_costo_directo"]["UTILIDAD"] == "5.00"
    assert r["alertas"] == []


def test_aiu_por_desglose_sin_nota_pide_confirmar():
    r = analizar_xml(
        _xml(
            [
                ("Obra", "1000.00", [("01", "19.00", "1000.00", "190.00")]),
                ("Administracion", "100.00", [("01", "19.00", "100.00", "19.00")]),
                ("Imprevistos", "50.00", [("01", "19.00", "50.00", "9.50")]),
                ("Utilidad", "50.00", [("01", "19.00", "50.00", "9.50")]),
            ]
        )
    )
    assert r["tipo"] == "AIU_POR_DESGLOSE"


def test_base_reducida_sin_nota_aiu_se_revisa():
    r = analizar_xml(_xml([("Servicio", "1000.00", [("01", "19.00", "100.00", "19.00")])]))
    assert r["tipo"] == "REVISAR_BASE_REDUCIDA"


def test_una_linea_que_solo_menciona_utilidad_no_es_componente():
    r = analizar_xml(
        _xml(
            [("Mano de obra con utilidad incluida", "100.00", [("01", "19.00", "100.00", "19.00")])]
        )
    )
    assert r["aiu"] is None
