"""
Cierre anual (auditoria CTB-10; decision del usuario 2026-11-27).

Un asiento al 31 de diciembre salda las cuentas de resultado (clases 4 a 7), por cuenta y tercero, contra la
utilidad (360505) o la perdida (361005) del ejercicio. Los estados de resultado lo excluyen; el balance lo ve
como cualquier asiento. No se corrige con reversos: se elimina o se genera de nuevo, y si cambia el libro del
año se actualiza en cascada. No hay asiento de apertura del año siguiente: el libro es continuo.
"""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.contabilidad.cierre import APP, CUENTA_PERDIDA, CUENTA_UTILIDAD, MODELO
from apps.contabilidad.guarda import periodo_cerrado_autorizado
from apps.contabilidad.models import (
    AsientoContable,
    BitacoraPeriodo,
    CuentaContable,
    MovimientoContable,
    PeriodoContable,
)
from apps.contabilidad.services import periodo_service
from apps.core.models import Ejercicio

CERO = Decimal("0.00")


class CierreAnualService:
    @staticmethod
    def asiento_de(anio: int) -> AsientoContable | None:
        return AsientoContable.objects.filter(
            documento_origen_app=APP, documento_origen_modelo=MODELO, documento_origen_id=anio
        ).first()

    @staticmethod
    def lineas(anio: int) -> tuple[list[dict[str, Any]], Decimal]:
        """(lineas del asiento de cierre, resultado del año: utilidad positiva, perdida negativa)."""
        filas = (
            MovimientoContable.objects.filter(
                asiento__estado="APROBADO",
                asiento__fecha__gte=date(anio, 1, 1),
                asiento__fecha__lte=date(anio, 12, 31),
            )
            .exclude(asiento__documento_origen_modelo=MODELO)
            .values_list(
                "cuenta_codigo",
                "cuenta__codigo",
                "tercero_nit",
                "tercero_razon_social",
                "debe",
                "haber",
            )
        )
        netos: dict[tuple[str, str], Decimal] = defaultdict(lambda: CERO)
        razones: dict[str, str] = {}
        for codigo, respaldo, nit, razon, debe, haber in filas:
            codigo = codigo or respaldo or ""
            if codigo[:1] not in ("4", "5", "6", "7"):
                continue
            nit = (nit or "").strip()
            netos[(codigo, nit)] += (debe or CERO) - (haber or CERO)
            if nit and razon:
                razones[nit] = razon
        lineas = [
            _linea(codigo, nit, razones.get(nit, ""), -neto)
            for (codigo, nit), neto in sorted(netos.items())
            if neto
        ]
        resultado = -sum(netos.values(), CERO)
        if resultado:
            cuenta = CUENTA_UTILIDAD if resultado > 0 else CUENTA_PERDIDA
            lineas.append(_linea(cuenta, "", "", -resultado))
        return lineas, resultado

    @classmethod
    def vista_previa(cls, anio: int) -> dict[str, Any]:
        """Lo que haria el cierre del año y lo que lo impide. No escribe nada."""
        lineas, resultado = cls.lineas(anio)
        existente = cls.asiento_de(anio)
        nombres = dict(
            CuentaContable.objects.filter(
                codigo__in=[li["cuenta_codigo"] for li in lineas]
            ).values_list("codigo", "nombre")
        )
        for linea in lineas:
            linea["cuenta_nombre"] = nombres.get(linea["cuenta_codigo"], "")
        return {
            "anio": anio,
            "resultado": resultado,
            "asiento": (
                {"numero": existente.numero, "uuid": str(existente.uuid)} if existente else None
            ),
            "bloqueos": [] if existente else cls._bloqueos(anio, lineas),
            "lineas": lineas,
        }

    @classmethod
    def _bloqueos(cls, anio: int, lineas: list) -> list[dict[str, Any]]:
        bloqueos: list[dict[str, Any]] = []

        def bloquear(tipo, detalle):
            bloqueos.append({"tipo": tipo, "detalle": detalle})

        fin = date(anio, 12, 31)
        if timezone.localdate() <= fin:
            bloquear("anio_no_ha_terminado", f"El año {anio} termina el 31/12/{anio}.")
        periodos = PeriodoContable.objects.filter(
            fecha_inicio__gte=date(anio, 1, 1), fecha_fin__lte=fin
        )
        total = periodos.count()
        abiertos = sorted(periodos.exclude(estado="CERRADO").values_list("periodo", flat=True))
        if total != 12:
            bloquear("faltan_periodos", f"El año {anio} tiene {total} de 12 periodos mensuales.")
        if abiertos:
            bloquear("periodos_abiertos", f"Cierre primero los periodos: {', '.join(abiertos)}.")
        borradores = AsientoContable.objects.filter(
            estado="BORRADOR", fecha__gte=date(anio, 1, 1), fecha__lte=fin
        ).count()
        if borradores:
            bloquear("asientos_en_borrador", f"Hay {borradores} asiento(s) en BORRADOR en {anio}.")
        if not lineas:
            bloquear(
                "sin_resultado", f"No hay movimientos de ingresos, gastos ni costos en {anio}."
            )
        faltantes = {li["cuenta_codigo"] for li in lineas} - set(
            CuentaContable.objects.filter(nivel=6).values_list("codigo", flat=True)
        )
        if faltantes:
            bloquear(
                "cuentas_no_creadas",
                "Cree como auxiliares (nivel 6) las cuentas: " + ", ".join(sorted(faltantes)) + ".",
            )
        diciembre = periodos.filter(fecha_fin=fin).first()
        if diciembre is not None:
            bloqueos.extend(periodo_service.bloqueos_conciliacion(diciembre))
        return bloqueos

    @classmethod
    @transaction.atomic
    def ejecutar(cls, anio: int, usuario=None, excepcion_conciliacion: Any = "") -> AsientoContable:
        # Serializa dos cierres simultaneos del mismo año.
        list(PeriodoContable.objects.select_for_update().filter(fecha_fin__year=anio))
        previa = cls.vista_previa(anio)
        if previa["asiento"]:
            raise ValidationError(
                {"anio": f"El año {anio} ya esta cerrado ({previa['asiento']['numero']})."}
            )
        motivo = str(excepcion_conciliacion or "").strip()
        if motivo:
            motivo = periodo_service.exigir_motivo("excepcion_conciliacion", motivo)
        excepciones = [b for b in previa["bloqueos"] if motivo and b.get("autorizable")]
        pendientes = [b for b in previa["bloqueos"] if b not in excepciones]
        if pendientes:
            raise ValidationError(
                {
                    "detail": f"No se puede cerrar el año {anio}: "
                    + " ".join(b["detalle"] for b in pendientes),
                    "bloqueos": pendientes,
                }
            )
        asiento = cls._crear(anio, previa["lineas"], usuario)
        ejercicio_previo = (
            Ejercicio.objects.filter(anio=anio).values_list("estado", flat=True).first()
        )
        periodo = asiento.periodo_contable
        nota = f"Cierre anual {anio}: {asiento.numero}"
        periodo.observaciones = f"{periodo.observaciones or ''} | {nota}".strip(" |")
        periodo.save(update_fields=["observaciones"])
        Ejercicio.objects.filter(anio=anio).update(estado=Ejercicio.Estado.CERRADO)
        periodo_service.registrar(
            periodo,
            "CIERRE_ANUAL",
            usuario=usuario,
            motivo=motivo,
            detalle={
                "asiento": asiento.numero,
                "resultado": f"{previa['resultado']:.2f}",
                "excepciones": excepciones,
                "ejercicio_previo": ejercicio_previo,
            },
        )
        return asiento

    @classmethod
    def _crear(cls, anio: int, lineas: list, usuario=None, consecutivo=None) -> AsientoContable:
        from apps.contabilidad.services.business_service import ContabilidadBusinessService

        fin = date(anio, 12, 31)
        periodo = PeriodoContable.objects.filter(fecha_inicio__lte=fin, fecha_fin__gte=fin).first()
        cuentas = {
            c.codigo: c
            for c in CuentaContable.objects.filter(
                codigo__in=[li["cuenta_codigo"] for li in lineas]
            )
        }
        total = sum((li["debe"] for li in lineas), CERO)
        with periodo_cerrado_autorizado():
            asiento = AsientoContable.objects.create(
                numero=f"CIE-{anio}-{uuid.uuid4().hex[:8].upper()}",
                fecha=fin,
                descripcion=f"Cierre anual {anio}: ingresos, gastos y costos contra el resultado",
                estado="APROBADO",
                periodo_contable=periodo,
                documento_origen_app=APP,
                documento_origen_modelo=MODELO,
                documento_origen_id=anio,
                documento_origen_numero=f"CIERRE-{anio}",
                debe_total=total,
                haber_total=total,
                total_debe=total,
                total_haber=total,
                creado_por=usuario,
                aprobado_por=usuario,
            )
            MovimientoContable.objects.bulk_create(
                [
                    MovimientoContable(
                        asiento=asiento,
                        cuenta=cuentas.get(li["cuenta_codigo"]),
                        cuenta_codigo=li["cuenta_codigo"],
                        descripcion=f"Cierre anual {anio}",
                        debe=li["debe"],
                        haber=li["haber"],
                        tercero_nit=li["tercero_nit"] or None,
                        tercero_razon_social=li["tercero_razon_social"] or None,
                        orden=orden,
                    )
                    for orden, li in enumerate(lineas, start=1)
                ]
            )
            if consecutivo:
                asiento.tipo_comprobante_ref_id, asiento.numero_comprobante = consecutivo
                asiento.save(update_fields=["tipo_comprobante_ref", "numero_comprobante"])
            else:
                # Solo se numera: el cierre repite los terceros del libro, no se le exige completarlos.
                ContabilidadBusinessService._numerar_comprobante(asiento)
        return asiento

    @classmethod
    def al_eliminar(cls, asiento, usuario=None) -> None:
        """Lo que deshace borrar el asiento de cierre: el ejercicio vuelve a como estaba."""
        cierre = BitacoraPeriodo.objects.filter(
            accion="CIERRE_ANUAL",
            periodo__fecha_fin=asiento.fecha,
            detalle__has_key="ejercicio_previo",
        ).first()  # el mas reciente (orden del modelo)
        previo = cierre.detalle["ejercicio_previo"] if cierre else None
        Ejercicio.objects.filter(
            anio=asiento.documento_origen_id, estado=Ejercicio.Estado.CERRADO
        ).update(estado=previo or Ejercicio.Estado.ABIERTO)
        periodo = PeriodoContable.objects.filter(
            fecha_inicio__lte=asiento.fecha, fecha_fin__gte=asiento.fecha
        ).first()
        if periodo is not None:
            periodo_service.registrar(
                periodo, "ANULA_ANUAL", usuario=usuario, detalle={"asiento": asiento.numero}
            )

    @classmethod
    @transaction.atomic
    def regenerar(cls, anterior: AsientoContable, usuario=None) -> AsientoContable:
        """Borra el asiento de cierre y lo genera de nuevo con el libro de hoy, con el mismo consecutivo."""
        anio = anterior.documento_origen_id
        lineas, _resultado = cls.lineas(anio)
        if not lineas:
            raise ValidationError(
                {"asiento": f"Hoy no hay resultado que cerrar en {anio}. No se elimino nada."}
            )
        consecutivo = None
        if anterior.numero_comprobante:
            consecutivo = (anterior.tipo_comprobante_ref_id, anterior.numero_comprobante)
        usuario = usuario or anterior.creado_por
        reemplazado = anterior.numero
        cls._borrar(anterior)
        asiento = cls._crear(anio, lineas, usuario, consecutivo)
        periodo_service.registrar(
            asiento.periodo_contable,
            "CIERRE_ANUAL",
            usuario=usuario,
            motivo=f"Generado de nuevo (reemplaza a {reemplazado}).",
            detalle={"asiento": asiento.numero},
        )
        return asiento

    @staticmethod
    def _borrar(asiento) -> None:
        with periodo_cerrado_autorizado():
            asiento.movimientos.all().delete()
            asiento.delete()

    @classmethod
    def actualizar(cls, anios) -> None:
        """Cascada: si cambio el libro de un año cerrado, su asiento de cierre se genera de nuevo."""
        for anio in sorted(set(anios)):
            asiento = cls.asiento_de(anio)
            if asiento is None:
                continue
            lineas, _resultado = cls.lineas(anio)
            actuales = sorted(
                (m.cuenta_codigo, m.tercero_nit or "", m.debe, m.haber)
                for m in asiento.movimientos.all()
            )
            nuevas = sorted(
                (li["cuenta_codigo"], li["tercero_nit"], li["debe"], li["haber"]) for li in lineas
            )
            if actuales == nuevas:
                continue
            if lineas:
                cls.regenerar(asiento)
            else:
                cls.al_eliminar(asiento)
                cls._borrar(asiento)


def _linea(cuenta: str, nit: str, razon: str, valor: Decimal) -> dict[str, Any]:
    """Valor positivo = debito; negativo = credito."""
    return {
        "cuenta_codigo": cuenta,
        "tercero_nit": nit,
        "tercero_razon_social": razon,
        "debe": valor if valor > 0 else CERO,
        "haber": -valor if valor < 0 else CERO,
    }
