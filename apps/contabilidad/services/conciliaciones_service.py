"""
Conciliaciones internas (plan post-auditoria, Fase 11): cada saldo que lleva un modulo contra el mayor, al corte.

Solo lectura y de uso interno: dicen cuanto es la diferencia y en que tercero o cuenta esta. No la corrigen ni crean
asientos de ajuste.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.apps import apps as django_apps
from django.db.models import Max, Q, Sum

from apps.contabilidad.models import CuentaContable, MovimientoContable, Retencion
from apps.contabilidad.services import activos_service, conciliacion_bancaria, periodo_service
from apps.core.corte_saldos import fecha_corte_saldos_iniciales, fecha_local
from apps.core.saldos import saldos_al_corte

CERO = Decimal("0.00")
CUENTAS_CARTERA = ("1305",)
# Lo que el modulo de Cuentas por pagar lleva: proveedores, costos y gastos por pagar y prestamos de socios.
CUENTAS_POR_PAGAR = ("22", "2335", "235510")
CUENTAS_NOMINA = ("2505",)
CUENTAS_RETENCIONES_PRACTICADAS = ("2365", "2367", "2368")
CUENTAS_RETENCIONES_A_FAVOR = ("135515", "135517", "135518")
# Saldos que ningun modulo lleva completos (planilla de seguridad social y causacion de prestaciones).
CUENTAS_SIN_AUXILIAR = ("2370", "2510", "2515", "2520", "2525")
SIN_DOCUMENTO = None
NOTA_PARTIDAS = (
    "Las partidas suman la diferencia desde el primer extracto cargado. Un movimiento registrado dentro de un asiento "
    "agrupado, sin enlace que lo diga, aparece por separado en el extracto y en el libro."
)
NOTA_AUXILIAR = (
    "El saldo del módulo al corte es su saldo actual más los {pagos} posteriores al corte; las retenciones y notas "
    "registradas después del corte no se devuelven."
)


def conciliaciones(corte: date) -> dict:
    partidas = []
    if django_apps.is_installed("apps.bancos"):
        partidas.append(_bancos(corte))
    if django_apps.is_installed("apps.clientes"):
        partidas.append(_cartera(corte))
    if django_apps.is_installed("apps.proveedores"):
        partidas.append(_cuentas_por_pagar(corte))
    if django_apps.is_installed("apps.inventario"):
        partidas.extend(_activos(corte))
    if django_apps.is_installed("apps.empleados"):
        partidas.append(_nomina(corte))
    partidas.append(
        _retenciones(
            corte,
            "retenciones_por_pagar",
            "Retenciones practicadas (por pagar)",
            CUENTAS_RETENCIONES_PRACTICADAS,
            "COMPRA",
            -1,
        )
    )
    partidas.append(
        _retenciones(
            corte,
            "retenciones_a_favor",
            "Retenciones que practican los clientes",
            CUENTAS_RETENCIONES_A_FAVOR,
            "VENTA",
            1,
        )
    )
    partidas.append(_sin_auxiliar(corte))
    return {"corte": corte, "partidas": partidas}


def _partida(clave, nombre, cuentas, libro, modulo, nota="", detalle=(), sugerencias=()) -> dict:
    diferencia = None if modulo is None else libro - modulo
    return {
        "clave": clave,
        "nombre": nombre,
        "cuentas": ", ".join(cuentas),
        "libro": libro,
        "modulo": modulo,
        "diferencia": diferencia,
        "cuadra": None if diferencia is None else not diferencia,
        "nota": nota,
        "detalle": list(detalle),
        "sugerencias": list(sugerencias),
    }


def _bancos(corte: date) -> dict:
    from apps.bancos.models import ExtractoBancario

    libro = periodo_service.saldo_bancos(corte)
    extractos = None
    detalle: list = []
    sugerencias: list = []
    if (corte + timedelta(days=1)).month == corte.month:
        nota = "Solo se compara al último día de un mes."
    else:
        del_mes = ExtractoBancario.objects.filter(anio=corte.year, mes=corte.month)
        extractos = del_mes.aggregate(total=Sum("saldo_final"))["total"]
        if extractos is None:
            nota = f"No hay extracto cargado de {corte:%m/%Y}."
        else:
            mes = SimpleNamespace(fecha_fin=corte)
            nota = " ".join(b["detalle"] for b in periodo_service.bloqueos_conciliacion(mes))
            asientos = conciliacion_bancaria.asientos_de_banco(
                _movimientos(periodo_service.CUENTAS_BANCARIAS, corte)
            )
            detalle, sugerencias = conciliacion_bancaria.partidas(corte, asientos)
            if detalle:
                nota = f"{nota} {NOTA_PARTIDAS}".strip()
    return _partida(
        "bancos",
        "Bancos contra extractos",
        periodo_service.CUENTAS_BANCARIAS,
        libro,
        extractos,
        nota,
        detalle,
        sugerencias,
    )


def nit_base(valor) -> str:
    """El documento sin digito de verificacion, puntos ni espacios: asi lo escriben distinto el libro y el maestro."""
    return "".join(c for c in str(valor or "").split("-")[0] if c.isalnum()).upper()


def _movimientos(prefijos, corte: date):
    """Lineas aprobadas hasta el corte en las cuentas que empiezan por `prefijos`."""
    en_cuentas = Q()
    for prefijo in prefijos:
        en_cuentas |= Q(cuenta_codigo__startswith=prefijo)
    return MovimientoContable.objects.filter(
        en_cuentas, asiento__estado="APROBADO", asiento__fecha__lte=corte
    )


def _mayor_por_tercero(prefijos, corte: date, signo: int) -> dict:
    filas = (
        _movimientos(prefijos, corte)
        .values("tercero_nit")
        .annotate(razon=Max("tercero_razon_social"), debe=Sum("debe"), haber=Sum("haber"))
    )
    saldos: dict = {}
    for fila in filas:
        saldo = saldos.setdefault(nit_base(fila["tercero_nit"]), [CERO, ""])
        saldo[0] += signo * (fila["debe"] - fila["haber"])
        saldo[1] = saldo[1] or fila["razon"] or ""
    return saldos


def _modulo_por_tercero(documentos, pagos, llave_pago: str, tercero: str, corte: date) -> dict:
    """Saldo de cada tercero en el modulo al corte."""
    documento, razon = f"{tercero}__numero_documento", f"{tercero}__razon_social"
    saldos: dict = {}
    for doc in saldos_al_corte(documentos, pagos, llave_pago, corte, documento, razon):
        saldo = saldos.setdefault(nit_base(doc[documento]), [CERO, ""])
        saldo[0] += doc["saldo_corte"]
        saldo[1] = saldo[1] or doc[razon] or ""
    return saldos


def _por_tercero(clave, nombre, cuentas, mayor: dict, modulo: dict, pagos: str) -> dict:
    detalle = []
    for nit in set(mayor) | set(modulo):
        en_libro, razon_libro = mayor.get(nit, (CERO, ""))
        en_modulo, razon_modulo = modulo.get(nit, (CERO, ""))
        if en_libro == en_modulo:
            continue
        detalle.append(
            {
                "referencia": nit,
                "nombre": (razon_modulo or razon_libro) if nit else "Sin tercero",
                "libro": en_libro,
                "modulo": en_modulo,
                "diferencia": en_libro - en_modulo,
            }
        )
    detalle.sort(key=lambda d: (-abs(d["diferencia"]), d["referencia"]))
    return _partida(
        clave,
        nombre,
        cuentas,
        sum((s[0] for s in mayor.values()), CERO),
        sum((s[0] for s in modulo.values()), CERO),
        NOTA_AUXILIAR.format(pagos=pagos),
        detalle,
    )


def _cartera(corte: date) -> dict:
    from apps.clientes.models import Cartera, PagoCliente

    return _por_tercero(
        "cartera",
        "Cartera de clientes",
        CUENTAS_CARTERA,
        _mayor_por_tercero(CUENTAS_CARTERA, corte, 1),
        _modulo_por_tercero(
            Cartera.objects.all(), PagoCliente.objects.all(), "cartera_id", "cliente", corte
        ),
        "cobros",
    )


def _modulo_por_pagar_neto(corte: date) -> dict:
    """Saldo por proveedor en el modulo, en NETO de retenciones.

    La CxP guarda el total de la factura y el pago se gira a esa misma proporcion (el extractor de pagos
    escala por neto/total), mientras el libro causa la deuda neta de lo retenido (retefuente, reteICA y
    reteIVA van a su cuenta de impuestos por pagar). Para compararlos se lleva el saldo del modulo a neto.
    """
    from apps.facturas.models import Factura
    from apps.proveedores.models import CuentasPagar, PagoProveedor

    corte_saldos = fecha_corte_saldos_iniciales()
    documento, razon = "proveedor__numero_documento", "proveedor__razon_social"
    filas = saldos_al_corte(
        CuentasPagar.objects.filter(anulada=False),
        PagoProveedor.objects.all(),
        "cuenta_pagar_id",
        corte,
        documento,
        razon,
        "factura_uuid",
    )
    facturas = {
        f.uuid: f
        for f in Factura.objects.filter(
            uuid__in={f["factura_uuid"] for f in filas if f["factura_uuid"]}
        )
    }
    saldos: dict = {}
    for fila in filas:
        saldo_corte = fila["saldo_corte"]
        factura = facturas.get(fila["factura_uuid"])
        # Lo anterior al corte de saldos esta en el libro por su valor completo (apertura): no se neta.
        if (
            factura is not None
            and factura.total
            and factura.fecha_emision
            and fecha_local(factura.fecha_emision) > corte_saldos
        ):
            retenido = (
                factura.total_retencion_fuente + factura.total_reteica + factura.total_reteiva
            )
            if retenido > 0:
                saldo_corte = (saldo_corte * (factura.total - retenido) / factura.total).quantize(
                    Decimal("0.01")
                )
        saldo = saldos.setdefault(nit_base(fila[documento]), [CERO, ""])
        saldo[0] += saldo_corte
        saldo[1] = saldo[1] or fila[razon] or ""
    return saldos


def _cuentas_por_pagar(corte: date) -> dict:
    return _por_tercero(
        "cuentas_por_pagar",
        "Cuentas por pagar",
        CUENTAS_POR_PAGAR,
        _mayor_por_tercero(CUENTAS_POR_PAGAR, corte, -1),
        _modulo_por_pagar_neto(corte),
        "pagos",
    )


def _mayor_por_documento(prefijos, corte: date, signo: int) -> dict:
    """{(app, modelo, id): saldo} segun el documento que origino cada asiento; None para los que no tienen."""
    campos = (
        "asiento__documento_origen_app",
        "asiento__documento_origen_modelo",
        "asiento__documento_origen_id",
    )
    filas = (
        _movimientos(prefijos, corte).values(*campos).annotate(debe=Sum("debe"), haber=Sum("haber"))
    )
    saldos: dict = {}
    for fila in filas:
        llave = tuple(fila[c] for c in campos)
        llave = llave if all(llave) else SIN_DOCUMENTO
        saldos[llave] = saldos.get(llave, CERO) + signo * (fila["debe"] - fila["haber"])
    return saldos


def _por_documento(clave, nombre, cuentas, libro: dict, modulo: dict, etiqueta, nota) -> dict:
    """Partida comparada documento por documento; `etiqueta(llave)` da (referencia, nombre)."""
    detalle = []
    for llave in set(libro) | set(modulo):
        en_libro, en_modulo = libro.get(llave, CERO), modulo.get(llave, CERO)
        if en_libro == en_modulo:
            continue
        referencia, descripcion = (
            ("", "Asientos sin documento de origen") if llave is SIN_DOCUMENTO else etiqueta(llave)
        )
        detalle.append(
            {
                "referencia": referencia,
                "nombre": descripcion,
                "libro": en_libro,
                "modulo": en_modulo,
                "diferencia": en_libro - en_modulo,
            }
        )
    detalle.sort(key=lambda d: (-abs(d["diferencia"]), d["referencia"], d["nombre"]))
    return _partida(
        clave,
        nombre,
        cuentas,
        sum(libro.values(), CERO),
        sum(modulo.values(), CERO),
        nota,
        detalle,
    )


def _nomina(corte: date) -> dict:
    """Nominas aprobadas hasta el corte que aun no se habian pagado, por periodo."""
    from apps.contabilidad.integracion.extractores.nomina import NOMINA_APROBADA
    from apps.empleados.models import Devengo, PeriodoNomina

    modulo: dict = {}
    aprobadas = Devengo.objects.filter(
        NOMINA_APROBADA, anulado=False, fecha_pago__lte=corte
    ).select_related("periodo")
    for devengo in aprobadas:
        periodo = devengo.periodo
        if devengo.estado_pago == "PAGADO" or (periodo and periodo.estado in ("PAGADO", "CERRADO")):
            pagada_en = devengo.fecha_pago_real or (
                (periodo.fecha_pago_real or periodo.fecha_pago) if periodo else devengo.fecha_pago
            )
            if pagada_en <= corte:
                continue
        llave = ("PeriodoNomina", periodo.id) if periodo else ("Devengo", devengo.id)
        modulo[llave] = modulo.get(llave, CERO) + devengo.neto_pagar

    mayor = _mayor_por_documento(CUENTAS_NOMINA, corte, -1)
    periodo_de = dict(
        Devengo.objects.filter(
            id__in=[k[2] for k in mayor if k and k[:2] == ("empleados", "Devengo")]
        ).values_list("id", "periodo_id")
    )
    libro: dict = {}
    for origen, saldo in mayor.items():
        llave = SIN_DOCUMENTO
        if origen and origen[0] == "empleados":
            _, modelo, pk = origen
            if modelo == "Devengo" and periodo_de.get(pk):
                llave = ("PeriodoNomina", periodo_de[pk])
            else:
                llave = (modelo, pk)
        libro[llave] = libro.get(llave, CERO) + saldo

    def etiqueta(llave):
        modelo, pk = llave
        if modelo == "PeriodoNomina":
            periodo = PeriodoNomina.objects.filter(id=pk).first()
            if periodo:
                return (
                    periodo.fecha_pago.isoformat(),
                    periodo.nombre or f"Periodo {periodo.periodo_mes}",
                )
        elif modelo == "Devengo":
            devengo = Devengo.objects.filter(id=pk).select_related("empleado").first()
            if devengo:
                return devengo.fecha_pago.isoformat(), devengo.empleado.nombre_completo
        return str(pk), f"{modelo} que ya no existe"

    return _por_documento(
        "nomina",
        "Nómina por pagar",
        CUENTAS_NOMINA,
        libro,
        modulo,
        etiqueta,
        "El módulo cuenta las nóminas aprobadas hasta el corte que no se habían pagado a esa fecha.",
    )


def _documentos(llaves) -> dict:
    """{(app, modelo, id): documento} de los que existen, con una consulta por modelo."""
    ids: dict = {}
    for app, modelo, pk in llaves:
        ids.setdefault((app, modelo), []).append(pk)
    encontrados: dict = {}
    for (app, modelo), pks in ids.items():
        try:
            clase = django_apps.get_model(app, modelo)
        except LookupError:
            continue
        for documento in clase.objects.filter(id__in=pks):
            encontrados[(app, modelo, documento.id)] = documento
    return encontrados


def _retenciones(corte: date, clave, nombre, cuentas, naturaleza: str, signo: int) -> dict:
    """Retenciones registradas sobre facturas, notas y documentos soporte contra sus cuentas del mayor."""
    # Una anulada sin fila de reverso nunca existio; la pareja original + reverso se suma sola.
    filas = list(
        Retencion.objects.filter(
            naturaleza=naturaleza, documento_origen_app__in=("facturas", "gastos")
        )
        .exclude(reversada=True, retencion_reversada_por__isnull=True)
        .order_by()
        .values_list("documento_origen_app", "documento_origen_modelo", "documento_origen_id")
        .annotate(total=Sum("monto"))
    )
    inicio = fecha_corte_saldos_iniciales()
    documentos = _documentos([fila[:3] for fila in filas])
    modulo: dict = {}
    for app, modelo, pk, total in filas:
        llave = (app, modelo, pk)
        documento = documentos.get(llave)
        if documento is None:
            continue
        fecha = fecha_local(
            getattr(documento, "fecha_emision", None) or getattr(documento, "fecha", None)
        )
        # Lo anterior al corte de saldos ya viene resumido en la apertura.
        if fecha and inicio < fecha <= corte:
            modulo[llave] = total

    mayor = _mayor_por_documento(cuentas, corte, signo)
    # El ajuste de una retencion informada despues de causar la venta apunta a la retencion: se lleva a su factura.
    ajustes = [k[2] for k in mayor if k and k[:2] == ("contabilidad", "Retencion")]
    origen_de = {
        pk: origen
        for pk, *origen in Retencion.objects.filter(id__in=ajustes).values_list(
            "id", "documento_origen_app", "documento_origen_modelo", "documento_origen_id"
        )
    }
    libro: dict = {}
    for llave, saldo in mayor.items():
        if llave and llave[:2] == ("contabilidad", "Retencion") and llave[2] in origen_de:
            llave = tuple(origen_de[llave[2]])
        libro[llave] = libro.get(llave, CERO) + saldo

    contraparte = "receptor_razon_social" if naturaleza == "VENTA" else "emisor_razon_social"
    documentos |= _documentos([k for k in libro if k and k not in documentos])

    def etiqueta(llave):
        documento = documentos.get(llave)
        if documento is None:
            return f"{llave[1]} {llave[2]}", "Documento que ya no existe"
        numero = getattr(documento, "numero", None) or getattr(documento, "numero_documento", None)
        return (
            str(numero or f"{llave[1]} {llave[2]}"),
            getattr(documento, contraparte, "") or str(documento._meta.verbose_name),
        )

    return _por_documento(
        clave,
        nombre,
        cuentas,
        libro,
        modulo,
        etiqueta,
        "El módulo suma las retenciones de facturas, notas y documentos soporte posteriores al corte de saldos. Los "
        "saldos de apertura, pagos o ajustes registrados sin documento aparecen como diferencia.",
    )


def _sin_auxiliar(corte: date) -> dict:
    filas = (
        _movimientos(CUENTAS_SIN_AUXILIAR, corte)
        .values("cuenta_codigo")
        .annotate(debe=Sum("debe"), haber=Sum("haber"))
        .order_by("cuenta_codigo")
    )
    saldos = {f["cuenta_codigo"]: f["haber"] - f["debe"] for f in filas}
    nombres = dict(CuentaContable.objects.filter(codigo__in=saldos).values_list("codigo", "nombre"))
    detalle = [
        {
            "referencia": codigo,
            "nombre": nombres.get(codigo, ""),
            "libro": saldo,
            "modulo": None,
            "diferencia": None,
        }
        for codigo, saldo in saldos.items()
        if saldo
    ]
    return _partida(
        "seguridad_social_prestaciones",
        "Seguridad social y prestaciones sociales",
        CUENTAS_SIN_AUXILIAR,
        sum(saldos.values(), CERO),
        None,
        "Ningún módulo lleva el pago de la planilla ni la causación de prestaciones: revisar contra la PILA y la "
        "liquidación de prestaciones. Un saldo negativo es un pago mayor que lo causado.",
        detalle,
    )


def _activos(corte: date) -> list[dict]:
    auxiliar = activos_service.auxiliar(corte)
    cuentas = auxiliar["conciliacion"]
    detalle = [
        {
            "referencia": c["cuenta"],
            "nombre": c["nombre"],
            "libro": c["mayor"],
            "modulo": c["auxiliar"],
            "diferencia": c["diferencia"],
        }
        for c in cuentas
        if c["diferencia"]
    ]
    depreciacion = auxiliar["depreciacion"]
    sin_calculo = depreciacion["activos_sin_calculo"]
    return [
        _partida(
            "activos_fijos",
            "Activos fijos (costo)",
            # Solo las cuentas de costo: el grupo 15 entero incluye la depreciacion.
            tuple(c["cuenta"] for c in cuentas if c["cuenta"]) or (activos_service.GRUPO_ACTIVOS,),
            sum((c["mayor"] for c in cuentas), CERO),
            sum((c["auxiliar"] for c in cuentas), CERO),
            detalle=detalle,
        ),
        _partida(
            "depreciacion",
            "Depreciación acumulada",
            (activos_service.CUENTA_DEPRECIACION,),
            depreciacion["mayor"],
            None if sin_calculo else depreciacion["calculada"],
            f"{sin_calculo} activo(s) sin datos suficientes para calcular su depreciación."
            if sin_calculo
            else "",
        ),
    ]
