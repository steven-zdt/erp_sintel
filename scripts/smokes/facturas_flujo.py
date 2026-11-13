"""
CRUD y flujo secuencial de Facturas por la API:

    upload-ubl (VENTA / COMPRA, idempotencia por CUFE, XML invalido, ajeno a la empresa, VISOR 403)
    -> lectura (lista, detalle, filtros, por-estado, summary, xml) -> edicion limitada (PATCH)
    -> cambiar-estado -> transmitir / reconciliar (transporte honesto) -> items
    -> nota credito (CreditNote UBL, idempotente por CUDE) -> borrado -> import-list -> ingesta correo.

    .venv\\Scripts\\python.exe scripts\\smoke_http.py scripts\\smokes\\facturas_flujo.py

Facturas es un document store: no hay POST/PUT (405). Todo lo creado lleva FCTSMK y se borra por ORM.
"""

from __future__ import annotations

import datetime as dt
import io

from django.apps import apps

TAG = "FCTSMK"
FAC = "/api/v1/facturas/"
HOY = dt.date.today()
NIT_OTRO = "900298074"  # tercero cualquiera
NIT_AJENO1 = "800111222"
NIT_AJENO2 = "800333444"

NS = (
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"'
)


def _m(label):
    return apps.get_model(label)._default_manager


def _json(resp):
    try:
        return resp.json()
    except ValueError:
        return {}


def _empresa_nit() -> str:
    return apps.get_model("empresa.Empresa").get_solo().nit


def _xml_factura(numero, emisor, receptor, cufe, base="1000.00", total="1190.00", fecha=None):
    fecha = fecha or HOY.isoformat()
    return (
        f'<?xml version="1.0"?><Invoice {NS}><cbc:ID>{numero}</cbc:ID>'
        f'<cbc:UUID schemeName="CUFE-SHA384">{cufe}</cbc:UUID>'
        f"<cbc:IssueDate>{fecha}</cbc:IssueDate>"
        "<cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme>"
        f"<cbc:CompanyID>{emisor}</cbc:CompanyID><cbc:RegistrationName>{TAG} emisor</cbc:RegistrationName>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty>"
        "<cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme>"
        f"<cbc:CompanyID>{receptor}</cbc:CompanyID><cbc:RegistrationName>{TAG} receptor</cbc:RegistrationName>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty>"
        f"<cac:LegalMonetaryTotal><cbc:TaxExclusiveAmount>{base}</cbc:TaxExclusiveAmount>"
        f"<cbc:TaxInclusiveAmount>{total}</cbc:TaxInclusiveAmount>"
        f"<cbc:PayableAmount>{total}</cbc:PayableAmount></cac:LegalMonetaryTotal></Invoice>"
    ).encode()


def _xml_nc(numero, cude, ref_numero, ref_cufe, emisor, receptor, total="1190.00"):
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><CreditNote '
        'xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2" '
        f"{NS}><cbc:ID>{numero}</cbc:ID><cbc:UUID>{cude}</cbc:UUID>"
        f"<cbc:IssueDate>{HOY.isoformat()}</cbc:IssueDate><cbc:Note>Devolucion</cbc:Note>"
        f"<cac:DiscrepancyResponse><cbc:ReferenceID>{ref_numero}</cbc:ReferenceID>"
        "<cbc:ResponseCode>2</cbc:ResponseCode><cbc:Description>Devolucion</cbc:Description>"
        "</cac:DiscrepancyResponse><cac:BillingReference><cac:InvoiceDocumentReference>"
        f"<cbc:ID>{ref_numero}</cbc:ID><cbc:UUID>{ref_cufe}</cbc:UUID>"
        "</cac:InvoiceDocumentReference></cac:BillingReference>"
        "<cac:AccountingSupplierParty><cac:Party><cac:PartyTaxScheme>"
        f"<cbc:RegistrationName>{TAG} emisor</cbc:RegistrationName><cbc:CompanyID>{emisor}</cbc:CompanyID>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingSupplierParty>"
        "<cac:AccountingCustomerParty><cac:Party><cac:PartyTaxScheme>"
        f"<cbc:RegistrationName>{TAG} receptor</cbc:RegistrationName><cbc:CompanyID>{receptor}</cbc:CompanyID>"
        "</cac:PartyTaxScheme></cac:Party></cac:AccountingCustomerParty>"
        "<cac:LegalMonetaryTotal>"
        f'<cbc:TaxExclusiveAmount currencyID="COP">1000.00</cbc:TaxExclusiveAmount>'
        f'<cbc:TaxInclusiveAmount currencyID="COP">{total}</cbc:TaxInclusiveAmount>'
        f'<cbc:PayableAmount currencyID="COP">{total}</cbc:PayableAmount>'
        "</cac:LegalMonetaryTotal></CreditNote>"
    ).encode()


