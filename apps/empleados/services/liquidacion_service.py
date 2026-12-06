"""
Liquidaciones de prestaciones por empleado: prima de servicios, cesantias, vacaciones y la
liquidacion definitiva, todas con la hoja oficial y segun el contrato del empleado.

`preparar` calcula (sin escribir), `crear` guarda y `generar_lote` recorre los empleados activos
para liquidar un mismo concepto a todos (primero se simula, despues se aplica). `marcar_pagado`
registra el pago y, en una definitiva, salda el prestamo del contrato.
"""

from datetime import date, datetime
from decimal import Decimal

from django.db import transaction
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError

from apps.core.formatting import formatear_cop
from apps.empleados.models import Contrato, Empleado, LiquidacionPrestacion, PlantillaLiquidacion
from apps.empleados.services.business_service import NominaCalculationService
from apps.empleados.services.liquidacion_formal import (
    CONCEPTOS_POR_TIPO,
    LiquidacionFormalService,
)

TIPOS_PARCIALES = tuple(CONCEPTOS_POR_TIPO)


def _fecha(valor) -> date | None:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return parse_date(str(valor)) if valor else None


class LiquidacionService:
    @staticmethod
    @transaction.atomic
    def marcar_pagado(
        liquidacion: LiquidacionPrestacion, *, desde_nomina: bool = False
    ) -> LiquidacionPrestacion:
        """Registra el pago de una liquidacion. La definitiva salda el prestamo que descuenta.

        Solo se paga si el prestamo del contrato sigue siendo el que se desconto al calcularla (si cambio,
        hay que generarla de nuevo). Si la liquidacion no alcanzaba a cubrirlo (total negativo), queda
        debiendo la diferencia.
        """
        liquidacion = LiquidacionPrestacion.objects.select_for_update().get(pk=liquidacion.pk)
        if liquidacion.estado != "PROYECTADO":
            raise ValidationError({"estado": "La liquidacion ya esta pagada."})
        if liquidacion.devengo_id and not desde_nomina:
            raise ValidationError(
                {
                    "estado": "Esta liquidación va en una nómina: se paga con la nómina, no por separado."
                }
            )
        if liquidacion.tipo_liquidacion == "LIQUIDACION_DEFINITIVA":
            contrato = Contrato.objects.select_for_update().get(pk=liquidacion.contrato_id)
            saldo, descontado = contrato.prestamos_empresa, liquidacion.otras_deducciones
            # Pagada con la nomina: el prestamo ya se valido al enlazarla (y la nomina no se detiene).
            if saldo != descontado and not desde_nomina:
                raise ValidationError(
                    {
                        "prestamos": f"El prestamo del contrato ({formatear_cop(saldo)}) no es el que "
                        f"descuenta esta liquidacion ({formatear_cop(descontado)}). Eliminela y "
                        "generela de nuevo."
                    }
                )
            sin_cubrir = min(max(-liquidacion.valor_total, Decimal("0")), descontado)
            if saldo != sin_cubrir:
                contrato.prestamos_empresa = sin_cubrir
                contrato.save(update_fields=["prestamos_empresa", "updated_at"])
        liquidacion.estado = "PAGADO"
        liquidacion.save(update_fields=["estado", "updated_at"])
        return liquidacion

    @staticmethod
    def preparar(
        contrato: Contrato,
        tipo_liquidacion: str,
        fecha_corte,
        *,
        dias_salario_pendiente=0,
        indemnizacion=Decimal("0"),
        opciones: dict | None = None,
        causa: str = "",
        cargo: str = "",
        elaborado_por: str = "",
        observaciones: str = "",
        plantilla_uuid=None,
    ) -> dict:
        """Calcula la liquidacion de un contrato y devuelve los campos de `LiquidacionPrestacion`.

        `plantilla_uuid`: plantilla normativa a aplicar (si no, la activa del tipo de contrato o la
        general). El resultado trae `plantilla_uuid` y `plantilla_snapshot` (copia de las reglas
        usadas) y el desglose paso a paso en `desglose_conceptos["pasos"]`."""
        opciones = dict(opciones or {})
        if plantilla_uuid:
            opciones["plantilla_uuid"] = plantilla_uuid
        if tipo_liquidacion not in dict(LiquidacionPrestacion.TIPOS):
            raise ValidationError({"tipo_liquidacion": "Tipo de liquidación no válido."})
        resultados = NominaCalculationService.calcular_liquidacion_prestaciones(
            contrato=contrato,
            tipo_liquidacion=tipo_liquidacion,
            fecha_corte=fecha_corte,
            dias_salario_pendiente=dias_salario_pendiente,
            indemnizacion=indemnizacion,
            opciones=opciones,
        )
        formal = resultados.pop("formal", None)
        snap = resultados.pop("plantilla", None)

        if tipo_liquidacion == "PRIMA_SERVICIOS":
            dias = resultados["dias_primas"]
        elif tipo_liquidacion == "CESANTIAS":
            dias = resultados["dias_cesantias"]
        elif tipo_liquidacion == "VACACIONES":
            dias = resultados["dias_vacaciones"]
        else:
            dias = resultados["dias_cesantias"]
        # Total neto de la hoja: en cesantias incluye sus intereses.
        valor = resultados["total_neto"]

        salario_base = Decimal(str(contrato.salario_mensual)) + Decimal(
            str(contrato.auxilio_transporte)
        )
        desglose = {
            clave: (str(v) if isinstance(v, Decimal) else v)
            for clave, v in resultados.items()
            if clave != "formal"
        }
        campos = {
            "tipo_liquidacion": tipo_liquidacion,
            "fecha_corte": _fecha(fecha_corte),
            "dias_base_calculo": dias,
            "base_salarial": salario_base,
            "valor_total": valor,
            "desglose_conceptos": desglose,
            "observaciones": observaciones,
            "plantilla_uuid": (snap or {}).get("uuid"),
            "plantilla_snapshot": snap,
        }
        if formal:
            desglose["pasos"] = formal.get("pasos", [])
            # Parte del salario pendiente que es auxilio de transporte (la contabilidad la lleva a su cuenta).
            desglose["auxilio_pendiente"] = str(formal["auxilio_pendiente"])
            if tipo_liquidacion == "PRIMA_SERVICIOS":
                # Legal vs extralegal y los cambios manuales: quedan guardados con la liquidacion.
                desglose["prima_detalle"] = {
                    "base": formal["base_prima"],
                    "prima_legal": formal["valor_prima_legal"],
                    "prima_extralegal": formal["valor_prima_extralegal"],
                    "dias_no_remunerados": formal["dias_prima_no_remunerados"],
                    "ajustes_manuales": (opciones.get("ajustes_prima") or {}),
                }
                desglose["prima_detalle"] = {
                    k: (str(v) if isinstance(v, Decimal) else v)
                    for k, v in desglose["prima_detalle"].items()
                }
                desglose["prima_detalle"]["ajustes_manuales"] = {
                    k: str(v) for k, v in desglose["prima_detalle"]["ajustes_manuales"].items()
                }
            campos.update(
                LiquidacionFormalService.campos_modelo(
                    formal,
                    causa=causa,
                    cargo=cargo or contrato.cargo or "",
                    elaborado_por=elaborado_por,
                )
            )
        return campos

    @classmethod
    def crear(cls, contrato: Contrato, tipo_liquidacion: str, fecha_corte, **kwargs):
        campos = cls.preparar(contrato, tipo_liquidacion, fecha_corte, **kwargs)
        return cls.crear_desde_campos(contrato, campos)

    @staticmethod
    def crear_desde_campos(contrato: Contrato, campos: dict):
        """Guarda los campos que devolvio `preparar` (asi lo mostrado en pantalla es lo que se guarda)."""
        campos = dict(campos)
        plantilla_uuid = campos.pop("plantilla_uuid", None)
        plantilla = (
            PlantillaLiquidacion.objects.filter(uuid=plantilla_uuid).first()
            if plantilla_uuid
            else None
        )
        return LiquidacionPrestacion.objects.create(
            empleado_id=contrato.empleado_id,
            contrato=contrato,
            estado="PROYECTADO",
            plantilla=plantilla,
            **campos,
        )

    @classmethod
    def generar_lote(
        cls,
        tipo_liquidacion: str,
        fecha_corte,
        *,
        empleados_uuid=None,
        aplicar: bool = False,
        elaborado_por: str = "",
        plantilla_uuid=None,
    ) -> dict:
        """Liquida un concepto a todos los empleados activos con contrato laboral vigente.

        Sin `aplicar` solo simula. Los empleados que no se pueden liquidar (contrato de
        prestacion de servicios, sin nominas, periodo ya liquidado...) quedan como omitidos con
        su motivo; lo demas sigue.
        """
        if tipo_liquidacion not in TIPOS_PARCIALES:
            raise ValidationError(
                {"tipo_liquidacion": "El lote solo aplica a prima, cesantías o vacaciones."}
            )
        corte = _fecha(fecha_corte)
        if corte is None:
            raise ValidationError({"fecha_corte": "Fecha no válida (AAAA-MM-DD)."})

        contratos = (
            Contrato.objects.filter(estado="ACTIVO", empleado__estado="ACTIVO")
            .select_related("empleado")
            .order_by("empleado__primer_apellido", "empleado__primer_nombre")
        )
        if empleados_uuid:
            contratos = contratos.filter(empleado__uuid__in=empleados_uuid)

        filas = []
        for contrato in contratos:
            filas.append(
                cls._una(contrato, tipo_liquidacion, corte, aplicar, elaborado_por, plantilla_uuid)
            )
        creadas = [f for f in filas if f["resultado"] in ("creada", "simulada")]
        return {
            "tipo_liquidacion": tipo_liquidacion,
            "fecha_corte": corte.isoformat(),
            "aplicado": aplicar,
            "total": sum((Decimal(f["valor_total"]) for f in creadas), Decimal("0")),
            "liquidadas": len(creadas),
            "omitidas": len(filas) - len(creadas),
            "detalle": filas,
        }

    @classmethod
    def _una(cls, contrato, tipo, corte, aplicar, elaborado_por, plantilla_uuid=None) -> dict:
        empleado: Empleado = contrato.empleado
        fila = {
            "empleado_uuid": str(empleado.uuid),
            "empleado": f"{empleado.primer_nombre} {empleado.primer_apellido}".strip(),
            "contrato_tipo": contrato.tipo,
        }
        try:
            with transaction.atomic():
                if aplicar:
                    liq = cls.crear(
                        contrato,
                        tipo,
                        corte,
                        elaborado_por=elaborado_por,
                        plantilla_uuid=plantilla_uuid,
                    )
                    fila.update(resultado="creada", uuid=str(liq.uuid), dias=liq.dias_base_calculo)
                    fila["valor_total"] = str(liq.valor_total)
                else:
                    campos = cls.preparar(
                        contrato,
                        tipo,
                        corte,
                        elaborado_por=elaborado_por,
                        plantilla_uuid=plantilla_uuid,
                    )
                    fila.update(resultado="simulada", dias=campos["dias_base_calculo"])
                    fila["valor_total"] = str(campos["valor_total"])
        except ValidationError as exc:
            fila.update(resultado="omitida", motivo=_motivo(exc), valor_total="0", dias=0)
        return fila


def _motivo(exc: ValidationError) -> str:
    detalle = exc.detail
    if isinstance(detalle, dict):
        detalle = next(iter(detalle.values()), "")
    if isinstance(detalle, (list, tuple)):
        detalle = detalle[0] if detalle else ""
    return str(detalle)
