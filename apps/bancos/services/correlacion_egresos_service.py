"""
Correlacion de EGRESOS del extracto con las facturas de compra (Entrega 2 del plan de Cuentas por Pagar).

Flujo (simetrico al de cobros, decision del usuario 2026-11-11: Bancos es la autoridad del pago):

    debito del extracto -> PROPUESTA (motor, solo lectura de saldos) -> confirmacion humana ->
    aplicacion (por `crear_aplicacion`, que abona la CxP con la FECHA DEL MOVIMIENTO) -> reverso.

Principio (regla del 100 %): el motor NO decide por aproximacion. Los debitos casi nunca nombran al
beneficiario ("TRANSFERENCIA VIRTUAL"), asi que la unica evidencia es el valor y solo se propone cuando:
  - el valor coincide EXACTAMENTE con el saldo de UNA factura de compra, o con la suma exacta de varias
    facturas del MISMO proveedor (hasta `MAX_FACTURAS_COMBINACION`), y esa explicacion es la UNICA posible;
  - ningun otro debito sin aplicar compite por la misma factura (no se propone dos veces el mismo saldo);
  - el movimiento es posterior al corte de saldos y a la emision de la factura.
Lo ambiguo no se propone (se cuenta en el resumen). Un valor que coincide con el NETO de retenciones, o con un
pago ya registrado a mano / en lote (origen MANUAL/LOTE, mismo monto y fecha), se informa pero NO se propone:
requiere decision (retencion = otra politica; pago previo = D-P1 del plan).
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from apps.bancos.models import (
    MovimientoBancarioAplicacion,
    PropuestaPagoProveedor,
    SincronizacionBancaria,
    TransaccionBancaria,
)
from apps.core.corte_saldos import fecha_corte_saldos_iniciales

CERO = Decimal("0.00")
REGLAS_VERSION = "egresos-2026-11-v1"
MAX_FACTURAS_COMBINACION = 4
MAX_FACTURAS_POR_PROVEEDOR = 25
MOTIVO_MINIMO = 5
EP = PropuestaPagoProveedor.Estado
EA = PropuestaPagoProveedor.EstadoAplicacion


class EstadoNoPermitido(APIException):
    status_code = 409
    default_detail = "La propuesta no esta en un estado que permita esta accion."
    default_code = "estado_no_permitido"


def _huella(tx_uuid, asignaciones) -> str:
    base = {
        "tx": str(tx_uuid),
        "asignaciones": sorted((a["factura_uuid"], a["monto"]) for a in asignaciones),
        "reglas": REGLAS_VERSION,
    }
    return hashlib.sha256(json.dumps(base, sort_keys=True).encode()).hexdigest()


def _obligaciones_abiertas() -> list[dict]:
    """Facturas de compra con saldo, posteriores al corte (la lectura que usa el motor)."""
    from apps.facturas.models import Factura

    corte = fecha_corte_saldos_iniciales()
    filas = []
    qs = (
        Factura.objects.filter(naturaleza=Factura.Naturaleza.COMPRA, fecha_emision__date__gt=corte)
        .exclude(tipo=Factura.TipoFactura.NC)
        .exclude(estado__in=[Factura.Estado.ANULADA, Factura.Estado.RECHAZADA])
    )
    for f in qs:
        saldo = f.saldo
        if saldo <= CERO:
            continue
        filas.append(
            {
                "factura_uuid": str(f.uuid),
                "numero": f.numero,
                "proveedor_uuid": str(f.proveedor_uuid) if f.proveedor_uuid else None,
                "proveedor_nit": f.emisor_nit or "",
                "proveedor_nombre": f.emisor_razon_social or "",
                "emision": f.fecha_emision.date(),
                "saldo": saldo,
                "neto": saldo - (f.total_retencion_fuente + f.total_reteica + f.total_reteiva),
            }
        )
    return filas


def _explicaciones(valor: Decimal, fecha, obligaciones: list[dict]) -> list[tuple[dict, ...]]:
    """Todas las formas exactas de cubrir `valor`: una factura, o varias del mismo proveedor."""
    vigentes = [o for o in obligaciones if o["emision"] <= fecha]
    resultado = [(o,) for o in vigentes if o["saldo"] == valor]
    por_proveedor = defaultdict(list)
    for o in vigentes:
        por_proveedor[o["proveedor_nit"] or o["proveedor_uuid"] or o["factura_uuid"]].append(o)
    for grupo in por_proveedor.values():
        if len(grupo) < 2 or len(grupo) > MAX_FACTURAS_POR_PROVEEDOR:
            continue
        for n in range(2, min(MAX_FACTURAS_COMBINACION, len(grupo)) + 1):
            for combo in itertools.combinations(grupo, n):
                if sum((o["saldo"] for o in combo), CERO) == valor:
                    resultado.append(combo)
    return resultado


def _debitos_sin_resolver():
    from apps.proveedores.models import PagoProveedor

    corte = fecha_corte_saldos_iniciales()
    respaldan = PagoProveedor.objects.filter(respaldo_transaccion_uuid__isnull=False).values(
        "respaldo_transaccion_uuid"
    )
    return (
        TransaccionBancaria.objects.filter(valor__lt=0, fecha__gt=corte, conciliado=False)
        .exclude(
            uuid__in=respaldan
        )  # un debito que ya respalda un pago historico no se vuelve a proponer
        .exclude(aplicaciones__isnull=False)
        .order_by("fecha", "id")
    )


class CorrelacionEgresosService:
    # ------------------------------------------------------------------ motor
    @classmethod
    def analizar(cls) -> dict:
        """Solo lectura: que propondria el motor y que casos se informan sin proponer."""
        from apps.proveedores.models import PagoProveedor

        obligaciones = _obligaciones_abiertas()
        debitos = list(_debitos_sin_resolver())
        candidatas, resumen = [], defaultdict(int)
        competidores = defaultdict(list)  # factura_uuid -> debitos que la explican
        explicaciones_por_tx = {}
        for tx in debitos:
            valor = abs(tx.valor)
            exp = _explicaciones(valor, tx.fecha, obligaciones)
            explicaciones_por_tx[tx.pk] = exp
            for combo in exp:
                for o in combo:
                    competidores[o["factura_uuid"]].append(tx.pk)
        informe_neto, informe_previo = [], []
        for tx in debitos:
            valor = abs(tx.valor)
            exp = explicaciones_por_tx[tx.pk]
            if not exp:
                resumen["sin_candidata"] += 1
                neto = [o for o in obligaciones if o["neto"] == valor and o["emision"] <= tx.fecha]
                if neto:
                    informe_neto.append(
                        {
                            "transaccion": str(tx.uuid),
                            "fecha": tx.fecha.isoformat(),
                            "valor": f"{valor:.2f}",
                            "facturas": [o["numero"] for o in neto],
                        }
                    )
                previo = PagoProveedor.objects.filter(
                    estado="CONFIRMADO",
                    monto=valor,
                    fecha=tx.fecha,
                    origen__in=["MANUAL", "LOTE", "CORREO"],
                ).select_related("cuenta_pagar")
                if previo.exists():
                    informe_previo.append(
                        {
                            "transaccion": str(tx.uuid),
                            "fecha": tx.fecha.isoformat(),
                            "valor": f"{valor:.2f}",
                            "pagos_previos": [
                                {"factura": p.cuenta_pagar.numero_factura, "origen": p.origen}
                                for p in previo
                            ],
                        }
                    )
                continue
            if len(exp) > 1:
                resumen["ambiguas"] += 1
                continue
            combo = exp[0]
            if any(len(competidores[o["factura_uuid"]]) > 1 for o in combo):
                resumen["compiten_varios_debitos"] += 1
                continue
            candidatas.append((tx, combo))
        resumen["debitos_sin_resolver"] = len(debitos)
        resumen["propuestas_posibles"] = len(candidatas)
        return {
            "candidatas": candidatas,
            "resumen": dict(resumen),
            "coinciden_con_neto_de_retenciones": informe_neto,
            "coinciden_con_pago_previo": informe_previo,
        }

    @classmethod
    def proponer(cls, perfil=None, dry_run: bool = False) -> dict:
        """Guarda la bandeja (idempotente por huella). `dry_run`: solo informa."""
        analisis = cls.analizar()
        salida = {
            "reglas_version": REGLAS_VERSION,
            "resumen": analisis["resumen"],
            "coinciden_con_neto_de_retenciones": analisis["coinciden_con_neto_de_retenciones"],
            "coinciden_con_pago_previo": analisis["coinciden_con_pago_previo"],
            "propuestas": [],
        }
        creadas = actualizadas = obsoletas = 0
        with transaction.atomic():
            vigentes = set()
            for tx, combo in analisis["candidatas"]:
                asignaciones = [
                    {
                        "factura_uuid": o["factura_uuid"],
                        "numero": o["numero"],
                        "monto": f"{o['saldo']:.2f}",
                    }
                    for o in combo
                ]
                huella = _huella(tx.uuid, asignaciones)
                vigentes.add(tx.pk)
                existente = PropuestaPagoProveedor.objects.filter(
                    transaccion=tx, huella=huella
                ).first()
                salida["propuestas"].append(
                    {"transaccion": str(tx.uuid), "facturas": [a["numero"] for a in asignaciones]}
                )
                if dry_run:
                    continue
                if existente:
                    if existente.estado == EP.PROPUESTA:
                        existente.vista_en = timezone.now()
                        existente.save(update_fields=["vista_en", "updated_at"])
                        actualizadas += 1
                    continue  # confirmada / rechazada con la misma evidencia: no se vuelve a proponer
                for abierta in PropuestaPagoProveedor.objects.filter(
                    transaccion=tx, estado=EP.PROPUESTA
                ):
                    cls._cerrar(abierta, EP.OBSOLETA, "La evidencia cambio.", None, "OBSOLETAR")
                    obsoletas += 1
                PropuestaPagoProveedor.objects.create(
                    transaccion=tx,
                    resultado="VALOR_UNICO" if len(combo) == 1 else "COMBINACION_UNICA",
                    proveedor_uuid=combo[0]["proveedor_uuid"],
                    proveedor_nombre=combo[0]["proveedor_nombre"],
                    valor_movimiento=abs(tx.valor),
                    asignaciones=asignaciones,
                    evidencia={
                        "descripcion_extracto": tx.descripcion,
                        "fecha_movimiento": tx.fecha.isoformat(),
                        "criterio": "El valor coincide de forma unica con el saldo de la(s) factura(s).",
                        "reglas": REGLAS_VERSION,
                    },
                    reglas_version=REGLAS_VERSION,
                    huella=huella,
                    vista_en=timezone.now(),
                    historial=[cls._evento(perfil, "PROPONER", "", "motor")],
                )
                creadas += 1
            if not dry_run:
                # lo que ya no se explica (se aplico, ya no es unico...) deja de estar propuesto
                for abierta in PropuestaPagoProveedor.objects.filter(estado=EP.PROPUESTA).exclude(
                    transaccion_id__in=vigentes
                ):
                    cls._cerrar(
                        abierta, EP.OBSOLETA, "Ya no se explica de forma unica.", None, "OBSOLETAR"
                    )
                    obsoletas += 1
        salida.update(creadas=creadas, actualizadas=actualizadas, obsoletas=obsoletas)
        return salida

    # ------------------------------------------------------------------ revision humana
    @staticmethod
    def _evento(perfil, accion, motivo, detalle="") -> dict:
        user = getattr(perfil, "user", None)
        return {
            "accion": accion,
            "actor": (user.get_full_name() or user.get_username()) if user else "sistema",
            "cuando": timezone.now().isoformat(),
            "motivo": motivo,
            "detalle": detalle,
        }

    @classmethod
    def _cerrar(cls, p, estado, motivo, perfil, accion):
        p.estado = estado
        p.motivo_estado = motivo
        p.revisado_por = perfil
        p.revisado_en = timezone.now()
        p.historial = [*p.historial, cls._evento(perfil, accion, motivo)]
        p.save(
            update_fields=[
                "estado",
                "motivo_estado",
                "revisado_por",
                "revisado_en",
                "historial",
                "updated_at",
            ]
        )
        return p

    @staticmethod
    def _bloquear(propuesta):
        p = PropuestaPagoProveedor.objects.select_for_update().get(pk=propuesta.pk)
        tx = TransaccionBancaria.objects.select_for_update().get(pk=p.transaccion_id)
        return p, tx

    @staticmethod
    def _motivo(motivo: str, obligatorio: bool) -> str:
        motivo = (motivo or "").strip()
        if obligatorio and len(motivo) < MOTIVO_MINIMO:
            raise ValidationError({"motivo": "Escriba el motivo (al menos 5 caracteres)."})
        return motivo

    @classmethod
    def confirmar(cls, propuesta, perfil, motivo: str = ""):
        motivo = cls._motivo(motivo, obligatorio=False)
        with transaction.atomic():
            p, tx = cls._bloquear(propuesta)
            if p.estado != EP.PROPUESTA:
                raise EstadoNoPermitido(
                    f"La propuesta esta {p.get_estado_display().lower()}: solo se confirma una abierta."
                )
            if tx.aplicaciones.exists():
                raise ValidationError(
                    {"transaccion": "El movimiento ya tiene aplicaciones en Bancos."}
                )
            cls._validar_reparto(
                p
            )  # se revalida contra el estado de hoy, no el de cuando se propuso
            return cls._cerrar(p, EP.CONFIRMADA, motivo, perfil, "CONFIRMAR")

    @classmethod
    def rechazar(cls, propuesta, perfil, motivo: str):
        motivo = cls._motivo(motivo, obligatorio=True)
        with transaction.atomic():
            p, _tx = cls._bloquear(propuesta)
            if p.estado != EP.PROPUESTA:
                raise EstadoNoPermitido(
                    f"La propuesta esta {p.get_estado_display().lower()}: solo se rechaza una abierta."
                )
            return cls._cerrar(p, EP.RECHAZADA, motivo, perfil, "RECHAZAR")

    @classmethod
    def revertir(cls, propuesta, perfil, motivo: str):
        """Deshace una confirmacion (vuelve a la bandeja). No si ya hay aplicaciones: se reversan antes."""
        motivo = cls._motivo(motivo, obligatorio=True)
        with transaction.atomic():
            p, tx = cls._bloquear(propuesta)
            if p.estado != EP.CONFIRMADA:
                raise EstadoNoPermitido("Solo se revierte una propuesta confirmada.")
            if MovimientoBancarioAplicacion.objects.filter(transaccion=tx).exists():
                raise ValidationError(
                    {
                        "transaccion": (
                            "El movimiento ya tiene aplicaciones en Bancos: reverselas antes de "
                            "revertir la confirmacion."
                        )
                    }
                )
            if p.estado_aplicacion != EA.SIN_APLICAR:
                p.estado_aplicacion = EA.SIN_APLICAR
                p.save(update_fields=["estado_aplicacion", "updated_at"])
            return cls._cerrar(p, EP.PROPUESTA, motivo, perfil, "REVERTIR")

    # ------------------------------------------------------------------ aplicacion
    @staticmethod
    def _validar_reparto(p) -> list[dict]:
        """Las asignaciones validadas contra las facturas de hoy (compra, no NC, no anulada, con saldo)."""
        from apps.facturas.models import Factura

        if not p.asignaciones:
            raise ValidationError(
                {"asignaciones": "La propuesta no reparte el pago entre facturas."}
            )
        reparto, vistas = [], set()
        for a in p.asignaciones:
            factura = Factura.objects.filter(uuid=a["factura_uuid"]).first()
            if factura is None:
                raise ValidationError(
                    {"asignaciones": f"La factura {a.get('numero')} ya no existe en el ERP."}
                )
            if (
                factura.naturaleza != Factura.Naturaleza.COMPRA
                or factura.tipo == Factura.TipoFactura.NC
                or factura.estado in (Factura.Estado.ANULADA, Factura.Estado.RECHAZADA)
            ):
                raise ValidationError(
                    {"asignaciones": f"{factura.numero} no es una factura de compra pagable."}
                )
            monto = Decimal(a["monto"])
            if monto > factura.saldo:
                raise ValidationError(
                    {
                        "asignaciones": (
                            f"La factura {factura.numero} ya solo tiene {factura.saldo} de saldo "
                            f"(la propuesta era por {monto}): alguien la pago o la abono antes."
                        )
                    }
                )
            if factura.uuid in vistas:
                raise ValidationError(
                    {"asignaciones": f"La factura {factura.numero} aparece dos veces."}
                )
            vistas.add(factura.uuid)
            reparto.append({"factura": factura, "monto": monto})
        return reparto

    @classmethod
    def aplicar(cls, propuesta, perfil, motivo: str = ""):
        from apps.bancos.services.crud_service import MovimientoBancarioAplicacionCRUDService

        with transaction.atomic():
            p, tx = cls._bloquear(propuesta)
            if p.estado != EP.CONFIRMADA:
                raise EstadoNoPermitido("Solo se aplica una propuesta confirmada.")
            if p.estado_aplicacion != EA.SIN_APLICAR:
                raise EstadoNoPermitido(
                    f"La propuesta ya esta {p.get_estado_aplicacion_display().lower()}: no se aplica dos veces."
                )
            reparto = cls._validar_reparto(p)
            inicio = timezone.now()
            antes = {r["factura"].uuid: r["factura"].valor_pagado for r in reparto}
            aplicaciones = [
                MovimientoBancarioAplicacionCRUDService.crear_aplicacion(
                    tx,
                    {
                        "tipo_referencia": "FACTURA_COMPRA",
                        "referencia_uuid": r["factura"].uuid,
                        "monto_aplicado": r["monto"],
                        "fecha_aplicacion": tx.fecha,  # el pago es del dia en que salio la plata
                        "tercero_tipo": "PROVEEDOR" if p.proveedor_uuid else None,
                        "tercero_uuid": p.proveedor_uuid,
                        "origen_matching": "CORRELACION",
                        "notas": f"Propuesta de pago {p.uuid}",
                        "propuesta_pago": p,
                    },
                )
                for r in reparto
            ]
            # Nada se da por aplicado sin comprobarlo: el abono en CxP es best-effort hacia Bancos, y si no
            # llego a la factura (p. ej. no se pudo resolver el proveedor) la propuesta NO queda aplicada.
            from apps.facturas.models import Factura

            for r in reparto:
                ahora = Factura.objects.only("valor_pagado").get(pk=r["factura"].pk).valor_pagado
                if ahora - antes[r["factura"].uuid] != r["monto"]:
                    raise ValidationError(
                        {
                            "asignaciones": (
                                f"No se pudo abonar la factura {r['factura'].numero} en Cuentas por Pagar "
                                "(revise que tenga proveedor resoluble). No se aplico nada."
                            )
                        }
                    )
            pendientes = list(
                SincronizacionBancaria.objects.filter(
                    factura_uuid__in=[r["factura"].uuid for r in reparto],
                    operacion=SincronizacionBancaria.Operacion.ABONO,
                    estado=SincronizacionBancaria.Estado.PENDIENTE,
                    updated_at__gte=inicio,
                )
            )
            p.estado_aplicacion = EA.PENDIENTE_APLICACION if pendientes else EA.APLICADA
            p.aplicado_por = perfil
            p.aplicado_en = timezone.now()
            p.historial = [
                *p.historial,
                cls._evento(
                    perfil,
                    "APLICAR",
                    (motivo or "").strip(),
                    json.dumps(
                        {
                            "aplicaciones": [str(a.uuid) for a in aplicaciones],
                            "sincronizaciones_pendientes": [str(s.uuid) for s in pendientes],
                        }
                    ),
                ),
            ]
            p.save(
                update_fields=[
                    "estado_aplicacion",
                    "aplicado_por",
                    "aplicado_en",
                    "historial",
                    "updated_at",
                ]
            )
            return p

    @classmethod
    def reintentar(cls, propuesta, perfil, motivo: str = ""):
        """Reintenta en CxP lo que quedo pendiente; nunca crea aplicaciones nuevas (no duplica el pago)."""
        from apps.bancos.services.payment_application_service import PaymentApplicationService

        with transaction.atomic():
            p, _tx = cls._bloquear(propuesta)
            if p.estado_aplicacion != EA.PENDIENTE_APLICACION:
                raise EstadoNoPermitido(
                    "Solo se reintenta una propuesta pendiente de aplicar en Cuentas por Pagar."
                )
            uuids = set()
            for ev in p.historial:
                if ev.get("accion") in ("APLICAR", "REINTENTAR") and ev.get("detalle"):
                    uuids.update(json.loads(ev["detalle"]).get("sincronizaciones_pendientes", []))
            siguen = []
            for s in SincronizacionBancaria.objects.select_for_update().filter(
                uuid__in=list(uuids)
            ):
                if not PaymentApplicationService.reintentar(s):
                    siguen.append(s)
            if not siguen:
                p.estado_aplicacion = EA.APLICADA
                p.aplicado_por = perfil
                p.aplicado_en = timezone.now()
            p.historial = [
                *p.historial,
                cls._evento(
                    perfil,
                    "REINTENTAR",
                    (motivo or "").strip(),
                    json.dumps({"sincronizaciones_pendientes": [str(s.uuid) for s in siguen]}),
                ),
            ]
            p.save(
                update_fields=[
                    "estado_aplicacion",
                    "aplicado_por",
                    "aplicado_en",
                    "historial",
                    "updated_at",
                ]
            )
            return p