def _limpiar():
    """Hijos antes que padres; varias vueltas por los PROTECT entre modelos."""
    consultas = [
        lambda: _m("facturas.NotaCredito").filter(numero__startswith=TAG),
        lambda: _m("facturas.NotaCredito").filter(factura__numero__startswith=TAG),
        lambda: _m("facturas.ItemFactura").filter(factura__numero__startswith=TAG),
        # PLAN_SSOT_PAGOS_FACTURACION.md Fase 4: un abono sobre una factura de venta sin
        # cliente_uuid ahora materializa Cartera (y puede crear el Cliente por NIT) -- sin esto,
        # una corrida deja la Cartera "pagada con fecha de hoy" (#GOB1) y la siguiente corrida
        # choca contra ella ("La obligacion ya esta pagada en su totalidad.").
        lambda: _m("clientes.Cartera").filter(numero_factura__startswith=TAG),
        lambda: _m("facturas.Factura").filter(numero__startswith=TAG),
        lambda: _m("facturas.PlantillaFactura").filter(nombre__startswith=TAG),
    ]
    for _ in range(4):
        pendientes = []
        for consulta in consultas:
            try:
                consulta().delete()
            except Exception as exc:  # noqa: BLE001 - PROTECT: reintento en otra vuelta
                pendientes.append((consulta, exc))
        if not pendientes:
            return
        consultas = [c for c, _exc in pendientes]
    for _c, exc in pendientes:
        print(f"   limpieza incompleta: {exc}")


def _subir(api, user, xml, nombre="f.xml", params="?async=false", ctype="text/xml"):
    return api(
        "POST",
        f"{FAC}upload-ubl/{params}",
        user,
        files={"file": (nombre, io.BytesIO(xml), ctype)},
    )


