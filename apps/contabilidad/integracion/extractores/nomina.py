# apps/contabilidad/integracion/extractores/nomina.py
import logging
from datetime import date
from decimal import Decimal

from django.db.models import Q

from apps.contabilidad.models import AsientoContable
from apps.empleados.models import Devengo

from ..dtos import (
    DocumentoOrigen,
    LineaTransaccion,
    TerceroSnapshot,
    TipoTercero,
    TipoTransaccion,
    TransaccionEconomica,
)
from .base import AbstractExtractor, DocumentoEnriquecido, MovimientoResumen, ParaRevision

logger = logging.getLogger(__name__)

# Rediseño de Empleados (2026-10-29, Fase D): la nomina se causa al aprobarse. Un borrador o una
# nomina enviada/devuelta por el Admin aun puede cambiar, asi que no entra al Libro Diario.
# Aprobada = individual (estado_pago) o con su periodo aprobado en lote.
NOMINA_APROBADA = Q(estado_pago__in=("APROBADO", "PAGADO")) | Q(
    periodo__estado__in=("APROBADO", "PAGADO", "CERRADO")
)


class ExtractorNomina(AbstractExtractor):
    """
    Extractor especializado para registros de Nómina (Devengos).

    # WARNING: ARQUITECTURA PULL: Extrae registros de la app empleados.
    # WARNING: ZERO WASTE: Solo extrae registros no anulados y no contabilizados.
    """

    def extraer_pendientes(self) -> list[TransaccionEconomica]:
        """
        Extrae registros de nómina pendientes de contabilizar.
        """
        nomina_contabilizada = set(
            AsientoContable.objects.filter(
                documento_origen_app="empleados",
                documento_origen_modelo="Devengo",
                documento_origen_reversado=False,
            ).values_list("documento_origen_id", flat=True)
        )

        registros = (
            Devengo.objects.filter(NOMINA_APROBADA, anulado=False)
            .exclude(
                id__in=nomina_contabilizada,
            )
            .exclude(liquidaciones__indemnizacion__gt=0)
            .select_related("empleado")
            .prefetch_related("liquidaciones")
            .only(
                "id",
                "fecha_pago",
                "periodo_mes",
                "salario_base",
                "auxilio_transporte",
                "valor_horas_extras",
                "prima_servicios",
                "otros_devengos",
                "salud_empleado",
                "pension_empleado",
                "prestamos",
                "descuentos_operativos",
                "neto_pagar",
                "empleado__numero_documento",
                "empleado__primer_nombre",
                "empleado__primer_apellido",
            )
        )

        return [self._mapear_a_dto(r) for r in registros]

    def revision_manual(self) -> list[ParaRevision]:
        """Nominas con una liquidacion que trae indemnizacion: el PUC del ERP no tiene cuenta definida para
        ella y no se inventa (decision del usuario). El contador define la regla y se contabiliza."""
        con_indemnizacion = (
            Devengo.objects.filter(
                NOMINA_APROBADA, anulado=False, liquidaciones__indemnizacion__gt=0
            )
            .exclude(
                id__in=AsientoContable.objects.filter(
                    documento_origen_app="empleados",
                    documento_origen_modelo="Devengo",
                    documento_origen_reversado=False,
                ).values("documento_origen_id")
            )
            .select_related("empleado")
            .distinct()
        )
        return [
            ParaRevision(
                f"Nómina {d.periodo_mes}-{d.id} {d.empleado.nombre_completo}",
                d.fecha_pago,
                "incluye una liquidación con indemnización, que no tiene cuenta contable definida",
            )
            for d in con_indemnizacion
        ]

    @staticmethod
    def _de_liquidaciones(nomina: Devengo) -> dict:
        """Suma lo que traen las liquidaciones enlazadas, por concepto contable."""
        suma = {
            k: Decimal("0")
            for k in (
                "cesantias",
                "intereses",
                "vacaciones",
                "salario",
                "auxilio",
                "extras",
                "salud",
                "pension",
                "prestamos",
            )
        }
        for liq in nomina.liquidaciones.all():
            auxilio = Decimal(str((liq.desglose_conceptos or {}).get("auxilio_pendiente", "0")))
            suma["cesantias"] += liq.valor_cesantias or 0
            suma["intereses"] += liq.valor_intereses_cesantias or 0
            suma["vacaciones"] += liq.valor_vacaciones or 0
            suma["salario"] += (liq.salario_pendiente or 0) - auxilio
            suma["auxilio"] += auxilio
            suma["extras"] += liq.horas_extras_pendientes or 0
            suma["salud"] += liq.deduccion_salud or 0
            suma["pension"] += liq.deduccion_pension or 0
            suma["prestamos"] += liq.otras_deducciones or 0
        return suma

    def _mapear_a_dto(self, nomina: Devengo) -> TransaccionEconomica:
        """
        Mapea un registro de Devengo al DTO unificado.
        """
        liq = self._de_liquidaciones(nomina)
        tercero = TerceroSnapshot(
            tipo=TipoTercero.EMPLEADO,
            id_origen=nomina.empleado_id,
            nit=nomina.empleado.numero_documento,
            razon_social=f"{nomina.empleado.primer_nombre} {nomina.empleado.primer_apellido}",
        )

        lineas = []

        # 1. Devengos (DEBE - Gasto)
        sueldos = nomina.salario_base + liq["salario"]
        if sueldos > 0:
            lineas.append(LineaTransaccion(concepto="NOMINA_SUELDOS", monto=sueldos, lado="DEBE"))

        auxilio = nomina.auxilio_transporte + liq["auxilio"]
        if auxilio > 0:
            lineas.append(
                LineaTransaccion(concepto="NOMINA_AUXILIO_TRANSPORTE", monto=auxilio, lado="DEBE")
            )

        # El neto a pagar incluye las horas extras y recargos: sin esta linea el asiento no cuadraba.
        extras = nomina.valor_horas_extras + liq["extras"]
        if extras > 0:
            lineas.append(
                LineaTransaccion(concepto="NOMINA_HORAS_EXTRAS", monto=extras, lado="DEBE")
            )

        # Cesantias, intereses y vacaciones de las liquidaciones que se pagan con la nomina.
        for clave, concepto in (
            ("cesantias", "NOMINA_CESANTIAS"),
            ("intereses", "NOMINA_INTERESES_CESANTIAS"),
            ("vacaciones", "NOMINA_VACACIONES"),
        ):
            if liq[clave] > 0:
                lineas.append(LineaTransaccion(concepto=concepto, monto=liq[clave], lado="DEBE"))

        # Prima de servicios que se paga con la nomina (misma cuenta que «Prima liquidada»).
        if nomina.prima_servicios > 0:
            lineas.append(
                LineaTransaccion(
                    concepto="NOMINA_PRIMA_SERVICIOS", monto=nomina.prima_servicios, lado="DEBE"
                )
            )

        if nomina.otros_devengos > 0:
            lineas.append(
                LineaTransaccion(
                    concepto="NOMINA_OTROS_DEVENGOS", monto=nomina.otros_devengos, lado="DEBE"
                )
            )

        # 2. Deducciones (HABER - Pasivo/Activo)
        salud = nomina.salud_empleado + liq["salud"]
        if salud > 0:
            lineas.append(
                LineaTransaccion(concepto="NOMINA_APORTE_SALUD", monto=salud, lado="HABER")
            )

        pension = nomina.pension_empleado + liq["pension"]
        if pension > 0:
            lineas.append(
                LineaTransaccion(concepto="NOMINA_APORTE_PENSION", monto=pension, lado="HABER")
            )

        prestamos = nomina.prestamos + liq["prestamos"]
        if prestamos > 0:
            # Los préstamos suelen ser una CXC (Activo) que disminuye
            lineas.append(
                LineaTransaccion(concepto="NOMINA_PRESTAMOS", monto=prestamos, lado="HABER")
            )

        if nomina.descuentos_operativos > 0:
            lineas.append(
                LineaTransaccion(
                    concepto="NOMINA_DESCUENTOS", monto=nomina.descuentos_operativos, lado="HABER"
                )
            )

        # 3. Neto a Pagar (HABER - Pasivo) — ReglaContable resuelve cuenta via tipo NOMINA_PAGO
        lineas.append(
            LineaTransaccion(
                concepto="PASIVO_NOMINA_POR_PAGAR",
                monto=nomina.neto_pagar,
                lado="HABER",
            )
        )

        return TransaccionEconomica(
            tipo=TipoTransaccion.NOMINA_PAGO,
            fecha=nomina.fecha_pago,
            descripcion=f"Nómina Periodo {nomina.periodo_mes}",
            tercero=tercero,
            lineas=lineas,
            documento_origen=DocumentoOrigen(
                app_label="empleados",
                modelo="Devengo",
                id=nomina.id,
                numero=f"{nomina.periodo_mes}-{nomina.id}",
            ),
        )

    def get_documentos_enriquecidos(
        self, fecha_inicio: date, fecha_fin: date
    ) -> list[DocumentoEnriquecido]:
        # 1. Obtener devengos del periodo (anulado=False para el Libro Diario activo)
        registros = (
            Devengo.objects.filter(anulado=False, fecha_pago__range=(fecha_inicio, fecha_fin))
            .select_related("empleado")
            .only(
                "id",
                "uuid",
                "fecha_pago",
                "periodo_mes",
                "salario_base",
                "auxilio_transporte",
                "valor_horas_extras",
                "prima_servicios",
                "otros_devengos",
                "salud_empleado",
                "pension_empleado",
                "prestamos",
                "descuentos_operativos",
                "neto_pagar",
                "empleado__numero_documento",
                "empleado__primer_nombre",
                "empleado__primer_apellido",
            )
            .order_by("fecha_pago", "id")
        )

        # 2. Mapear asientos
        asientos = {
            (a.documento_origen_modelo, a.documento_origen_id): a
            for a in AsientoContable.objects.filter(
                documento_origen_app="empleados",
                documento_origen_modelo="Devengo",
                documento_origen_id__in=[r.id for r in registros],
            ).prefetch_related("movimientos", "movimientos__cuenta")
        }

        res = []
        for r in registros:
            asiento = asientos.get(("Devengo", r.id))

            cuentas_asignadas = []

            dto = DocumentoEnriquecido(
                app_label="empleados",
                app_display="Nómina",
                modelo="Devengo",
                documento_id=r.id,
                numero=f"NOM-{r.periodo_mes}-{r.id}",
                fecha=r.fecha_pago,
                tipo_comprobante="CN",  # Nómina
                tipo_comprobante_display="Comprobante de Nómina",
                tercero_nit=r.empleado.numero_documento,
                tercero_nombre=f"{r.empleado.primer_nombre} {r.empleado.primer_apellido}",
                subtotal=r.neto_pagar,
                impuestos=Decimal("0"),
                total=r.neto_pagar,
                cuentas_asignadas=cuentas_asignadas,
            )

            if asiento:
                dto.estado_contable = "CONTABILIZADO"
                dto.asiento_uuid = str(asiento.uuid)
                dto.asiento_numero = asiento.numero
                dto.movimientos = [
                    # WARNING: BUGFIX: Contabilizador solo llena cuenta_codigo (string),
                    # nunca el FK legacy `cuenta` -- leer solo m.cuenta.codigo mostraba
                    # SIN_CUENTA para todo movimiento real.
                    MovimientoResumen(
                        cuenta_codigo=m.cuenta_codigo
                        or (m.cuenta.codigo if m.cuenta else "SIN_CUENTA"),
                        cuenta_nombre=(
                            m.cuenta.nombre if m.cuenta else (m.descripcion or "Sin Cuenta")
                        ),
                        debe=m.debe,
                        haber=m.haber,
                    )
                    for m in asiento.movimientos.all()
                ]
                dto.cuadra = asiento.total_debe == asiento.total_haber

            res.append(dto)

        return res
