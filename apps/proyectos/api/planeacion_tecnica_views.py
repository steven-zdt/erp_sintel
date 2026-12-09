"""Endpoints de la Fase 2 (visita tecnica y preinstalacion). Solo transporte: las reglas viven en
`services/planeacion_tecnica_service.py`. Escritura solo ADMIN (la hereda el ViewSet)."""

import uuid as uuid_lib

from django.http import FileResponse, HttpResponse
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from apps.perfil.services.crud_service import PerfilCRUDService

from ..services.planeacion_tecnica_service import (
    ActaService,
    DiferenciaService,
    DisenoService,
    PendienteService,
    PlaneacionTecnicaService,
    RecursoService,
    VisitaService,
)

_UUID = r"(?P<{}>[0-9a-fA-F-]{{36}})"


def _datos(request) -> dict:
    return dict(request.data.items()) if hasattr(request.data, "items") else {}


def _valida_uuid(valor):
    try:
        return uuid_lib.UUID(str(valor))
    except ValueError:
        raise NotFound("Recurso no encontrado.") from None


class PlaneacionTecnicaMixin:
    def _resumen(self, proyecto, codigo=status.HTTP_200_OK):
        return Response(PlaneacionTecnicaService.resumen(proyecto), status=codigo)

    def _usuario(self, request):
        return PerfilCRUDService.perfil_de(request.user)

    @action(detail=True, methods=["get"], url_path="planeacion-tecnica")
    def planeacion_tecnica(self, request, uuid=None):
        """GET: todo el tablero de la Fase 2 (visitas, recursos, diferencias, pendientes, acta)."""
        return self._resumen(self.get_object())

    # ---- visitas
    @action(detail=True, methods=["post"], url_path="visitas")
    def visita_crear(self, request, uuid=None):
        proyecto = self.get_object()
        VisitaService.guardar(proyecto, _datos(request))
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    def _visita(self, proyecto, vuuid):
        v = proyecto.visitas_tecnicas.filter(uuid=_valida_uuid(vuuid)).first()
        if v is None:
            raise NotFound("Visita no encontrada.")
        return v

    @action(detail=True, methods=["patch"], url_path=_UUID.format("vuuid").join(["visitas/", ""]))
    def visita_editar(self, request, uuid=None, vuuid=None):
        proyecto = self.get_object()
        VisitaService.guardar(proyecto, _datos(request), self._visita(proyecto, vuuid))
        return self._resumen(proyecto)

    @action(
        detail=True,
        methods=["post"],
        url_path=_UUID.format("vuuid").join(["visitas/", "/realizar"]),
    )
    def visita_realizar(self, request, uuid=None, vuuid=None):
        proyecto = self.get_object()
        VisitaService.marcar_realizada(proyecto, self._visita(proyecto, vuuid))
        return self._resumen(proyecto)

    @action(
        detail=True,
        methods=["post"],
        url_path=_UUID.format("vuuid").join(["visitas/", "/adjuntos"]),
    )
    def visita_adjuntar(self, request, uuid=None, vuuid=None):
        proyecto = self.get_object()
        archivo = request.FILES.get("archivo")
        if archivo is None:
            raise ValidationError({"archivo": "Seleccione un archivo."})
        VisitaService.agregar_adjunto(
            proyecto,
            self._visita(proyecto, vuuid),
            archivo,
            zona=request.data.get("zona", ""),
            descripcion=request.data.get("descripcion", ""),
        )
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    def _adjunto(self, proyecto, vuuid, auuid):
        a = self._visita(proyecto, vuuid).adjuntos.filter(uuid=_valida_uuid(auuid)).first()
        if a is None:
            raise NotFound("Adjunto no encontrado.")
        return a

    @action(
        detail=True,
        methods=["delete", "get"],
        url_path=_UUID.format("vuuid").join(["visitas/", "/adjuntos/"]) + _UUID.format("auuid"),
    )
    def visita_adjunto(self, request, uuid=None, vuuid=None, auuid=None):
        """DELETE quita el adjunto; GET lo descarga (almacenamiento privado, solo autenticado)."""
        proyecto = self.get_object()
        adjunto = self._adjunto(proyecto, vuuid, auuid)
        if request.method == "DELETE":
            VisitaService.quitar_adjunto(proyecto, adjunto)
            return self._resumen(proyecto)
        return FileResponse(adjunto.archivo.open("rb"), filename=adjunto.nombre or "adjunto")

    # ---- diseno: zonas, puntos y planos/fotos por zona
    def _zona(self, proyecto, zuuid):
        z = proyecto.zonas_instalacion.filter(uuid=_valida_uuid(zuuid)).first()
        if z is None:
            raise NotFound("Zona no encontrada.")
        return z

    @action(detail=True, methods=["post"], url_path="zonas")
    def zona_crear(self, request, uuid=None):
        proyecto = self.get_object()
        DisenoService.guardar_zona(proyecto, _datos(request))
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=_UUID.format("zuuid").join(["zonas/", ""]),
    )
    def zona_detalle(self, request, uuid=None, zuuid=None):
        proyecto = self.get_object()
        zona = self._zona(proyecto, zuuid)
        if request.method == "DELETE":
            DisenoService.eliminar_zona(proyecto, zona)
        else:
            DisenoService.guardar_zona(proyecto, _datos(request), zona)
        return self._resumen(proyecto)

    @action(
        detail=True,
        methods=["post"],
        url_path=_UUID.format("zuuid").join(["zonas/", "/puntos"]),
    )
    def punto_crear(self, request, uuid=None, zuuid=None):
        proyecto = self.get_object()
        DisenoService.guardar_punto(proyecto, self._zona(proyecto, zuuid), _datos(request))
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=_UUID.format("zuuid").join(["zonas/", "/puntos/"]) + _UUID.format("puuid"),
    )
    def punto_detalle(self, request, uuid=None, zuuid=None, puuid=None):
        proyecto = self.get_object()
        zona = self._zona(proyecto, zuuid)
        punto = zona.puntos.filter(uuid=_valida_uuid(puuid)).first()
        if punto is None:
            raise NotFound("Punto no encontrado.")
        if request.method == "DELETE":
            DisenoService.eliminar_punto(proyecto, punto)
        else:
            DisenoService.guardar_punto(proyecto, zona, _datos(request), punto)
        return self._resumen(proyecto)

    @action(
        detail=True,
        methods=["post"],
        url_path=_UUID.format("zuuid").join(["zonas/", "/adjuntos"]),
    )
    def zona_adjuntar(self, request, uuid=None, zuuid=None):
        proyecto = self.get_object()
        archivo = request.FILES.get("archivo")
        if archivo is None:
            raise ValidationError({"archivo": "Seleccione un archivo."})
        DisenoService.agregar_adjunto(
            proyecto, self._zona(proyecto, zuuid), archivo, request.data.get("descripcion", "")
        )
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    @action(
        detail=True,
        methods=["delete", "get"],
        url_path=_UUID.format("zuuid").join(["zonas/", "/adjuntos/"]) + _UUID.format("auuid"),
    )
    def zona_adjunto(self, request, uuid=None, zuuid=None, auuid=None):
        """DELETE quita el plano/foto; GET lo descarga (almacenamiento privado)."""
        proyecto = self.get_object()
        adjunto = self._zona(proyecto, zuuid).adjuntos.filter(uuid=_valida_uuid(auuid)).first()
        if adjunto is None:
            raise NotFound("Adjunto no encontrado.")
        if request.method == "DELETE":
            DisenoService.quitar_adjunto(proyecto, adjunto)
            return self._resumen(proyecto)
        return FileResponse(adjunto.archivo.open("rb"), filename=adjunto.nombre or "adjunto")

    # ---- recursos
    @action(detail=True, methods=["post"], url_path="recursos")
    def recurso_crear(self, request, uuid=None):
        proyecto = self.get_object()
        RecursoService.crear(proyecto, _datos(request))
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=_UUID.format("ruuid").join(["recursos/", ""]),
    )
    def recurso_detalle(self, request, uuid=None, ruuid=None):
        proyecto = self.get_object()
        recurso = proyecto.recursos_planeados.filter(uuid=_valida_uuid(ruuid)).first()
        if recurso is None:
            raise NotFound("Recurso no encontrado.")
        if request.method == "DELETE":
            RecursoService.eliminar(proyecto, recurso)
        else:
            RecursoService.actualizar(proyecto, recurso, _datos(request))
        return self._resumen(proyecto)

    # ---- diferencias
    @action(
        detail=True,
        methods=["post"],
        url_path=_UUID.format("duuid").join(["diferencias/", "/decidir"]),
    )
    def diferencia_decidir(self, request, uuid=None, duuid=None):
        proyecto = self.get_object()
        d = _datos(request)
        DiferenciaService.decidir(
            proyecto, _valida_uuid(duuid), d.get("estado"), d.get("motivo"), self._usuario(request)
        )
        return self._resumen(proyecto)

    # ---- pendientes
    @action(detail=True, methods=["post"], url_path="pendientes")
    def pendiente_crear(self, request, uuid=None):
        proyecto = self.get_object()
        PendienteService.crear(proyecto, _datos(request))
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=_UUID.format("puuid").join(["pendientes/", ""]),
    )
    def pendiente_detalle(self, request, uuid=None, puuid=None):
        proyecto = self.get_object()
        p = proyecto.pendientes_planeacion.filter(uuid=_valida_uuid(puuid)).first()
        if p is None:
            raise NotFound("Pendiente no encontrado.")
        if request.method == "DELETE":
            PendienteService.eliminar(proyecto, p)
        else:
            PendienteService.actualizar(proyecto, p, _datos(request))
        return self._resumen(proyecto)

    # ---- acta
    @action(detail=True, methods=["post"], url_path="acta/generar")
    def acta_generar(self, request, uuid=None):
        proyecto = self.get_object()
        ActaService.generar(proyecto, self._usuario(request))
        return self._resumen(proyecto, status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="acta/aprobar")
    def acta_aprobar(self, request, uuid=None):
        proyecto = self.get_object()
        ActaService.aprobar(proyecto, self._usuario(request))
        return self._resumen(proyecto)

    @action(detail=True, methods=["get"], url_path="acta/pdf")
    def acta_pdf(self, request, uuid=None):
        """GET: PDF de la version vigente (aprobada) o, si no hay, del borrador mas reciente."""
        proyecto = self.get_object()
        acta = ActaService.vigente(proyecto) or proyecto.actas_preinstalacion.first()
        if acta is None:
            raise NotFound("Aun no hay acta de preinstalacion.")
        if acta.pdf:
            return FileResponse(
                acta.pdf.open("rb"), filename=f"acta_preinstalacion_v{acta.version}.pdf"
            )
        contenido = ActaService.pdf_bytes(acta)
        if not contenido:
            raise ValidationError({"detail": "No se pudo generar el PDF del acta."})
        respuesta = HttpResponse(contenido, content_type="application/pdf")
        respuesta["Content-Disposition"] = (
            f'inline; filename="acta_preinstalacion_v{acta.version}.pdf"'
        )
        return respuesta