def run(ctx):
    ctx.cleanup(_limpiar)
    _limpiar()

    api = ctx.api
    chk = ctx.check
    admin, visor = ctx.admin, ctx.visor
    nit = _empresa_nit()

    # ---- 0. Acceso y contrato de solo-importacion ----
    chk("anonimo lista -> 401", api("GET", FAC).status_code == 401)
    chk("VISOR lista -> 200", api("GET", FAC, visor).status_code == 200)
    chk("POST directo -> 405", api("POST", FAC, admin, json={}).status_code == 405)
    chk(
        "PUT sin uuid/uuid ajeno -> 404/405",
        api("PUT", f"{FAC}x/", admin, json={}).status_code in (404, 405),
    )

    # ---- 1. upload-ubl VENTA ----
    num_v = f"{TAG}-V001"
    cufe_v = f"{TAG}cufefacturaventa0001"
    xml_v = _xml_factura(num_v, nit, NIT_OTRO, cufe_v)
    r = _subir(api, admin, xml_v)
    chk("upload VENTA -> 200/201", r.status_code in (200, 201), r.text[:300])
    chk("VISOR upload -> 403", _subir(api, visor, xml_v).status_code == 403)
    chk("anonimo upload -> 401", _subir(api, None, xml_v).status_code == 401)
    F = _m("facturas.Factura")
    fv = F.filter(numero=num_v).first()
    chk("VENTA persistida con naturaleza VENTA", fv is not None and fv.naturaleza == "VENTA")
    chk(
        "al cargarla se reconoce como VENTA y usa su plantilla",
        fv is not None
        and (fv.plantilla_snapshot or {}).get("identificado_como") == "VENTA"
        and fv.plantilla is not None
        and fv.plantilla.ambito == "VENTA",
    )
    if fv is None:
        print("   sin factura base: se omite el resto")
        return
    uv = str(fv.uuid)

    # idempotencia por CUFE
    r2 = _subir(api, admin, xml_v)
    chk("re-subir mismo CUFE -> 200 sin duplicar", r2.status_code in (200, 201), r2.text[:200])
    chk("no se duplico", F.filter(numero=num_v).count() == 1)
    # mismo numero con CUFE distinto
    r3 = _subir(api, admin, _xml_factura(num_v, nit, NIT_OTRO, f"{TAG}cufefacturaotro0002"))
    chk(
        "mismo numero otro CUFE: sin 5xx",
        r3.status_code < 500,
        f"{r3.status_code} {r3.text[:200]}",
    )

    # ---- 2. COMPRA y documentos invalidos ----
    num_c = f"{TAG}-C001"
    rc = _subir(api, admin, _xml_factura(num_c, NIT_OTRO, nit, f"{TAG}cufefacturacompra0003"))
    chk("upload COMPRA -> 200/201", rc.status_code in (200, 201), rc.text[:300])
    fc = F.filter(numero=num_c).first()
    chk("COMPRA con naturaleza COMPRA", fc is not None and fc.naturaleza == "COMPRA")
    chk(
        "al cargarla se reconoce como COMPRA y usa su plantilla",
        fc is not None and (fc.plantilla_snapshot or {}).get("identificado_como") == "COMPRA",
    )

    r = _subir(
        api,
        admin,
        _xml_factura(f"{TAG}-X001", NIT_AJENO1, NIT_AJENO2, f"{TAG}cufefacturaajena0004"),
    )
    chk(
        "factura ajena a la empresa -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    chk("la ajena no se guardo", not F.filter(numero=f"{TAG}-X001").exists())

    r = _subir(api, admin, b"esto no es xml")
    chk("XML invalido -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    r = _subir(api, admin, b"")
    chk("archivo vacio -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    r = api("POST", f"{FAC}upload-ubl/?async=false", admin)
    chk("sin archivo -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    r = _subir(api, admin, b"<html></html>", nombre="x.xml")
    chk("XML no UBL -> 4xx", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    r = _subir(api, admin, _xml_factura(f"{TAG}-X002", nit, NIT_OTRO, f"{TAG}cufe0005", base="abc"))
    chk("monto no numerico: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    F.filter(numero=f"{TAG}-X002").delete()

    # ---- 3. Lectura ----
    r = api("GET", f"{FAC}{uv}/", admin)
    chk("detalle -> 200", r.status_code == 200)
    chk("detalle trae numero y estado", _json(r).get("numero") == num_v and "estado" in _json(r))
    chk(
        "detalle uuid inexistente -> 404",
        api("GET", f"{FAC}00000000-0000-0000-0000-000000000000/", admin).status_code == 404,
    )
    chk(
        "detalle uuid mal formado -> 404", api("GET", f"{FAC}no-es-uuid/", admin).status_code == 404
    )
    r = api("GET", f"{FAC}?search={TAG}", admin)
    chk("lista con search -> 200", r.status_code == 200)
    for qs in (
        "naturaleza=VENTA",
        "estado=BORRADOR",
        "estado=ZZZ",
        "page=0",
        "page=abc",
        "page_size=-1",
        "ordering=-fecha_emision",
        "ordering=zzz",
    ):
        r = api("GET", f"{FAC}?{qs}", admin)
        chk(f"lista ?{qs}: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    r = api("GET", f"{FAC}por-estado/?estado=BORRADOR", admin)
    chk("por-estado BORRADOR -> 200", r.status_code == 200)
    chk("por-estado sin param -> 400", api("GET", f"{FAC}por-estado/", admin).status_code == 400)
    chk(
        "por-estado invalido -> 400",
        api("GET", f"{FAC}por-estado/?estado=XX", admin).status_code == 400,
    )
    r = api("GET", f"{FAC}summary/", admin)
    chk(
        "summary -> 200 con ventas/compras",
        r.status_code == 200 and {"ventas", "compras"} <= set(_json(r)),
    )
    r = api("GET", f"{FAC}{uv}/xml/", admin)
    chk("xml de la factura -> 200", r.status_code == 200, r.text[:150])
    r = api("GET", f"{FAC}{uv}/app-response/", admin)
    chk("app-response: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("GET", f"{FAC}lista-centro-costos/", admin)
    chk("lista-centro-costos -> 200", r.status_code == 200)
    r = api("GET", f"{FAC}buscar-para-movimiento/?q={TAG}", admin)
    chk("buscar-para-movimiento: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    r = api("GET", f"{FAC}buscar-para-movimiento/", admin)
    chk("buscar-para-movimiento sin q: sin 5xx", r.status_code < 500, f"{r.status_code}")
    r = api("GET", f"{FAC}gestor-offcanvas/?uuid={uv}", admin)
    chk("gestor-offcanvas: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # ---- 4. Edicion limitada (PATCH) ----
    r = api("PATCH", f"{FAC}{uv}/", admin, json={"observaciones": f"{TAG} nota"})
    chk("PATCH observaciones: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    for campo, valor in (
        ("total", "1"),
        ("numero", f"{TAG}-HACK"),
        ("cufe", "zz"),
        ("emisor_nit", "1"),
        ("naturaleza", "COMPRA"),
    ):
        antes = F.get(pk=fv.pk)
        r = api("PATCH", f"{FAC}{uv}/", admin, json={campo: valor})
        despues = F.get(pk=fv.pk)
        chk(
            f"PATCH {campo} (fiscal) no cambia el valor",
            getattr(antes, campo) == getattr(despues, campo) and r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
    chk(
        "PATCH VISOR -> 403",
        api("PATCH", f"{FAC}{uv}/", visor, json={"observaciones": "x"}).status_code == 403,
    )
    r = api("PATCH", f"{FAC}{uv}/", admin, json={"estado": "BASURA"})
    chk(
        "PATCH estado invalido -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:150]}",
    )
    r = api("PUT", f"{FAC}{uv}/", admin, json={})
    chk("PUT -> 405", r.status_code == 405)

    # ---- 5. cambiar-estado ----
    URL_E = f"{FAC}{uv}/cambiar-estado/"
    chk("cambiar-estado sin estado -> 400", api("POST", URL_E, admin, json={}).status_code == 400)
    chk(
        "cambiar-estado invalido -> 400",
        api("POST", URL_E, admin, json={"estado": "XX"}).status_code == 400,
    )
    r = api("POST", URL_E, admin, json={"estado": ["ENVIADA"]})
    chk("cambiar-estado con lista: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}")
    r = api("POST", URL_E, admin, json={"estado": {"a": 1}})
    chk(
        "cambiar-estado con objeto: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:150]}"
    )
    chk(
        "cambiar-estado VISOR -> 403",
        api("POST", URL_E, visor, json={"estado": "ENVIADA"}).status_code == 403,
    )
    r = api("POST", URL_E, admin, json={"estado": "ENVIADA"})
    chk("cambiar a ENVIADA -> 200", r.status_code == 200, r.text[:150])
    chk("estado persistido ENVIADA", F.get(pk=fv.pk).estado == "ENVIADA")

    # ---- 6. transmitir / reconciliar (transporte honesto) ----
    r = api("POST", f"{FAC}{uv}/transmitir/", admin)
    chk("transmitir: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    chk("transmitir VISOR -> 403", api("POST", f"{FAC}{uv}/transmitir/", visor).status_code == 403)
    r = api("POST", f"{FAC}{uv}/reconciliar/", admin)
    chk("reconciliar: sin 5xx", r.status_code < 500, f"{r.status_code} {r.text[:200]}")
    chk(
        "transmitir no deja la factura ACEPTADA sin respuesta real",
        F.get(pk=fv.pk).estado != "ACEPTADA",
    )

    # ---- 7. Items ----
    r = api("GET", "/api/v1/facturas/items-factura/", admin)
    chk("items-factura lista -> 200", r.status_code == 200)
    r = api("POST", "/api/v1/facturas/items-factura/", admin, json={})
    chk("items-factura POST vacio: sin 5xx", r.status_code < 500, f"{r.status_code}")

    # ---- 8. Notas credito ----
    r = api("GET", "/api/v1/facturas/notas-credito/", admin)
    chk("notas-credito lista -> 200", r.status_code == 200)
    NC = _m("facturas.NotaCredito")
    num_nc = f"{TAG}-NC01"
    cude = f"{TAG}cudenotacredito0001"
    xml_nc = _xml_nc(num_nc, cude, num_c, f"{TAG}cufefacturacompra0003", NIT_OTRO, nit)
    r = _subir(api, admin, xml_nc)
    chk("upload NC -> 200/201", r.status_code in (200, 201), f"{r.status_code} {r.text[:250]}")
    nc = NC.filter(numero=num_nc).first()
    chk("NC persistida y ligada a la factura", nc is not None and nc.factura_id == fc.id)
    r = _subir(api, admin, xml_nc)
    chk(
        "re-subir NC (mismo CUDE) -> sin 5xx",
        r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    chk("NC no se duplico", NC.filter(numero=num_nc).count() == 1)
    r = _subir(
        api,
        admin,
        _xml_nc(
            f"{TAG}-NC02",
            f"{TAG}cudenotacredito0002",
            num_c,
            f"{TAG}cufefacturacompra0003",
            NIT_OTRO,
            nit,
        ),
    )
    chk(
        "segunda NC sobre la misma factura -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    r = _subir(
        api,
        admin,
        _xml_nc(f"{TAG}-NC03", f"{TAG}cudenotacredito0003", f"{TAG}-NOEXISTE", "zz", NIT_OTRO, nit),
    )
    chk(
        "NC de factura inexistente -> 4xx",
        400 <= r.status_code < 500,
        f"{r.status_code} {r.text[:200]}",
    )
    if nc is not None:
        r = api("GET", f"/api/v1/facturas/notas-credito/{nc.uuid}/", admin)
        chk("NC detalle -> 200", r.status_code == 200)
        chk(
            "NC DELETE VISOR -> 403",
            api("DELETE", f"/api/v1/facturas/notas-credito/{nc.uuid}/", visor).status_code == 403,
        )
        r = api("DELETE", f"/api/v1/facturas/notas-credito/{nc.uuid}/", admin)
        chk(
            "NC DELETE -> 204/400/409 sin 5xx",
            r.status_code < 500,
            f"{r.status_code} {r.text[:200]}",
        )
    chk(
        "notas-credito POST -> 405",
        api("POST", "/api/v1/facturas/notas-credito/", admin, json={}).status_code == 405,
    )

    # ---- 9. import-list ----
    for ruta in ("import-list/preview/", "import-list/validate/", "import-list/commit/"):
        r = api("POST", FAC + ruta, admin)
        chk(
            f"{ruta} sin archivo: 4xx",
            400 <= r.status_code < 500,
            f"{r.status_code} {r.text[:150]}",
        )
        chk(f"{ruta} VISOR -> 403", api("POST", FAC + ruta, visor).status_code == 403)
    r = api("GET", f"{FAC}import-list/00000000-0000-0000-0000-000000000000/", admin)
    chk("import-list lote inexistente -> 404", r.status_code == 404, f"{r.status_code}")

    # ---- 10. ingesta por correo ----
    r = api("GET", f"{FAC}ingesta-correo/runs/", admin)
    chk("ingesta-correo/runs -> 200", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    chk(
        "ingesta-correo/runs VISOR sin 5xx",
        api("GET", f"{FAC}ingesta-correo/runs/", visor).status_code < 500,
    )
    r = api("GET", f"{FAC}ingesta-correo/runs/00000000-0000-0000-0000-000000000000/", admin)
    chk("run inexistente -> 404", r.status_code == 404, f"{r.status_code}")

    # ---- 11. Borrado ----
    chk("DELETE VISOR -> 403", api("DELETE", f"{FAC}{uv}/", visor).status_code == 403)
    r = api("DELETE", f"{FAC}{uv}/", admin)
    chk("DELETE fuera de BORRADOR -> 400", r.status_code == 400, f"{r.status_code} {r.text[:150]}")
    F.filter(pk=fv.pk).update(estado="BORRADOR")
    r = api("DELETE", f"{FAC}{uv}/", admin)
    chk("DELETE en BORRADOR -> 204", r.status_code == 204, f"{r.status_code} {r.text[:150]}")
    chk("ya no existe", not F.filter(pk=fv.pk).exists())
    chk("DELETE de nuevo -> 404", api("DELETE", f"{FAC}{uv}/", admin).status_code == 404)

    # ---- 12. Gobernanza (plantillas por naturaleza) ----
    PLT = FAC + "plantillas/"
    r = api("GET", PLT, visor)
    chk("VISOR lista plantillas -> 200", r.status_code == 200, f"{r.status_code}")
    ambitos = {p["ambito"] for p in _json(r)} if r.status_code == 200 else set()
    chk(
        "hay plantilla vigente GENERAL, VENTA, COMPRA, NOTA_CREDITO y NOTA_DEBITO",
        {"GENERAL", "VENTA", "COMPRA", "NOTA_CREDITO", "NOTA_DEBITO"} <= ambitos,
        str(ambitos),
    )
    chk(
        "VISOR crear plantilla -> 403",
        api("POST", PLT, visor, json={"nombre": f"{TAG} x"}).status_code == 403,
    )
    r = api("GET", PLT + "esquema/", admin)
    chk(
        "esquema de plantillas -> 200",
        r.status_code == 200 and _json(r).get("esquema"),
        f"{r.status_code}",
    )
    r = api("GET", PLT + "aplicable/?tipo=COMPRA", admin)
    chk(
        "reglas aplicables a COMPRA -> 200",
        r.status_code == 200 and "pago" in _json(r).get("parametros", {}),
        f"{r.status_code}",
    )
    r = api("POST", PLT, admin, json={"nombre": f"{TAG} mal", "parametros": {"pago": {"x": 1}}})
    chk("plantilla con parametro desconocido -> 400", r.status_code == 400, f"{r.status_code}")
    r = api(
        "POST",
        PLT,
        admin,
        json={
            "nombre": f"{TAG} Compra con sede",
            "ambito": "COMPRA",
            "parametros": {"pago": {"exige_sede": True}},
        },
    )
    chk(
        "crear plantilla -> 201 (borrador, no altera la vigente)",
        r.status_code == 201 and not _json(r)["activa"],
        f"{r.status_code} {r.text[:150]}",
    )
    plt = _json(r).get("uuid")
    r = api("POST", f"{PLT}{plt}/duplicar/", admin, json={})
    chk(
        "duplicar plantilla -> 201 version 2",
        r.status_code == 201 and _json(r).get("version") == 2,
        f"{r.status_code}",
    )
    dup = _json(r).get("uuid")
    chk(
        "VISOR activar plantilla -> 403",
        api("POST", f"{PLT}{plt}/activar/", visor).status_code == 403,
    )
    chk(
        "eliminar borrador de plantilla -> 204",
        api("DELETE", f"{PLT}{dup}/", admin).status_code == 204,
    )

    from django.utils import timezone

    from apps.facturas.services.crud_service import FacturaCRUDService

    fg = FacturaCRUDService.crear(
        {
            "numero": f"{TAG}-GOB1",
            "consecutivo": 0,
            "fecha_emision": timezone.now(),
            "emisor_nit": _empresa_nit(),
            "emisor_razon_social": f"{TAG} emisor",
            "receptor_nit": NIT_OTRO,
            "receptor_razon_social": f"{TAG} receptor",
            "naturaleza": "VENTA",
            "estado": "ACEPTADA",
            "subtotal": 100,
            "impuestos": 19,
            "total": 119,
        }
    )
    r = api("GET", f"{FAC}{fg.uuid}/", admin)
    chk(
        "factura cargada guarda la copia de la plantilla de su naturaleza",
        r.status_code == 200 and _json(r).get("plantilla_snapshot", {}).get("ambito") == "VENTA",
        f"{r.status_code} {r.text[:200]}",
    )
    r = api("PATCH", f"{FAC}{fg.uuid}/", admin, json={"estado_pago": "PAGADA"})
    chk(
        "pagada sin fecha de pago -> 400 (regla de siempre)",
        r.status_code == 400,
        f"{r.status_code}",
    )
    r = api(
        "PATCH",
        f"{FAC}{fg.uuid}/",
        admin,
        json={"estado_pago": "PAGADA", "fecha_pago": HOY.isoformat()},
    )
    # Desde 2026-11-11 Cartera es la unica escritora del pago de ventas: el PATCH se rechaza.
    chk(
        "pago de una factura de VENTA por PATCH -> 400 (se gestiona en Cartera)",
        r.status_code == 400 and "Cartera" in r.text,
        f"{r.status_code} {r.text[:150]}",
    )
