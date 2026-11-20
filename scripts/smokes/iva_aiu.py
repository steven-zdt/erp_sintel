"""
Smoke de la modalidad del IVA AIU (2026-11-18): Facturas y Ventas distinguen la factura AIU (IVA solo sobre la
utilidad) con la evidencia del XML.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\iva_aiu.py

upload-ubl de una factura AIU (nota «Contrato de servicios AIU» + base gravable reducida) -> AIU; una con la
nota pero IVA sobre todo -> REVISAR; filtro del listado y del DataTable; confirmar (OPERADOR 403, sin soporte
4xx, ADMIN 200 con historial); DataTable de Ventas filtrado por aplica_aiu. Limpia todo lo AIUSMK.
"""

from __future__ import annotations

import datetime as dt
import io

from django.apps import apps

TAG = "AIUSMK"
FAC = "/api/v1/facturas/"
VEN = "/api/v1/ventas/"
NIT_CLIENTE = "900298074"

NS = (
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'
)
NOTA = "Contrato de servicios AIU por concepto de: mano de obra, instalaciones electricas"


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _xml(numero, emisor, cufe, valor, base, iva):
    total = f"{float(valor) + float(iva):.2f}"
    return (
        f'<?xml version="1.0"?><Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" {NS}>'
        f'<cbc:ID>{numero}</cbc:ID><cbc:UUID schemeName="CUFE-SHA384">{cufe}</cbc:UUID>'
        f"<cbc:IssueDate>{dt.date.today().isoformat()}</cbc:IssueDate>"
        "<cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme>"
        f"<cbc:CompanyID>{emisor}</cbc:CompanyID><cbc:RegistrationName>{TAG} emisor</cbc:RegistrationName>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty>"
        "<cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme>"
        f"<cbc:CompanyID>{NIT_CLIENTE}</cbc:CompanyID><cbc:RegistrationName>{TAG} cliente</cbc:RegistrationName>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty>"
        f"<cac:TaxTotal><cbc:TaxAmount>{iva}</cbc:TaxAmount></cac:TaxTotal>"
        f"<cac:LegalMonetaryTotal><cbc:LineExtensionAmount>{valor}</cbc:LineExtensionAmount>"
        f"<cbc:TaxExclusiveAmount>{base}</cbc:TaxExclusiveAmount>"
        f"<cbc:TaxInclusiveAmount>{total}</cbc:TaxInclusiveAmount>"
        f"<cbc:PayableAmount>{total}</cbc:PayableAmount></cac:LegalMonetaryTotal>"
        f"<cac:InvoiceLine><cbc:ID>1</cbc:ID><cbc:Note>{NOTA}</cbc:Note>"
        f'<cbc:InvoicedQuantity unitCode="94">1</cbc:InvoicedQuantity>'
        f"<cbc:LineExtensionAmount>{valor}</cbc:LineExtensionAmount>"
        f"<cac:TaxTotal><cbc:TaxAmount>{iva}</cbc:TaxAmount><cac:TaxSubtotal>"
        f"<cbc:TaxableAmount>{base}</cbc:TaxableAmount><cbc:TaxAmount>{iva}</cbc:TaxAmount>"
        "<cac:TaxCategory><cbc:Percent>19.00</cbc:Percent><cac:TaxScheme><cbc:ID>01</cbc:ID>"
        "</cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>"
        f"<cac:Item><cbc:Description>{TAG} obra civil</cbc:Description></cac:Item>"
        f"<cac:Price><cbc:PriceAmount>{valor}</cbc:PriceAmount></cac:Price></cac:InvoiceLine></Invoice>"
    ).encode()


def _limpiar():
    for _ in range(4):
        pendientes = 0
        for consulta in (
            lambda: _m("ventas.Venta").filter(factura_asociada__numero__startswith=TAG),
            lambda: _m("clientes.Cartera").filter(numero_factura__startswith=TAG),
            lambda: _m("facturas.ItemFactura").filter(factura__numero__startswith=TAG),
            lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        ):
            try:
                consulta().delete()
            except Exception:  # noqa: BLE001 - PROTECT: otra vuelta
                pendientes += 1
        if not pendientes:
            return


def _subir(api, user, xml):
    return api(
        "POST",
        f"{FAC}upload-ubl/?async=false",
        user,
        files={"file": ("aiu.xml", io.BytesIO(xml), "text/xml")},
    )


