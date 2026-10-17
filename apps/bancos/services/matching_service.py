"""
BankTransactionMatchingService (Fase 8-12, mision Bancos v3.0).

Motor de sugerencias: produce candidatos, nunca escribe datos ni
contabiliza en silencio. Un CREDITO (valor >= 0) busca Factura VENTA +
Cliente; un DEBITO busca Factura COMPRA + Proveedor + DocumentoSoporte
(Gasto).

Prioridad de matching (orden de la mision, Fase 8):
    1. referencia/documento bancario (dcto de la transaccion == numero de factura)
    2. NIT detectado en la descripcion
    3. nombre/razon social detectada en la descripcion
    4. numero de factura detectado en la descripcion
    5. monto (coincidencia exacta o cercana)
    6. proximidad de fecha
    7. texto de descripcion (fallback generico, ya cubierto por 2/3)

No asume que un monto igual es automaticamente la factura correcta -- el
score combina multiples señales, nunca una sola.
"""

import re
import unicodedata
from decimal import Decimal

_TOLERANCIA_MONTO_EXACTO = Decimal("0.01")
_TOLERANCIA_MONTO_CERCANO = Decimal("0.05")  # 5%
_MAX_CANDIDATOS = 8

# PLAN_IDENTIFICACION_CLIENTE_CONSIGNACIONES_BANCOS_LOOP.md (LOOP 2): umbrales de
# calificacion para el subconjunto de candidatos tipo CLIENTE de una consignacion.
_UMBRAL_FUERTE = Decimal("0.60")
_UMBRAL_MINIMO = Decimal("0.25")
_MARGEN_AMBIGUO = Decimal("0.15")


def _normalizar(texto: str) -> str:
    texto = (texto or "").strip().lower()
    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )


def _score_monto(monto_tx: Decimal, monto_doc: Decimal) -> tuple:
    if not monto_doc:
        return Decimal("0"), None
    diff = abs(monto_tx - monto_doc)
    if diff <= _TOLERANCIA_MONTO_EXACTO:
        return Decimal("0.40"), "monto coincide exactamente"
    pct = diff / monto_doc if monto_doc else Decimal("1")
    if pct <= _TOLERANCIA_MONTO_CERCANO:
        return Decimal("0.20"), "monto coincide aproximadamente (dentro de 5%)"
    return Decimal("0"), None


def _score_fecha(fecha_tx, fecha_doc) -> tuple:
    if not fecha_doc or not fecha_tx:
        return Decimal("0"), None
    delta = abs((fecha_tx - fecha_doc).days)
    if delta == 0:
        return Decimal("0.20"), "misma fecha"
    if delta <= 3:
        return Decimal("0.10"), "fecha cercana (<=3 dias)"
    if delta <= 15:
        return Decimal("0.05"), "fecha en el mismo periodo (<=15 dias)"
    return Decimal("0"), None


def _score_texto(descripcion_norm: str, nit: str, razon_social: str, numero_doc: str, dcto_tx: str):
    """Devuelve (score, [razones]) combinando señales 1-4 de la mision."""
    score = Decimal("0")
    razones = []

    if dcto_tx and numero_doc and _normalizar(dcto_tx) == _normalizar(numero_doc):
        score += Decimal("0.30")
        razones.append("documento bancario (dcto) coincide con el numero del documento")

    if nit:
        nit_norm = re.sub(r"\D", "", nit)
        if nit_norm and nit_norm in re.sub(r"\D", "", descripcion_norm):
            score += Decimal("0.30")
            razones.append(f"NIT {nit} detectado en la descripcion")

    if razon_social:
        palabras = [p for p in _normalizar(razon_social).split() if len(p) > 3]
        if palabras and any(p in descripcion_norm for p in palabras):
            score += Decimal("0.25")
            razones.append("nombre/razon social detectado en la descripcion")

    if numero_doc:
        numero_norm = _normalizar(str(numero_doc))
        if numero_norm and numero_norm in descripcion_norm:
            score += Decimal("0.20")
            razones.append("numero de documento detectado en la descripcion")

    return score, razones


