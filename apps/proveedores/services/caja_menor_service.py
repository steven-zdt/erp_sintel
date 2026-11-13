"""
Caja Menor (D-P7, decisiones del usuario 2026-11-13; plan CxP Fase 6).

Reglas decididas:
- El monto del fondo lo fija la empresa al abrirlo (parametro, nunca un valor por defecto en codigo).
- El saldo no utilizado se TRASLADA: el fondo del mes siguiente parte del efectivo contado en el arqueo anterior.
- El OPERADOR (custodio) registra egresos con soporte; un ADMIN distinto los aprueba, repone y arquea. Lo que
  registra un ADMIN nace aprobado (misma politica que D-P2).
- Tope por egreso configurable (vacio = sin tope). Un egreso nunca deja el saldo negativo (sin excepciones).
- Un egreso que paga una obligacion de CxP queda como pago origen CAJA_MENOR en su historial (una sola vez) y SIN
  asiento contable: la regla contable de la caja la define el contador (no se inventa).
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from ..models import (
    CuentasPagar,
    EgresoCajaMenor,
    FondoCajaMenor,
    ReposicionCajaMenor,
)
from .pagos_proveedor_service import PagoProveedorService

CERO = Decimal("0.00")


def _dec(valor, campo: str) -> Decimal:
    try:
        return Decimal(str(valor)).quantize(CERO)
    except Exception:
        raise ValidationError({campo: ["Valor numerico invalido."]}) from None


def _es_admin(usuario) -> bool:
    return getattr(usuario, "rol", None) == "ADMIN"


def _suma(qs) -> Decimal:
    return qs.aggregate(t=Sum("valor"))["t"] or CERO


class CajaMenorService:
    # ------------------------------------------------------------------ lectura
    @staticmethod
    def resumen(fondo: FondoCajaMenor) -> dict:
        aprobados = _suma(fondo.egresos.filter(estado="APROBADO"))
        pendientes = _suma(fondo.egresos.filter(estado="PENDIENTE"))
        repuesto = _suma(fondo.reposiciones.all())
        disponible = fondo.monto_asignado + repuesto - aprobados
        return {
            "monto_asignado": fondo.monto_asignado,
            "saldo_inicial": fondo.saldo_inicial,
            "entrega_inicial": fondo.monto_asignado - fondo.saldo_inicial,
            "egresos_aprobados": aprobados,
            "egresos_pendientes": pendientes,
            "reposiciones": repuesto,
            "por_reponer": aprobados - repuesto,
            "disponible": disponible,
            "disponible_libre": disponible - pendientes,
        }

    # ------------------------------------------------------------------ fondo
    @staticmethod
    @transaction.atomic
    def abrir_fondo(*, usuario, perfil, periodo, monto_asignado, custodio=None, tope_egreso=None):
        """Abre el fondo del mes (ADMIN). `periodo`: cualquier fecha del mes; no puede ser un mes futuro."""
        if not _es_admin(usuario):
            raise PermissionDenied("Solo un ADMIN abre el fondo de Caja Menor.")
        monto = _dec(monto_asignado, "monto_asignado")
        if monto <= CERO:
            raise ValidationError({"monto_asignado": ["El monto del fondo debe ser mayor a cero."]})
        primero = periodo.replace(day=1)
        hoy = timezone.localdate()
        if primero > hoy.replace(day=1):
            raise ValidationError({"periodo": ["No se abre el fondo de un mes futuro."]})
        if FondoCajaMenor.objects.filter(periodo=primero).exists():
            raise ValidationError({"periodo": ["Ya existe el fondo de ese mes."]})
        tope = None
        if tope_egreso not in (None, ""):
            tope = _dec(tope_egreso, "tope_egreso")
            if tope <= CERO:
                raise ValidationError({"tope_egreso": ["El tope debe ser mayor a cero (o vacio)."]})

        anterior = FondoCajaMenor.objects.filter(periodo__lt=primero).order_by("-periodo").first()
        saldo_inicial = CERO
        if anterior is not None:
            if anterior.estado != "CERRADO":
                raise ValidationError(
                    {
                        "periodo": [
                            f"El fondo de {anterior.periodo:%Y-%m} sigue abierto: ciérrelo (arqueo) "
                            "antes de abrir el siguiente."
                        ]
                    }
                )
            saldo_inicial = anterior.efectivo_contado or CERO
        if saldo_inicial > monto:
            raise ValidationError(
                {
                    "monto_asignado": [
                        f"El sobrante del mes anterior ({saldo_inicial}) supera el monto del nuevo fondo: "
                        "ajuste el monto o devuelva el excedente."
                    ]
                }
            )
        custodio = custodio or perfil
        return FondoCajaMenor.objects.create(
            periodo=primero,
            monto_asignado=monto,
            saldo_inicial=saldo_inicial,
            tope_egreso=tope,
            custodio=custodio,
            creado_por=perfil,
        )

    # ------------------------------------------------------------------ egresos
    @classmethod
    @transaction.atomic
    def registrar_egreso(
        cls,
        *,
        usuario,
        perfil,
        fondo_uuid,
        fecha,
        valor,
        beneficiario,
        concepto,
        soporte_tipo,
        soporte_referencia,
        categoria="",
        cuenta_pagar_uuid=None,
    ) -> EgresoCajaMenor:
        fondo = FondoCajaMenor.objects.select_for_update().filter(uuid=fondo_uuid).first()
        if fondo is None:
            raise ValidationError({"fondo_uuid": ["El fondo no existe."]})
        if fondo.estado != "ABIERTO":
            raise ValidationError({"fondo_uuid": ["El fondo esta cerrado."]})
        if not _es_admin(usuario) and fondo.custodio_id != getattr(perfil, "id", None):
            raise PermissionDenied("Solo el custodio del fondo (o un ADMIN) registra egresos.")
        valor = _dec(valor, "valor")
        if valor <= CERO:
            raise ValidationError({"valor": ["El valor del egreso debe ser mayor a cero."]})
        if fecha > timezone.localdate():
            raise ValidationError({"fecha": ["La fecha del egreso no puede ser futura."]})
        if (fecha.year, fecha.month) != (fondo.periodo.year, fondo.periodo.month):
            raise ValidationError({"fecha": ["La fecha debe estar dentro del mes del fondo."]})
        if fondo.tope_egreso is not None and valor > fondo.tope_egreso:
            raise ValidationError(
                {
                    "valor": [
                        f"El egreso supera el tope de Caja Menor ({fondo.tope_egreso}): "
                        "tramitelo como una compra normal."
                    ]
                }
            )
        for campo, texto in (
            ("beneficiario", beneficiario),
            ("concepto", concepto),
            ("soporte_referencia", soporte_referencia),
        ):
            if not (texto or "").strip():
                raise ValidationError({campo: ["Este dato es obligatorio."]})
        if soporte_tipo not in dict(EgresoCajaMenor.SOPORTES):
            raise ValidationError({"soporte_tipo": ["Tipo de soporte no valido."]})

        cuenta = None
        if cuenta_pagar_uuid:
            cuenta = CuentasPagar.objects.select_for_update().filter(uuid=cuenta_pagar_uuid).first()
            if cuenta is None:
                raise ValidationError({"cuenta_pagar_uuid": ["La obligacion no existe."]})
            if cuenta.anulada or valor > cuenta.saldo:
                raise ValidationError(
                    {
                        "cuenta_pagar_uuid": [
                            "La obligacion esta anulada o el egreso supera su saldo."
                        ]
                    }
                )
            if EgresoCajaMenor.objects.filter(cuenta_pagar=cuenta, estado="PENDIENTE").exists():
                raise ValidationError(
                    {
                        "cuenta_pagar_uuid": [
                            "Ya hay un egreso pendiente de aprobacion para esa obligacion."
                        ]
                    }
                )

        libre = cls.resumen(fondo)["disponible_libre"]
        if valor > libre:
            raise ValidationError(
                {"valor": [f"El egreso ({valor}) supera el saldo libre del fondo ({libre})."]}
            )
        egreso = EgresoCajaMenor.objects.create(
            fondo=fondo,
            fecha=fecha,
            valor=valor,
            beneficiario=beneficiario.strip(),
            concepto=concepto.strip(),
            categoria=(categoria or "").strip(),
            soporte_tipo=soporte_tipo,
            soporte_referencia=soporte_referencia.strip(),
            cuenta_pagar=cuenta,
            registrado_por=perfil,
        )
        if _es_admin(usuario):
            cls._aplicar_aprobacion(egreso, aprobador=perfil)
        return egreso

    @classmethod
    def _aplicar_aprobacion(cls, egreso: EgresoCajaMenor, *, aprobador) -> None:
        """Aprueba el egreso y, si paga una obligacion, deja su pago (sin asiento) en el historial de CxP."""
        if egreso.cuenta_pagar_id:
            pagos = PagoProveedorService.registrar_pago(
                aplicaciones=[
                    {"cuenta_pagar_uuid": egreso.cuenta_pagar.uuid, "valor": egreso.valor}
                ],
                fecha=egreso.fecha,
                medio="EFECTIVO",
                referencia=egreso.soporte_referencia,
                observaciones=f"Caja Menor: {egreso.concepto}"[:300],
                origen="CAJA_MENOR",
                perfil=egreso.registrado_por,
                confirmado_por=aprobador,
                contabilizar=False,
            )
            egreso.pago = pagos[0]
        egreso.estado = "APROBADO"
        egreso.resuelto_por = aprobador
        egreso.resuelto_at = timezone.now()
        egreso.save(update_fields=["estado", "resuelto_por", "resuelto_at", "pago", "updated_at"])

    @classmethod
    @transaction.atomic
    def aprobar(cls, *, usuario, perfil, egreso_uuid) -> EgresoCajaMenor:
        if not _es_admin(usuario):
            raise PermissionDenied("Solo un ADMIN aprueba egresos de Caja Menor.")
        egreso = cls._bloquear(egreso_uuid)
        if egreso.estado != "PENDIENTE":
            raise ValidationError({"egreso_uuid": [f"El egreso esta {egreso.estado}."]})
        if egreso.registrado_por_id == perfil.id:
            raise PermissionDenied("No puede aprobar un egreso que usted mismo registro.")
        if egreso.fondo.estado != "ABIERTO":
            raise ValidationError({"egreso_uuid": ["El fondo esta cerrado."]})
        resumen = cls.resumen(egreso.fondo)
        # el propio egreso esta en pendientes: se compara contra el disponible real
        if egreso.valor > resumen["disponible"]:
            raise ValidationError(
                {"valor": [f"El egreso supera el saldo del fondo ({resumen['disponible']})."]}
            )
        cls._aplicar_aprobacion(egreso, aprobador=perfil)
        return egreso

    @classmethod
    @transaction.atomic
    def rechazar(cls, *, usuario, perfil, egreso_uuid, motivo) -> EgresoCajaMenor:
        if not _es_admin(usuario):
            raise PermissionDenied("Solo un ADMIN rechaza egresos de Caja Menor.")
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValidationError({"motivo": ["Indique el motivo del rechazo."]})
        egreso = cls._bloquear(egreso_uuid)
        if egreso.estado != "PENDIENTE":
            raise ValidationError({"egreso_uuid": [f"El egreso esta {egreso.estado}."]})
        egreso.estado = "RECHAZADO"
        egreso.resuelto_por = perfil
        egreso.resuelto_at = timezone.now()
        egreso.motivo = motivo[:300]
        egreso.save(update_fields=["estado", "resuelto_por", "resuelto_at", "motivo", "updated_at"])
        return egreso

    @classmethod
    @transaction.atomic
    def anular(cls, *, usuario, perfil, egreso_uuid, motivo) -> EgresoCajaMenor:
        """Anula un egreso aprobado (ADMIN); si pago una obligacion, reversa ese pago."""
        if not _es_admin(usuario):
            raise PermissionDenied("Solo un ADMIN anula egresos de Caja Menor.")
        motivo = (motivo or "").strip()
        if not motivo:
            raise ValidationError({"motivo": ["Indique el motivo de la anulacion."]})
        egreso = cls._bloquear(egreso_uuid)
        if egreso.estado != "APROBADO":
            raise ValidationError({"egreso_uuid": ["Solo se anula un egreso aprobado."]})
        if egreso.fondo.estado != "ABIERTO":
            raise ValidationError({"egreso_uuid": ["El fondo esta cerrado."]})
        resumen = cls.resumen(egreso.fondo)
        if resumen["egresos_aprobados"] - egreso.valor < resumen["reposiciones"]:
            raise ValidationError(
                {"egreso_uuid": ["Una reposicion ya cubre este egreso: no se puede anular."]}
            )
        if egreso.pago_id:
            PagoProveedorService.reversar_pago(
                pago_uuid=egreso.pago.uuid,
                motivo=f"Egreso de Caja Menor anulado: {motivo}",
                perfil=perfil,
            )
        egreso.estado = "ANULADO"
        egreso.resuelto_por = perfil
        egreso.resuelto_at = timezone.now()
        egreso.motivo = motivo[:300]
        egreso.save(update_fields=["estado", "resuelto_por", "resuelto_at", "motivo", "updated_at"])
        return egreso

    @staticmethod
    def _bloquear(egreso_uuid) -> EgresoCajaMenor:
        # select_for_update no admite select_related sobre FKs nulables (outer join): se bloquea solo la fila.
        egreso = EgresoCajaMenor.objects.select_for_update().filter(uuid=egreso_uuid).first()
        if egreso is None:
            raise ValidationError({"egreso_uuid": ["El egreso no existe."]})
        return egreso

    # ------------------------------------------------------------------ reposicion y cierre
    @classmethod
    @transaction.atomic
    def reponer(
        cls, *, usuario, perfil, fondo_uuid, valor, fecha=None, nota=""
    ) -> ReposicionCajaMenor:
        if not _es_admin(usuario):
            raise PermissionDenied("Solo un ADMIN repone el fondo.")
        fondo = FondoCajaMenor.objects.select_for_update().filter(uuid=fondo_uuid).first()
        if fondo is None or fondo.estado != "ABIERTO":
            raise ValidationError({"fondo_uuid": ["El fondo no existe o esta cerrado."]})
        valor = _dec(valor, "valor")
        if valor <= CERO:
            raise ValidationError({"valor": ["El valor de la reposicion debe ser mayor a cero."]})
        por_reponer = cls.resumen(fondo)["por_reponer"]
        if valor > por_reponer:
            raise ValidationError(
                {
                    "valor": [
                        f"Solo se repone lo ya aprobado y no repuesto ({por_reponer}); no se repone el fondo por rutina."
                    ]
                }
            )
        fecha = fecha or timezone.localdate()
        if fecha > timezone.localdate():
            raise ValidationError({"fecha": ["La fecha de la reposicion no puede ser futura."]})
        return ReposicionCajaMenor.objects.create(
            fondo=fondo, fecha=fecha, valor=valor, nota=(nota or "")[:300], registrado_por=perfil
        )

    @classmethod
    @transaction.atomic
    def cerrar(
        cls, *, usuario, perfil, fondo_uuid, efectivo_contado, explicacion=""
    ) -> FondoCajaMenor:
        """Arqueo de cierre (ADMIN): efectivo contado vs. disponible; toda diferencia exige explicacion."""
        if not _es_admin(usuario):
            raise PermissionDenied("Solo un ADMIN hace el arqueo de cierre.")
        fondo = FondoCajaMenor.objects.select_for_update().filter(uuid=fondo_uuid).first()
        if fondo is None or fondo.estado != "ABIERTO":
            raise ValidationError({"fondo_uuid": ["El fondo no existe o ya esta cerrado."]})
        if fondo.egresos.filter(estado="PENDIENTE").exists():
            raise ValidationError(
                {
                    "fondo_uuid": [
                        "Hay egresos pendientes de aprobacion: resuelvalos antes del cierre."
                    ]
                }
            )
        contado = _dec(efectivo_contado, "efectivo_contado")
        if contado < CERO:
            raise ValidationError(
                {"efectivo_contado": ["El efectivo contado no puede ser negativo."]}
            )
        esperado = cls.resumen(fondo)["disponible"]
        diferencia = contado - esperado
        explicacion = (explicacion or "").strip()
        if diferencia != CERO and not explicacion:
            raise ValidationError(
                {
                    "explicacion": [
                        f"El arqueo tiene una diferencia de {diferencia} (contado {contado} vs. esperado "
                        f"{esperado}): explique el sobrante o faltante."
                    ]
                }
            )
        fondo.efectivo_contado = contado
        fondo.diferencia = diferencia
        fondo.explicacion_diferencia = explicacion[:300]
        fondo.estado = "CERRADO"
        fondo.cerrado_por = perfil
        fondo.cerrado_at = timezone.now()
        fondo.save()
        return fondo
