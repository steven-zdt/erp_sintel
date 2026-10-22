"""
Lote 5 (decisiones recomendadas) en Proyectos:

- P-02: una tarea COMPLETADA/CANCELADA no se edita ni se elimina hasta reabrirla.
- P-03/P-08: un proyecto solo se elimina en BORRADOR y sin documentos vinculados.
- P-07: eliminar un proyecto cancela sus solicitudes PENDIENTES (las resueltas quedan como historial).
"""

import datetime as dt

import pytest
from rest_framework.exceptions import ValidationError

from apps.proyectos.models import Proyecto, TareaCorta, TareaDiariaProyecto
from apps.proyectos.services.business_service import TareasCortasBusinessService
from apps.proyectos.services.crud_service import delete_proyecto
from apps.proyectos.services.tareas_service import TareasDiariasBusinessService

HOY = dt.date.today()


def _proyecto(**extra):
    datos = {
        "nombre": "L5 Proyecto",
        "tipo_servicio": "INSTALACION",
        "valor_contrato_proyectado": 1000,
        "fecha_inicio": HOY,
        "fecha_fin_estimada": HOY + dt.timedelta(days=30),
    }
    datos.update(extra)
    return Proyecto.objects.create(**datos)


@pytest.mark.django_db
class TestTareasCerradas:
    @pytest.mark.parametrize("estado", ["COMPLETADA", "CANCELADA"])
    def test_tarea_corta_cerrada_no_se_toca(self, estado):
        tarea = TareaCorta.objects.create(
            titulo="t", fecha_inicio=HOY, fecha_fin=HOY, estado=estado, prioridad="NORMAL"
        )
        with pytest.raises(ValidationError):
            TareasCortasBusinessService.actualizar_tarea_corta(tarea, {"titulo": "otro"})
        with pytest.raises(ValidationError):
            TareasCortasBusinessService.eliminar_tarea_corta(tarea)
        # reabierta si se puede editar
        TareasCortasBusinessService.cambiar_estado_tarea_corta(tarea, "EN_PROCESO")
        TareasCortasBusinessService.actualizar_tarea_corta(tarea, {"titulo": "otro"})
        tarea.refresh_from_db()
        assert tarea.titulo == "otro"

    def test_tarea_diaria_cerrada_no_se_toca(self):
        proyecto = _proyecto(fase_actual="EJECUCION")
        tarea = TareaDiariaProyecto.objects.create(
            proyecto=proyecto,
            titulo="t",
            fecha_inicio=HOY,
            fecha_fin=HOY,
            estado="COMPLETADA",
        )
        with pytest.raises(ValidationError):
            TareasDiariasBusinessService.actualizar_tarea(tarea, {"titulo": "otro"})
        with pytest.raises(ValidationError):
            TareasDiariasBusinessService.eliminar_tarea(tarea)
        TareasDiariasBusinessService.cambiar_estado_tarea(tarea, "EN_PROCESO")
        TareasDiariasBusinessService.actualizar_tarea(tarea, {"titulo": "otro"})
        tarea.refresh_from_db()
        assert tarea.titulo == "otro"


@pytest.mark.django_db
class TestBorrarProyecto:
    def test_borrador_sin_documentos_se_elimina(self):
        proyecto = _proyecto()
        assert delete_proyecto(proyecto) is True
        assert not Proyecto.objects.filter(pk=proyecto.pk).exists()

    @pytest.mark.parametrize("fase", ["INICIO", "PLANEACION", "EJECUCION", "CIERRE"])
    def test_proyecto_iniciado_no_se_elimina(self, fase):
        proyecto = _proyecto(fase_actual=fase)
        with pytest.raises(ValidationError):
            delete_proyecto(proyecto)
        assert Proyecto.objects.filter(pk=proyecto.pk).exists()

    def test_con_gastos_vinculados_no_se_elimina(self):
        from apps.gastos.models import DocumentoSoporte, ResolucionDIAN
        from apps.proveedores.models import Proveedor

        proyecto = _proyecto()
        resolucion = ResolucionDIAN.objects.create(
            numero_resolucion="L5-P3",
            prefijo="L5",
            rango_desde=1,
            rango_hasta=10,
            fecha_resolucion=HOY,
            fecha_inicio=HOY,
            fecha_fin=HOY + dt.timedelta(days=300),
            vigente=True,
        )
        proveedor = Proveedor.objects.create(
            razon_social="P", numero_documento="900777111", tipo_documento="NIT"
        )
        DocumentoSoporte.objects.create(
            resolucion_dian=resolucion,
            proveedor=proveedor,
            fecha=HOY,
            subtotal=10,
            total=10,
            consecutivo=1,
            proyecto_uuid=proyecto.uuid,
        )
        with pytest.raises(ValidationError) as exc:
            delete_proyecto(proyecto)
        assert "gastos" in str(exc.value.detail)
        assert Proyecto.objects.filter(pk=proyecto.pk).exists()
