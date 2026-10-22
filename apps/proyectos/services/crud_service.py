"""
CRUD Service para Proyectos v3.5 - Persistence Layer

WARNING: SINTEL v3.5: Capa de Persistencia Pura
- Atomicidad: Uso de @transaction.atomic en todas las operaciones
- Aislamiento: Sin logica de negocio compleja, solo persistencia
"""

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError


@transaction.atomic
def save_proyecto(proyecto, update_fields=None):
    """
    Guarda una instancia de Proyecto.
    Captura errores de integridad (como duplicados de codigo) para evitar 500.
    """
    try:
        proyecto.save(update_fields=update_fields)
    except IntegrityError as e:
        # Si es un error de unicidad del codigo, lanzar error de validacion descriptivo
        if "uniq_proyecto_codigo" in str(e):
            raise ValidationError(
                {"codigo": f'El codigo "{proyecto.codigo}" ya esta en uso para otro proyecto.'}
            ) from e
        # Otros errores de integridad
        raise ValidationError(
            {"detail": f"Error de integridad al guardar el proyecto: {str(e)}"}
        ) from e

    return proyecto


@transaction.atomic
def delete_proyecto(proyecto):
    """
    Elimina una instancia de Proyecto. Si tenia una aprobacion de Inicio
    PENDIENTE, se cancela primero (nunca queda huerfana en el Centro).
    """

    from apps.approvals.services.business_service import ApprovalBusinessService

    # P-03: solo se borra un proyecto que no arranco (BORRADOR) y sin documentos que dependan de
    # el. Una vez iniciado se conserva su historial (se cierra, no se borra); y borrarlo con OCs,
    # requisiciones, ventas o gastos soltaba esos vinculos (SET_NULL / uuid blando) sin avisar.
    if proyecto.fase_actual != "BORRADOR":
        raise ValidationError(
            {
                "detail": f"Solo se elimina un proyecto en BORRADOR (actual: {proyecto.fase_actual}); "
                "un proyecto iniciado se cierra, no se borra."
            }
        )
    from apps.gastos.models import DocumentoSoporte

    vinculados = []
    if proyecto.ordenes_compra.exists():
        vinculados.append("ordenes de compra")
    if proyecto.requisiciones_compra.exists():
        vinculados.append("requisiciones")
    if proyecto.ventas.exists():
        vinculados.append("ventas")
    if DocumentoSoporte.objects.filter(proyecto_uuid=proyecto.uuid).exists():
        vinculados.append("gastos")
    if vinculados:
        raise ValidationError(
            {
                "detail": "No se puede eliminar el proyecto: tiene "
                + ", ".join(vinculados)
                + " vinculados."
            }
        )

    ApprovalBusinessService.cancelar_pendientes_de_documento(
        proyecto.uuid, "Cancelada automaticamente: el proyecto fue eliminado."
    )
    proyecto.delete()
    return True


@transaction.atomic
def save_asignacion(asignacion):
    """
    Guarda una asignacion de personal.
    """
    asignacion.save()
    return asignacion


@transaction.atomic
def delete_asignacion(asignacion):
    """
    Elimina una asignacion.
    """
    asignacion.delete()
    return True


@transaction.atomic
def save_pedido(pedido):
    """
    Guarda un pedido de proyecto.
    """
    pedido.save()
    return pedido


@transaction.atomic
def delete_pedido(pedido):
    """
    Elimina un pedido.
    """
    pedido.delete()
    return True


@transaction.atomic
def save_tarea_corta(tarea_corta):
    """
    Guarda una instancia de TareaCorta.
    """
    tarea_corta.save()
    return tarea_corta


@transaction.atomic
def delete_tarea_corta(tarea_corta):
    """
    Elimina una instancia de TareaCorta.
    """
    tarea_corta.delete()
    return True
