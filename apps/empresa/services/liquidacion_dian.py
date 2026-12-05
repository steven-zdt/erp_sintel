"""
Liquidacion preliminar de un periodo a partir de las facturas electronicas de venta y de compra.

Prepara los valores que el contador digita en el portal MUISCA (el ERP no presenta ni transmite nada):
- IVA: generado en ventas, IVA de compras que podria descontarse y saldo preliminar (F-300).
- Retenciones del periodo segun las propias facturas (insumo del F-350), sin exigir asientos aprobados.
- Anticipo bimestral del Regimen Simple (F-2593) = ingresos brutos x tarifa. La tarifa depende del grupo de actividad y
  del rango de ingresos del anio y NO se inventa aqui: se recibe como parametro.

Reglas:
- Cuentan las facturas ACEPTADA y tambien la ANULADA por su nota credito (la DIAN tiene las dos como validas: la
  factura suma en su periodo y la nota resta en el suyo). Antes se excluia la factura y se restaba igual su nota: la
  nota se restaba dos veces (FST360/NC137 y FST379/NC139 bajaban el IVA generado; 5 compras, el descontable).
  Las notas credito (Factura.tipo == NC) restan; `NotaCredito` es un espejo de esas mismas filas y no se suma otra vez.
- IVA = el del XML (esquema 01, `Factura.iva_xml`); sin XML (listado DIAN), `impuestos` de la cabecera. La cabecera
  suma tambien otros impuestos (INC de telefonia movil, impuesto a las bolsas) que no son IVA ni descontables: se
  informan aparte (`otros_impuestos`). El desglose por tarifa sale de los items; si difiere se avisa.
- Todo el IVA de compras es descontable (decision de la gerencia 2026-12-03: los enseres de cafeteria, la manutencion
  del personal y los proyectos son parte de la actividad, supermercados incluidos): el ERP no excluye ninguna compra.
- IVA AIU (`Factura.modalidad_iva`, detectado al cargar el XML): el IVA va solo sobre la utilidad. El IVA y los
  ingresos brutos no cambian (cabecera del XML), pero el desglose por tarifa no toma los items de esas facturas (su
  base de linea es el contrato completo): se informa aparte la base gravada (utilidad) y el resto (A + I). Las
  facturas con la modalidad por confirmar (REVISAR) se listan para que el contador las confirme en Facturas.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.apps import apps as django_apps
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce

CERO = Decimal("0.00")
ESTADOS_VALIDOS = ("ACEPTADA",)
TIPOS_RETENCION = ("RETEFUENTE", "RETEIVA", "RETEICA")


def como_json(valor: Any) -> Any:
    """Decimal -> texto con 2 decimales y fecha -> ISO, para que el JSON no pierda precision ni use flotantes."""
    if isinstance(valor, Decimal):
        return f"{valor:.2f}"
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, dict):
        return {k: como_json(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [como_json(v) for v in valor]
    return valor


def _q(valor: Decimal) -> Decimal:
    return Decimal(valor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# Municipios conocidos (codigo DANE -> nombre) para la hoja 2 del F-2593.
MUNICIPIOS = {"11001": "Bogota, D.C.", "25175": "Chia", "25754": "Soacha"}


def municipio_empresa() -> str:
    """Codigo DANE del domicilio de la empresa segun el RUT cargado (por defecto Bogota, 11001)."""
    Empresa = django_apps.get_model("empresa", "Empresa")
    emp = Empresa.objects.only("datos_rut").first()
    ubic = ((emp.datos_rut or {}) if emp else {}).get("ubicacion") or {}
    depto = ((ubic.get("departamento") or {}).get("codigo") or "").strip()
    mun = (ubic.get("codigo_municipio") or "").strip()
    return f"{depto}{mun}" if len(depto) == 2 and len(mun) == 3 else "11001"


def _fuera_de_sedes(validas) -> list[dict[str, str]]:
    """Facturas con municipio de prestacion que ninguna sede registra (solo aviso: no se modifica nada)."""
    from apps.empresa.services.municipios import municipios_de_sedes

    registrados = municipios_de_sedes()
    return [
        {"numero": f["numero"], "municipio": f["municipio_prestacion"]}
        for f in validas.exclude(tipo="NC")
        .exclude(municipio_prestacion="")
        .exclude(municipio_prestacion__isnull=True)
        .exclude(municipio_prestacion__in=list(registrados))
        .order_by("fecha_emision", "numero")
        .values("numero", "municipio_prestacion")
    ]


def _lado(Factura, ItemFactura, naturaleza: str, inicio: date, fin: date) -> dict[str, Any]:
    base = Factura.objects.filter(naturaleza=naturaleza, fecha_emision__date__range=(inicio, fin))
    validas = base.filter(
        Q(estado__in=ESTADOS_VALIDOS) | Q(estado="ANULADA", nota_credito__isnull=False)
    )

    def total(tipo: str) -> dict[str, Any]:
        a = validas.filter(tipo=tipo).aggregate(
            n=Count("id"),
            base=Sum("subtotal"),
            iva=Sum(Coalesce("iva_xml", "impuestos")),
            cabecera=Sum("impuestos"),
        )
        return {
            "documentos": a["n"] or 0,
            "base": a["base"] or CERO,
            "iva": a["iva"] or CERO,
            "otros": (a["cabecera"] or CERO) - (a["iva"] or CERO),
        }

    facturas = total("FE")
    # Una nota debito suma como factura; una nota credito resta.
    debito = total("ND")
    notas = total("NC")
    base_neta = facturas["base"] + debito["base"] - notas["base"]
    iva_neto = facturas["iva"] + debito["iva"] - notas["iva"]
    otros_impuestos = facturas["otros"] + debito["otros"] - notas["otros"]

    # Contratos AIU: el IVA solo sobre la utilidad (base gravable guardada al clasificar la factura).
    aiu = {
        "documentos": 0,
        "base_contrato": CERO,
        "base_gravable": CERO,
        "iva": CERO,
        "numeros": [],
        "con_iva_pleno": [],
    }
    for f in (
        validas.filter(modalidad_iva="AIU")
        .values("numero", "tipo", "subtotal", "impuestos", "aiu_base_gravable")
        .order_by("fecha_emision", "numero")
    ):
        signo = Decimal("-1") if f["tipo"] == "NC" else Decimal("1")
        aiu["documentos"] += 1
        aiu["base_contrato"] += signo * (f["subtotal"] or CERO)
        aiu["base_gravable"] += signo * (f["aiu_base_gravable"] or CERO)
        aiu["iva"] += signo * (f["impuestos"] or CERO)
        aiu["numeros"].append(f["numero"])
        # Auditoria 2026-12-03: contrato AIU cuyo IVA se cobro sobre TODO el valor (base gravable = subtotal): no es
        # el tratamiento AIU, se informa aparte por factura (la gerencia lo mantiene como se emitio y se pago).
        if f["tipo"] != "NC" and (f["aiu_base_gravable"] or CERO) >= (f["subtotal"] or CERO):
            aiu["con_iva_pleno"].append(f["numero"])
    aiu["base_no_gravada"] = _q(aiu["base_contrato"] - aiu["base_gravable"])
    for k in ("base_contrato", "base_gravable", "iva"):
        aiu[k] = _q(aiu[k])
    # Ingresos por municipio de prestacion (hoja 2 del F-2593): vacio = municipio de la empresa.
    propio = municipio_empresa()
    por_municipio: dict[str, Decimal] = {}
    for f in validas.values("tipo", "subtotal", "municipio_prestacion"):
        signo = Decimal("-1") if f["tipo"] == "NC" else Decimal("1")
        cod = f["municipio_prestacion"] or propio
        por_municipio[cod] = por_municipio.get(cod, CERO) + signo * (f["subtotal"] or CERO)
    por_revisar = list(
        validas.filter(modalidad_iva="REVISAR")
        .order_by("fecha_emision", "numero")
        .values_list("numero", flat=True)
    )

    tarifas: dict[Decimal, dict[str, Decimal]] = {}
    items = (
        ItemFactura.objects.filter(factura__in=validas)
        .exclude(factura__modalidad_iva="AIU")
        .values("factura__tipo", "porcentaje_iva")
        .annotate(base=Sum("subtotal"), iva=Sum("valor_iva"))
    )
    for it in items:
        signo = Decimal("-1") if it["factura__tipo"] == "NC" else Decimal("1")
        t = tarifas.setdefault(it["porcentaje_iva"], {"base": CERO, "iva": CERO})
        t["base"] += signo * (it["base"] or CERO)
        t["iva"] += signo * (it["iva"] or CERO)
    por_tarifa = [
        {"porcentaje": p, "base": _q(v["base"]), "iva": _q(v["iva"])}
        for p, v in sorted(tarifas.items())
    ]
    iva_items = sum((t["iva"] for t in por_tarifa), CERO) + aiu["iva"]
    return {
        "facturas": facturas["documentos"] + debito["documentos"],
        "notas_credito": notas["documentos"],
        "base_facturas": _q(facturas["base"] + debito["base"]),
        "base_notas_credito": _q(notas["base"]),
        "base_neta": _q(base_neta),
        "iva_facturas": _q(facturas["iva"] + debito["iva"]),
        "iva_notas_credito": _q(notas["iva"]),
        "iva_neto": _q(iva_neto),
        "otros_impuestos": _q(otros_impuestos),
        "por_tarifa": por_tarifa,
        "aiu": aiu,
        "por_municipio": {k: _q(v) for k, v in sorted(por_municipio.items())},
        # Auditoria SIMPLE 2026-12-04: la base ICA por municipio no es auditable si la factura no dice donde se presto.
        "sin_municipio_prestacion": [
            f["numero"]
            for f in validas.exclude(tipo="NC")
            .filter(Q(municipio_prestacion="") | Q(municipio_prestacion__isnull=True))
            .order_by("fecha_emision", "numero")
            .values("numero")
        ],
        # Decision 2026-12-05: Empresa > Sedes es la fuente unica de municipios; se avisa (sin corregir) lo que quede fuera.
        "municipio_fuera_de_sedes": _fuera_de_sedes(validas),
        "modalidad_por_revisar": por_revisar,
        "diferencia_items": _q(iva_neto - iva_items),
        "no_cuadran": [
            f["numero"] if f["iva_items"] is not None else f"{f['numero']} (sin items)"
            for f in validas.annotate(
                iva_items=Sum("items__valor_iva"), iva_doc=Coalesce(F("iva_xml"), F("impuestos"))
            )
            .values("numero", "iva_doc", "iva_items")
            .order_by("fecha_emision", "numero")
            if abs(f["iva_doc"] - (f["iva_items"] or CERO)) > Decimal("1")
        ],
        "excluidas": base.exclude(id__in=validas.values("id")).count(),
        "anuladas_por_nota_credito": list(
            validas.filter(estado="ANULADA").order_by("numero").values_list("numero", flat=True)
        ),
        "sin_desglose": validas.filter(source_system="DIAN_LISTADO", subtotal=0).count(),
        "_ids": list(validas.values_list("id", flat=True)),
        # Trazabilidad (plan DIAN 1.1): los documentos que suman en este lado del bimestre
        "documentos": [
            f"{d['numero']} ({d['tipo']})"
            for d in validas.order_by("fecha_emision", "numero").values("numero", "tipo")
        ],
    }


def _retenciones(ids_venta: list[int], ids_compra: list[int]) -> dict[str, Any]:
    Retencion = django_apps.get_model("contabilidad", "Retencion")

    def suma(ids: list[int]) -> dict[str, Decimal]:
        filas = (
            Retencion.objects.filter(
                documento_origen_app="facturas",
                documento_origen_modelo="Factura",
                documento_origen_id__in=ids,
                reversada=False,
            )
            .values("tipo")
            .annotate(monto=Sum("monto"))
        )
        por_tipo = {t: CERO for t in TIPOS_RETENCION}
        for f in filas:
            por_tipo[f["tipo"]] = _q(f["monto"] or CERO)
        return por_tipo

    return {"practicadas": suma(ids_compra), "sufridas": suma(ids_venta)}


def liquidacion_periodo(
    fecha_inicio: date, fecha_fin: date, tarifa_simple: Decimal | None = None
) -> dict[str, Any]:
    Factura = django_apps.get_model("facturas", "Factura")
    ItemFactura = django_apps.get_model("facturas", "ItemFactura")
    ventas = _lado(Factura, ItemFactura, "VENTA", fecha_inicio, fecha_fin)
    compras = _lado(Factura, ItemFactura, "COMPRA", fecha_inicio, fecha_fin)
    retenciones = _retenciones(ventas.pop("_ids"), compras.pop("_ids"))

    generado = ventas["iva_neto"]
    candidato = compras["iva_neto"]
    reteiva_sufrida = retenciones["sufridas"]["RETEIVA"]
    saldo = generado - candidato - reteiva_sufrida
    iva = {
        "generado": generado,
        "descontable_candidato": candidato,
        "reteiva_sufrida": reteiva_sufrida,
        "saldo_preliminar": _q(saldo),
        "resultado": "A_PAGAR" if saldo > 0 else ("A_FAVOR" if saldo < 0 else "CERO"),
    }

    ingresos = ventas["base_neta"]
    simple: dict[str, Any] = {
        "ingresos_brutos": ingresos,
        "tarifa": tarifa_simple,
        "anticipo": None,
    }
    if tarifa_simple is not None:
        simple["anticipo"] = _q(max(ingresos, CERO) * tarifa_simple / Decimal("100"))
    # Referencia, no valor por defecto: la tarifa de cada bimestre la decide el contador.
    ultima = (
        django_apps.get_model("empresa", "DeclaracionDian")
        .objects.filter(formulario="F-2593", tarifa__isnull=False)
        .order_by("-anio", "-periodo", "-fecha_pago")
        .first()
    )
    simple["ultima_tarifa_declarada"] = (
        {"tarifa": ultima.tarifa, "anio": ultima.anio, "periodo": ultima.periodo}
        if ultima
        else None
    )

    avisos = [
        "Valores preliminares calculados con las facturas aceptadas; el ERP no presenta ni transmite "
        "declaraciones: el contador los digita en el portal MUISCA.",
        "Todo el IVA de compras se toma como descontable (decision de la gerencia 2026-12-03).",
    ]
    if tarifa_simple is None:
        referencia = (
            f" La ultima declarada fue {ultima.tarifa} % (ano {ultima.anio}, bimestre {ultima.periodo})."
            if ultima
            else ""
        )
        avisos.append(
            "Sin tarifa del Simple no se calcula el anticipo: la tarifa depende del grupo de actividad y del "
            "rango de ingresos; la define el contador." + referencia
        )
    for nombre, lado in (("ventas", ventas), ("compras", compras)):
        if abs(lado["diferencia_items"]) > Decimal("1"):
            facturas = lado["no_cuadran"]
            cuales = (
                f" Facturas: {', '.join(facturas[:8])}{' y otras' if len(facturas) > 8 else ''}."
                if facturas
                else ""
            )
            avisos.append(
                f"En {nombre} el IVA de la cabecera difiere del IVA de los items en {lado['diferencia_items']}: "
                "el valor declarado usa el de la cabecera (el que tiene la DIAN); el desglose por tarifa puede "
                "no cuadrar." + cuales
            )
        if lado["otros_impuestos"]:
            avisos.append(
                f"En {nombre}, {lado['otros_impuestos']} de la cabecera de las facturas son otros impuestos del XML "
                "(INC de telefonia movil, impuesto a las bolsas): no son IVA ni se descuentan; no se incluyen."
            )
        if lado["aiu"]["documentos"]:
            a = lado["aiu"]
            avisos.append(
                f"{a['documentos']} facturas de {nombre} son contratos AIU ({', '.join(a['numeros'][:8])}"
                f"{' y otras' if len(a['numeros']) > 8 else ''}): el IVA ({a['iva']}) va solo sobre la utilidad "
                f"(base gravada {a['base_gravable']}); el resto del contrato (A + I, {a['base_no_gravada']}) no es "
                "base del IVA. Los ingresos brutos del Simple son el contrato completo. Como se reporta A + I en el "
                "formulario lo define el contador."
            )
            if a["con_iva_pleno"]:
                avisos.append(
                    f"En {nombre}, estos contratos AIU cobraron el IVA sobre TODO el valor (su XML declara esa base), "
                    f"no solo sobre la utilidad: {', '.join(a['con_iva_pleno'])}. Se mantienen como AIU tal como se "
                    "emitieron y se pagaron (decision de la gerencia 2026-12-03); el IVA cobrado es el que se declara."
                )
        if lado["modalidad_por_revisar"]:
            p = lado["modalidad_por_revisar"]
            avisos.append(
                f"{len(p)} facturas de {nombre} tienen la modalidad del IVA (AIU o normal) por confirmar: "
                f"{', '.join(p[:8])}{' y otras' if len(p) > 8 else ''}. Su IVA se toma de la cabecera del XML; "
                "no se contabilizan hasta confirmarlas en Facturas (filtro «Revisar AIU»)."
            )
        if lado["sin_desglose"]:
            avisos.append(
                f"{lado['sin_desglose']} facturas de {nombre} vienen de un listado DIAN sin desglose (solo total): "
                "su base e IVA no estan en estas cifras hasta cargar su XML."
            )
        if lado["excluidas"]:
            avisos.append(
                f"{lado['excluidas']} facturas de {nombre} del periodo no cuentan por no estar aceptadas."
            )
    return {
        "fecha_inicio": fecha_inicio,
        "fecha_fin": fecha_fin,
        "ventas": ventas,
        "compras": compras,
        "iva": iva,
        "retenciones": retenciones,
        "simple": simple,
        "avisos": avisos,
    }