def _dt(n_columnas, indice, valor):
    columnas = [{"search": {"value": ""}} for _ in range(n_columnas)]
    columnas[indice] = {"search": {"value": valor}}
    return {"draw": 1, "start": 0, "length": 50, "columns": columnas}


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()
    api, chk, admin = ctx.api, ctx.check, ctx.admin
    nit = apps.get_model("empresa.Empresa").get_solo().nit
    F = _m("facturas.Factura")

    # ---- 1. Factura AIU: nota + base gravable reducida ----
    num_aiu = f"{TAG}-V1"
    r = _subir(
        api,
        admin,
        _xml(num_aiu, nit, f"{TAG}cufeaiufactura000001", "3819484.00", "190974.20", "36285.10"),
    )
    chk("upload factura AIU -> 200/201", r.status_code in (200, 201), r.text[:300])
    f_aiu = F.filter(numero=num_aiu).first()
    chk(
        "se reconoce como AIU",
        f_aiu is not None and f_aiu.modalidad_iva == "AIU",
        getattr(f_aiu, "modalidad_iva", None),
    )
    if f_aiu is None:
        return
    d = _json(api("GET", f"{FAC}{f_aiu.uuid}/", admin))
    chk(
        "detalle: base gravable 190974.20 y es_aiu",
        (d.get("modalidad_iva_info") or {}).get("base_gravable") == "190974.20"
        and (d.get("iva_aiu") or {}).get("es_aiu") is True,
        str(d.get("modalidad_iva_info"))[:200],
    )

    # ---- 2. Nota AIU pero IVA sobre todo el subtotal -> REVISAR ----
    num_rev = f"{TAG}-V2"
    r = _subir(
        api,
        admin,
        _xml(num_rev, nit, f"{TAG}cufeaiurevisar000002", "6788795.00", "6788795.00", "1289871.05"),
    )
    chk("upload nota AIU con IVA pleno -> 200/201", r.status_code in (200, 201), r.text[:300])
    f_rev = F.filter(numero=num_rev).first()
    chk("queda en REVISAR", f_rev is not None and f_rev.modalidad_iva == "REVISAR")

    # ---- 3. Filtros ----
    r = api("GET", f"{FAC}?modalidad_iva=REVISAR&search={TAG}", admin)
    nums = [x.get("numero") for x in (_json(r).get("results") or [])]
    chk("listado ?modalidad_iva=REVISAR trae solo la dudosa", nums == [num_rev], str(nums))
    r = api("POST", f"{FAC}dt/?naturaleza=venta", admin, json=_dt(8, 7, "AIU"))
    filas = _json(r).get("data") or []
    chk(
        "DataTable de facturas filtrado por AIU -> 200",
        r.status_code == 200
        and num_aiu in [x.get("numero") for x in filas]
        and num_rev not in [x.get("numero") for x in filas],
        r.text[:200],
    )

    # ---- 3b. Cascada (2026-11-20): Contabilidad y DIAN ven la modalidad ----
    hoy = dt.date.today()
    if f_rev is not None and f_rev.estado == "ACEPTADA":
        r = api("GET", "/api/v1/contabilidad/pendientes/", admin)
        datos = _json(r)
        filas = datos.get("results", datos) if isinstance(datos, dict) else datos
        por_num = {x.get("numero"): x for x in (filas or []) if isinstance(x, dict)}
        fila_rev = por_num.get(num_rev) or {}
        chk(
            "Por contabilizar: la REVISAR aparece bloqueada por la modalidad",
            r.status_code == 200 and "modalidad del IVA" in (fila_rev.get("bloqueo") or ""),
            str(fila_rev)[:200],
        )
        chk(
            "Por contabilizar: la AIU no esta bloqueada",
            (por_num.get(num_aiu) or {}).get("bloqueo", "") == "",
            str(por_num.get(num_aiu))[:200],
        )
        r = api(
            "GET",
            f"/api/v1/empresas/liquidacion-periodo/?fecha_inicio={hoy.replace(day=1)}&fecha_fin={hoy}",
            admin,
        )
        ventas = _json(r).get("ventas") or {}
        chk(
            "Liquidacion DIAN: separa el contrato AIU y lista la REVISAR",
            r.status_code == 200
            and num_aiu in ((ventas.get("aiu") or {}).get("numeros") or [])
            and num_rev in (ventas.get("modalidad_por_revisar") or []),
            str({k: ventas.get(k) for k in ("aiu", "modalidad_por_revisar")})[:300],
        )
    else:
        print(
            f"   la factura subida no quedo ACEPTADA ({getattr(f_rev, 'estado', None)}): se omite la cascada"
        )

    # ---- 4. Confirmar con soporte ----
    if f_rev is not None:
        url = f"{FAC}{f_rev.uuid}/confirmar-modalidad-iva/"
        cuerpo = {
            "modalidad": "NORMAL",
            "fuente": "Contador",
            "referencia": "Smoke",
            "motivo": "IVA pleno",
        }
        chk(
            "OPERADOR confirmar -> 403",
            api("POST", url, ctx.operador, json=cuerpo).status_code == 403,
        )
        chk("VISOR confirmar -> 403", api("POST", url, ctx.visor, json=cuerpo).status_code == 403)
        r = api("POST", url, admin, json={**cuerpo, "motivo": ""})
        chk("sin motivo -> 4xx", 400 <= r.status_code < 500, str(r.status_code))
        r = api("POST", url, admin, json=cuerpo)
        info = _json(r).get("modalidad_iva_info") or {}
        chk(
            "ADMIN confirma -> 200 con historial MANUAL",
            r.status_code == 200 and info.get("origen") == "MANUAL" and info.get("historial"),
            r.text[:200],
        )
        f_rev.refresh_from_db()
        chk("sale de la bandeja (NORMAL)", f_rev.modalidad_iva == "NORMAL")

    # ---- 5. Ventas: DataTable filtrado por aplica_aiu ----
    for valor in ("true", "false"):
        r = api("POST", f"{VEN}dt/", admin, json=_dt(7, 6, valor))
        filas = _json(r).get("data") or []
        chk(
            f"DataTable de ventas aplica_aiu={valor} -> 200 y coherente",
            r.status_code == 200
            and all(bool(x.get("aplica_aiu")) == (valor == "true") for x in filas),
            r.text[:200],
        )