class BankTransactionMatchingService:
    """Genera candidatos de aplicacion para una TransaccionBancaria. Solo
    lectura -- nunca escribe MovimientoBancarioAplicacion."""

    @staticmethod
    def sugerir(transaccion) -> list:
        descripcion_norm = _normalizar(transaccion.descripcion)
        candidatos = []

        if transaccion.valor >= 0:
            candidatos += BankTransactionMatchingService._sugerir_facturas(
                transaccion, descripcion_norm, naturaleza="VENTA"
            )
            candidatos += BankTransactionMatchingService._sugerir_clientes(
                transaccion, descripcion_norm
            )
        else:
            candidatos += BankTransactionMatchingService._sugerir_facturas(
                transaccion, descripcion_norm, naturaleza="COMPRA"
            )
            candidatos += BankTransactionMatchingService._sugerir_proveedores(
                transaccion, descripcion_norm
            )
            candidatos += BankTransactionMatchingService._sugerir_gastos(
                transaccion, descripcion_norm
            )

        candidatos.sort(key=lambda c: c["score"], reverse=True)
        return candidatos[:_MAX_CANDIDATOS]

    @staticmethod
    def _sugerir_facturas(transaccion, descripcion_norm, naturaleza):
        """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (BAN-P0-04/BAN-P0-05/LOOP 3, 2026-10-07): dos gaps reales cerrados.

        BAN-P0-04: antes se comparaba el monto del movimiento contra
        `Factura.total` -- una factura con pagos previos (parcial) nunca
        podia coincidir con el pago del saldo restante. Ahora se compara
        contra el saldo real (Cartera para VENTA, CuentasPagar para COMPRA,
        bulk-fetchado en una sola consulta -- sin N+1), igual que ya hace
        `_validar_saldo_factura()` del lado de aplicar.

        BAN-P0-05: las retenciones pueden explicar una diferencia exacta
        (factura $10M, retencion $1M, pago real $9M). Se reutiliza
        `Factura.total_retencion_fuente/total_reteica/total_reteiva` (ya
        delegan en RetencionesService, Pull Model ADR-001 -- nunca se
        recalcula aqui) como SEGUNDO intento, solo para las facturas cuyo
        saldo real no coincidio con el monto del movimiento -- evita
        N+1 sobre las 200 candidatas, el costo de retenciones solo se paga
        para las pocas que de verdad lo necesitan."""
        from apps.facturas.models import Factura

        monto_tx = abs(transaccion.valor)
        qs = (
            Factura.objects.filter(naturaleza=naturaleza)
            .only(
                "id",
                "uuid",
                "numero",
                "prefijo",
                "naturaleza",
                "total",
                "fecha_emision",
                "receptor_nit",
                "receptor_razon_social",
                "emisor_nit",
                "emisor_razon_social",
            )
            .order_by("-fecha_emision")[:200]
        )
        facturas = list(qs)
        saldos_reales = BankTransactionMatchingService._saldos_reales_bulk(
            naturaleza, [f.uuid for f in facturas]
        )

        candidatos = []
        for factura in facturas:
            # Saldo real si ya existe Cartera/CuentasPagar para esta factura
            # (hay pagos previos); si todavia no existe, el saldo real ES el
            # total (nada se ha pagado aun) -- mismo criterio que usan los
            # validadores de aplicacion.
            saldo_real = saldos_reales.get(factura.uuid, factura.total or Decimal("0"))
            if naturaleza == "VENTA":
                nit, nombre = factura.receptor_nit, factura.receptor_razon_social
            else:
                nit, nombre = factura.emisor_nit, factura.emisor_razon_social

            score_monto, razon_monto = _score_monto(monto_tx, saldo_real)
            if score_monto == 0:
                # Segundo intento (BAN-P0-05): el monto no calza contra el
                # saldo real tal cual, pero puede coincidir con el "neto
                # esperado de recaudo/pago" despues de retenciones.
                retenciones = (
                    (factura.total_retencion_fuente or Decimal("0"))
                    + (factura.total_reteica or Decimal("0"))
                    + (factura.total_reteiva or Decimal("0"))
                )
                if retenciones <= 0:
                    continue  # sin retenciones que expliquen la diferencia, no vale la pena sugerir
                neto_esperado = saldo_real - retenciones
                score_monto, razon_monto = _score_monto(monto_tx, neto_esperado)
                if score_monto == 0:
                    continue
                razon_monto = (
                    f"{razon_monto} (neto de retenciones: saldo {saldo_real} - "
                    f"retenciones {retenciones} = {neto_esperado})"
                )

            fecha_doc = (
                factura.fecha_emision.date()
                if hasattr(factura.fecha_emision, "date")
                else factura.fecha_emision
            )
            score_fecha, razon_fecha = _score_fecha(transaccion.fecha, fecha_doc)
            score_texto, razones_texto = _score_texto(
                descripcion_norm, nit, nombre, factura.numero, transaccion.dcto
            )

            score = min(score_monto + score_fecha + score_texto, Decimal("0.99"))
            razones = [r for r in ([razon_monto, razon_fecha] + razones_texto) if r]
            candidatos.append(
                {
                    "tipo": "FACTURA_VENTA" if naturaleza == "VENTA" else "FACTURA_COMPRA",
                    "uuid": str(factura.uuid),
                    "descripcion": f"{factura.prefijo or ''}{factura.numero} — {nombre or '—'}",
                    "monto": str(saldo_real),
                    "score": float(score.quantize(Decimal("0.0001"))),
                    "reason": razones,
                }
            )
        return candidatos

    @staticmethod
    def _saldos_reales_bulk(naturaleza, factura_uuids):
        """Bulk de saldo real (Cartera para VENTA, CuentasPagar para COMPRA)
        para un lote de facturas -- una sola consulta, nunca N+1. Solo
        incluye facturas que YA tienen Cartera/CuentasPagar (con pagos
        previos); el caller usa `factura.total` como fallback para las que
        todavia no tienen ninguna fila (saldo real = total sin pagos)."""
        if not factura_uuids:
            return {}
        if naturaleza == "VENTA":
            from apps.clientes.models import Cartera

            qs = Cartera.objects.filter(factura_uuid__in=factura_uuids).values_list(
                "factura_uuid", "saldo"
            )
        else:
            from apps.proveedores.models import CuentasPagar

            qs = CuentasPagar.objects.filter(factura_uuid__in=factura_uuids).values_list(
                "factura_uuid", "saldo"
            )
        return dict(qs)

    @staticmethod
    def _sugerir_clientes(transaccion, descripcion_norm):
        """PLAN_IDENTIFICACION_CLIENTE_CONSIGNACIONES_BANCOS_LOOP.md (LOOP 1): gap real
        -- antes solo se buscaba texto (NIT/razon social/nombre comercial) en la
        descripcion bancaria. Si el banco no incluye esos datos (caso comun en
        consignaciones reales), nunca se sugeria ningun cliente aunque el monto y la
        fecha coincidieran exactamente con un saldo pendiente en Cartera. Se agrega un
        segundo cruce (monto+fecha contra Cartera, mismos helpers/pesos que ya usan
        facturas/gastos) y se fusiona por cliente -- nunca se reemplaza la señal de
        texto, se suma."""
        from apps.clientes.models import Cliente

        qs = Cliente.objects.filter(activo=True).only(
            "id", "uuid", "numero_documento", "razon_social", "nombre_comercial"
        )[:300]
        por_cliente = {}

        for cliente_uuid, nombre, razon in BankTransactionMatchingService._cruzar_cuenta_exacta(
            transaccion
        ):
            por_cliente[cliente_uuid] = {
                "uuid": cliente_uuid,
                "nombre": nombre,
                "score": Decimal("0.90"),
                "razones": [razon],
            }

        for cliente in qs:
            score, razones = _score_texto(
                descripcion_norm, cliente.numero_documento, cliente.razon_social, None, None
            )
            if cliente.nombre_comercial:
                palabras = [p for p in _normalizar(cliente.nombre_comercial).split() if len(p) > 3]
                if (
                    palabras
                    and any(p in descripcion_norm for p in palabras)
                    and "nombre/razon social" not in " ".join(razones)
                ):
                    score += Decimal("0.25")
                    razones.append("nombre comercial detectado en la descripcion")
            if score > 0:
                existente = por_cliente.get(cliente.uuid)
                if existente:
                    existente["score"] += score
                    existente["razones"].extend(razones)
                else:
                    por_cliente[cliente.uuid] = {
                        "uuid": cliente.uuid,
                        "nombre": cliente.nombre_comercial or cliente.razon_social,
                        "score": score,
                        "razones": razones,
                    }

        if transaccion.valor >= 0:
            monto_tx = abs(transaccion.valor)
            for (
                cliente_uuid,
                nombre,
                score_cartera,
                razon,
            ) in BankTransactionMatchingService._cruzar_cartera(transaccion, monto_tx):
                if score_cartera == 0:
                    continue
                existente = por_cliente.get(cliente_uuid)
                if existente:
                    existente["score"] += score_cartera
                    existente["razones"].append(razon)
                else:
                    por_cliente[cliente_uuid] = {
                        "uuid": cliente_uuid,
                        "nombre": nombre,
                        "score": score_cartera,
                        "razones": [razon],
                    }

        candidatos = []
        for datos in por_cliente.values():
            candidatos.append(
                {
                    "tipo": "CLIENTE",
                    "uuid": str(datos["uuid"]),
                    "descripcion": datos["nombre"],
                    "monto": None,
                    "score": float(
                        min(datos["score"], Decimal("0.99")).quantize(Decimal("0.0001"))
                    ),
                    "reason": datos["razones"],
                }
            )
        return candidatos

    @staticmethod
    def _cruzar_cuenta_exacta(transaccion):
        """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (LOOP 7, parte final de BAN-P1-01, 2026-10-07): señal de mayor
        prioridad de la lista de la mision (#1, por encima de NIT) -- si la
        descripcion cruda del movimiento contiene un numero de cuenta
        registrado en ClienteCuentaBancaria, es casi certeza, no una
        coincidencia probabilistica.

        LOOP 8 (BAN-P1-02, pendiente) va a exponer un campo estructurado
        `contraparte_cuenta` en el importador -- por ahora, mientras ese
        campo no existe, se extraen los runs de digitos (>=6, umbral que
        evita falsos positivos con dcto/sucursal cortos) de la descripcion
        cruda y se comparan contra el numero normalizado. Solo lectura.
        Devuelve tuplas (cliente_uuid, nombre, razon)."""
        from apps.clientes.services.selectors import ClienteCuentaBancariaSelector

        runs = set(re.findall(r"\d{6,}", transaccion.descripcion or ""))
        resultados = []
        vistos = set()
        for run in runs:
            cuenta = ClienteCuentaBancariaSelector.buscar_por_numero(run)
            if not cuenta or cuenta.cliente.uuid in vistos:
                continue
            vistos.add(cuenta.cliente.uuid)
            nombre = cuenta.cliente.nombre_comercial or cuenta.cliente.razon_social
            resultados.append(
                (
                    cuenta.cliente.uuid,
                    nombre,
                    f"cuenta bancaria {cuenta.banco} ****{run[-4:]} registrada para este cliente",
                )
            )
        return resultados

    @staticmethod
    def _cruzar_cartera(transaccion, monto_tx):
        """Busca en Cartera (cuentas por cobrar, SSoT en apps.clientes) saldos
        pendientes cuyo monto y fecha de vencimiento coincidan con la transaccion --
        unica fuente de la señal monto+fecha para clientes (antes inexistente). Solo
        lectura. Devuelve tuplas (cliente_uuid, nombre, score, razon)."""
        from apps.clientes.models import Cartera

        qs = (
            Cartera.objects.filter(
                estado_pago__in=["SIN_PAGO", "PARCIAL"],
            )
            .select_related("cliente")
            .only(
                "saldo",
                "fecha_vencimiento",
                "numero_factura",
                "cliente__uuid",
                "cliente__nombre_comercial",
                "cliente__razon_social",
            )[:200]
        )
        resultados = []
        for cartera in qs:
            score_monto, razon_monto = _score_monto(monto_tx, cartera.saldo)
            if score_monto == 0:
                continue
            score_fecha, razon_fecha = _score_fecha(transaccion.fecha, cartera.fecha_vencimiento)
            score = score_monto + score_fecha
            razon = (
                f"saldo pendiente de la factura {cartera.numero_factura} coincide con el "
                f"monto{' y la fecha' if score_fecha else ''}"
            )
            nombre = cartera.cliente.nombre_comercial or cartera.cliente.razon_social
            resultados.append((cartera.cliente.uuid, nombre, score, razon))
        return resultados

    @staticmethod
    def calificar_cliente(candidatos_cliente: list) -> str:
        """PLAN_IDENTIFICACION_CLIENTE_CONSIGNACIONES_BANCOS_LOOP.md (LOOP 2): clasifica
        que tan confiable es la identificacion de cliente de UNA transaccion, a partir
        de sus candidatos tipo CLIENTE ya ordenados/sin ordenar. Nunca auto-selecciona --
        solo informa a la UI que tan fuerte es la señal para que el humano decida."""
        if not candidatos_cliente:
            return "SIN_CANDIDATOS"

        ordenados = sorted(candidatos_cliente, key=lambda c: c["score"], reverse=True)
        top = Decimal(str(ordenados[0]["score"]))
        if top < _UMBRAL_MINIMO:
            return "SIN_CANDIDATOS"

        if len(ordenados) > 1:
            segundo = Decimal(str(ordenados[1]["score"]))
            if (top - segundo) < _MARGEN_AMBIGUO:
                return "AMBIGUO"

        return "FUERTE" if top >= _UMBRAL_FUERTE else "DEBIL"

    @staticmethod
    def _sugerir_proveedores(transaccion, descripcion_norm):
        """PLAN_REESTRUCTURACION_CAUSACIONES_BANCOS_CONCILIACION_CXC_CXP_UI_LOOP.md
        (LOOP 6, 2026-10-07): mismo gap real que `_sugerir_clientes()` tenia
        antes de PLAN_IDENTIFICACION_CLIENTE_CONSIGNACIONES_BANCOS_LOOP.md --
        solo buscaba texto (NIT/razon social/nombre comercial). Se agrega el
        mismo cruce monto+fecha contra CuentasPagar (equivalente de Cartera
        del lado de CxP)."""
        from apps.proveedores.models import Proveedor

        qs = Proveedor.objects.filter(activo=True).only(
            "id", "uuid", "numero_documento", "razon_social", "nombre_comercial"
        )[:300]
        por_proveedor = {}
        for proveedor in qs:
            score, razones = _score_texto(
                descripcion_norm, proveedor.numero_documento, proveedor.razon_social, None, None
            )
            if proveedor.nombre_comercial:
                palabras = [
                    p for p in _normalizar(proveedor.nombre_comercial).split() if len(p) > 3
                ]
                if (
                    palabras
                    and any(p in descripcion_norm for p in palabras)
                    and "nombre/razon social" not in " ".join(razones)
                ):
                    score += Decimal("0.25")
                    razones.append("nombre comercial detectado en la descripcion")
            if score > 0:
                por_proveedor[proveedor.uuid] = {
                    "uuid": proveedor.uuid,
                    "nombre": proveedor.nombre_comercial or proveedor.razon_social,
                    "score": score,
                    "razones": razones,
                }

        if transaccion.valor < 0:
            monto_tx = abs(transaccion.valor)
            for (
                proveedor_uuid,
                nombre,
                score_cxp,
                razon,
            ) in BankTransactionMatchingService._cruzar_cxp(transaccion, monto_tx):
                if score_cxp == 0:
                    continue
                existente = por_proveedor.get(proveedor_uuid)
                if existente:
                    existente["score"] += score_cxp
                    existente["razones"].append(razon)
                else:
                    por_proveedor[proveedor_uuid] = {
                        "uuid": proveedor_uuid,
                        "nombre": nombre,
                        "score": score_cxp,
                        "razones": [razon],
                    }

        candidatos = []
        for datos in por_proveedor.values():
            candidatos.append(
                {
                    "tipo": "PROVEEDOR",
                    "uuid": str(datos["uuid"]),
                    "descripcion": datos["nombre"],
                    "monto": None,
                    "score": float(
                        min(datos["score"], Decimal("0.99")).quantize(Decimal("0.0001"))
                    ),
                    "reason": datos["razones"],
                }
            )
        return candidatos

    @staticmethod
    def _cruzar_cxp(transaccion, monto_tx):
        """Equivalente exacto de _cruzar_cartera() del lado de CxP -- busca en
        CuentasPagar saldos pendientes cuyo monto y fecha de vencimiento
        coincidan con la transaccion. Solo lectura. Devuelve tuplas
        (proveedor_uuid, nombre, score, razon)."""
        from apps.proveedores.models import CuentasPagar

        qs = (
            CuentasPagar.objects.filter(
                estado_pago__in=["SIN_PAGO", "PARCIAL"],
            )
            .select_related("proveedor")
            .only(
                "saldo",
                "fecha_vencimiento",
                "numero_factura",
                "proveedor__uuid",
                "proveedor__nombre_comercial",
                "proveedor__razon_social",
            )[:200]
        )
        resultados = []
        for cxp in qs:
            score_monto, razon_monto = _score_monto(monto_tx, cxp.saldo)
            if score_monto == 0:
                continue
            score_fecha, razon_fecha = _score_fecha(transaccion.fecha, cxp.fecha_vencimiento)
            score = score_monto + score_fecha
            razon = (
                f"saldo pendiente de la factura {cxp.numero_factura} coincide con el "
                f"monto{' y la fecha' if score_fecha else ''}"
            )
            nombre = cxp.proveedor.nombre_comercial or cxp.proveedor.razon_social
            resultados.append((cxp.proveedor.uuid, nombre, score, razon))
        return resultados

    @staticmethod
    def _sugerir_gastos(transaccion, descripcion_norm):
        """DocumentoSoporte es el equivalente real de 'Gasto' en este
        proyecto (ver apps/gastos/models.py) -- no existe un modelo
        Gasto propiamente dicho."""
        try:
            from apps.gastos.models import DocumentoSoporte
        except ImportError:
            return []

        monto_tx = abs(transaccion.valor)
        qs = (
            DocumentoSoporte.objects.filter()
            .select_related("proveedor")
            .only(
                "id",
                "uuid",
                "subtotal",
                "fecha",
                "numero_documento_proveedor",
                "proveedor__razon_social",
                "proveedor__numero_documento",
            )[:200]
        )
        candidatos = []
        for doc in qs:
            score_monto, razon_monto = _score_monto(monto_tx, doc.subtotal or Decimal("0"))
            if score_monto == 0:
                continue
            score_fecha, razon_fecha = _score_fecha(transaccion.fecha, doc.fecha)
            nombre = doc.proveedor.razon_social if doc.proveedor_id else None
            nit = doc.proveedor.numero_documento if doc.proveedor_id else None
            score_texto, razones_texto = _score_texto(
                descripcion_norm, nit, nombre, doc.numero_documento_proveedor, transaccion.dcto
            )
            score = min(score_monto + score_fecha + score_texto, Decimal("0.99"))
            razones = [r for r in ([razon_monto, razon_fecha] + razones_texto) if r]
            candidatos.append(
                {
                    "tipo": "GASTO",
                    "uuid": str(doc.uuid),
                    "descripcion": f"Doc. soporte — {nombre or '—'}",
                    "monto": str(doc.subtotal),
                    "score": float(score.quantize(Decimal("0.0001"))),
                    "reason": razones,
                }
            )
        return candidatos
