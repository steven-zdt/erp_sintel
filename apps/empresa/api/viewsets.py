"""
ViewSets de la app empresa.

- EmpresaViewSet: singleton. Lectura para autenticados, escritura solo ADMIN.
  `mi-empresa/` (GET/PATCH) es el endpoint que usa la UI (antes
  /api/v1/core/empresa/ en crm_sintel).
- SedeViewSet / AreaViewSet: CRUD por UUID; escritura solo ADMIN.
- MailInboxConfigViewSet: buzones de correo (Fase 6); escritura ADMIN + HTTPS.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.http import HttpResponse
from django.template.loader import render_to_string
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import permissions, status, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action, api_view, authentication_classes, permission_classes
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication

from apps.core.api.base import BaseModelViewSet
from apps.core.api.permissions import (
    IsAdminOrReadOnly,
    IsOperadorOrAdmin,
    RequiresHTTPSForWrites,
)
from apps.core.rut_archivos import vincular as vincular_rut
from apps.empresa.api.serializers import (
    AreaDetailSerializer,
    AreaListSerializer,
    AreaUpsertSerializer,
    BorradorF350ParamsSerializer,
    BorradorF2593ParamsSerializer,
    DesdeRutEmpresaSerializer,
    EmpresaDetailSerializer,
    EmpresaHeaderSerializer,
    EmpresaListSerializer,
    EmpresaUpsertSerializer,
    LiquidacionPeriodoParamsSerializer,
    MailInboxConfigDetailSerializer,
    MailInboxConfigListSerializer,
    MailInboxConfigTestConnectionSerializer,
    MailInboxConfigUpsertSerializer,
    SedeDetailSerializer,
    SedeListSerializer,
    SedeUpsertSerializer,
)
from apps.empresa.choices.regimen import get_regimen_choices
from apps.empresa.choices.responsabilidad_rut import get_responsabilidad_rut_choices
from apps.empresa.choices.segmento_dian import get_segmento_dian_choices
from apps.empresa.models import Area, Empresa, MailInboxConfig, Sede
from apps.empresa.services import sincronizacion
from apps.empresa.services.borradores_dian import (
    borrador_f350,
    borrador_f2593,
    liquidacion_alineada,
)
from apps.empresa.services.business_service import (
    AreaService,
    EmpresaExistenteError,
    EmpresaService,
    MailInboxConfigService,
    SedeService,
)
from apps.empresa.services.liquidacion_dian import como_json
from apps.empresa.services.obligaciones_dian import obligaciones_dian
from apps.empresa.services.selectors import (
    DETAIL_FIELDS,
    MAILINBOX_DETAIL_FIELDS,
    AreaSelector,
    EmpresaSelector,
    MailInboxConfigSelector,
    SedeSelector,
)

log = logging.getLogger("empresa.api")


class EmpresaViewSet(viewsets.ModelViewSet):
    """
    Empresa singleton (lookup por id: el modelo no tiene uuid).

    POST responde 409 si ya existe; PUT/PATCH crean la empresa si aun no existe.
    """

    authentication_classes = [JWTAuthentication, SessionAuthentication]
    permission_classes = [IsAdminOrReadOnly]
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]

    def get_serializer_class(self):
        if self.action == "list":
            return EmpresaListSerializer
        if self.action in ("retrieve", "mi_empresa") and self.request.method == "GET":
            return EmpresaDetailSerializer
        return EmpresaUpsertSerializer

    def get_queryset(self):
        if self.action == "list":
            return EmpresaSelector.get_list(search=self.request.query_params.get("search"))
        return Empresa.objects.only(*DETAIL_FIELDS)

    def list(self, request: Request, *args, **kwargs) -> Response:
        queryset = self.filter_queryset(self.get_queryset())
        activa = request.query_params.get("activa")
        if activa is not None:
            queryset = queryset.filter(activa=str(activa).lower() in ("1", "true", "yes"))
        ciudad = request.query_params.get("ciudad")
        if ciudad:
            queryset = queryset.filter(ciudad__iexact=ciudad)

        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        data = self.get_serializer(queryset, many=True).data
        return Response({"count": len(data), "results": data, "next": None, "previous": None})

    def _detail(self, empresa, status_code=status.HTTP_200_OK, sincronizacion=None) -> Response:
        datos = EmpresaDetailSerializer(empresa, context=self.get_serializer_context()).data
        if sincronizacion is not None:
            datos = {**datos, "sincronizacion": sincronizacion}
        return Response(datos, status=status_code)

    @staticmethod
    def _lanzar_sincronizacion(request) -> dict:
        estado = sincronizacion.iniciar(request.user.pk)
        transaction.on_commit(lambda: sincronizacion.lanzar(estado["id"]))
        return estado

    @extend_schema(responses={200: OpenApiTypes.OBJECT, 204: None})
    @action(
        detail=False, methods=["get"], url_path="obligaciones-dian", url_name="obligaciones-dian"
    )
    def obligaciones_dian(self, request: Request) -> Response:
        """
        GET /empresas/obligaciones-dian/ -- formularios e impuestos que la empresa debe declarar ante la DIAN segun
        las responsabilidades de su RUT (sin IVA), con el periodo a declarar y el estado de la contabilidad.
        204 si no hay empresa.
        """
        empresa = Empresa.get_solo()
        if not empresa:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(obligaciones_dian(empresa))

    @extend_schema(
        parameters=[
            OpenApiParameter("fecha_inicio", str, description="Inicio del periodo (YYYY-MM-DD)."),
            OpenApiParameter("fecha_fin", str, description="Fin del periodo (YYYY-MM-DD)."),
            OpenApiParameter(
                "tarifa_simple",
                float,
                required=False,
                description="Tarifa del Simple en % (la define el contador); sin ella no se calcula el anticipo.",
            ),
        ],
        responses=OpenApiTypes.OBJECT,
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="liquidacion-periodo",
        url_name="liquidacion-periodo",
        permission_classes=[IsOperadorOrAdmin],
    )
    def liquidacion_periodo(self, request: Request) -> Response:
        """
        GET /empresas/liquidacion-periodo/?fecha_inicio=&fecha_fin=&tarifa_simple= -- liquidacion preliminar del
        periodo con las facturas de venta y de compra: IVA, retenciones y anticipo del Simple. Solo prepara
        valores para digitar en el portal; no presenta nada. ADMIN y OPERADOR.
        """
        params = LiquidacionPeriodoParamsSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        d = dict(params.validated_data)
        return Response(
            como_json(
                liquidacion_alineada(
                    d.pop("fecha_inicio"), d.pop("fecha_fin"), d.pop("tarifa_simple", None), **d
                )
            )
        )

    @extend_schema(parameters=[BorradorF2593ParamsSerializer], responses=OpenApiTypes.OBJECT)
    @action(
        detail=False,
        methods=["get"],
        url_path="borrador-f2593",
        url_name="borrador-f2593",
        permission_classes=[IsOperadorOrAdmin],
    )
    def borrador_f2593(self, request: Request) -> Response:
        """
        GET /empresas/borrador-f2593/?anio=&bimestre=&tarifa_simple=[&tarifa_ica_por_mil=...] -- borrador del F-2593
        (anticipo Simple + IVA bimestral + ICA) casilla por casilla para digitar en MUISCA. No presenta nada.
        """
        params = BorradorF2593ParamsSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        d = dict(params.validated_data)
        return Response(
            borrador_f2593(
                d.pop("anio"),
                d.pop("bimestre"),
                d.pop("tarifa_simple", None),
                **{k: v for k, v in d.items() if v is not None},
            )
        )

    @extend_schema(parameters=[BorradorF350ParamsSerializer], responses=OpenApiTypes.OBJECT)
    @action(
        detail=False,
        methods=["get"],
        url_path="borrador-f350",
        url_name="borrador-f350",
        permission_classes=[IsOperadorOrAdmin],
    )
    def borrador_f350(self, request: Request) -> Response:
        """GET /empresas/borrador-f350/?periodo=AAAA-MM -- borrador del F-350 por concepto. No presenta nada."""
        params = BorradorF350ParamsSerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        anio, mes = params.validated_data["periodo"].split("-")
        return Response(borrador_f350(int(anio), int(mes)))

    @action(detail=False, methods=["get", "patch"], url_path="mi-empresa", url_name="mi-empresa")
    def mi_empresa(self, request: Request) -> Response:
        """GET: empresa o 204 si no existe. PATCH: crea o actualiza (singleton)."""
        empresa = Empresa.get_solo()
        if request.method == "GET":
            if not empresa:
                return Response(status=status.HTTP_204_NO_CONTENT)
            return self._detail(empresa)

        serializer = self.get_serializer(empresa, data=request.data, partial=empresa is not None)
        serializer.is_valid(raise_exception=True)
        nit_anterior = empresa.nit if empresa else None
        with transaction.atomic():
            empresa, creada = EmpresaService.upsert_empresa(serializer.validated_data)
            # Crear la empresa o cambiarle el NIT obliga a alinear los modulos (sede, catalogos, facturas...).
            sync = (
                self._lanzar_sincronizacion(request)
                if creada or empresa.nit != nit_anterior
                else None
            )
        return self._detail(
            empresa, status.HTTP_201_CREATED if creada else status.HTTP_200_OK, sync
        )

    @extend_schema(
        request=DesdeRutEmpresaSerializer,
        responses={200: OpenApiTypes.OBJECT, 422: OpenApiTypes.OBJECT},
    )
    @action(detail=False, methods=["post"], url_path="rut-cambios", url_name="rut-cambios")
    def rut_cambios(self, request: Request) -> Response:
        """
        POST /empresas/rut-cambios/ -- vista previa de actualizar la empresa con un RUT ya leido: que campos
        cambiarian ({campo, etiqueta, antes, despues}). No guarda nada. 422 si el RUT no pasa la validacion tributaria.
        """
        entrada = DesdeRutEmpresaSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            cambios = EmpresaService.cambios_desde_rut(
                entrada.validated_data["datos"], ajustes=entrada.validated_data.get("ajustes")
            )
            avisos = EmpresaService.avisos_tributarios_rut(
                entrada.validated_data["datos"], ajustes=entrada.validated_data.get("ajustes")
            )
        except (DRFValidationError, DjangoValidationError) as exc:
            detalle = exc.detail if isinstance(exc, DRFValidationError) else exc.message_dict
            return Response(
                {"codigo": "datos_invalidos", "mensaje": "El RUT no es valido", "detalle": detalle},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        return Response(
            {
                "existe": Empresa.get_solo() is not None,
                "cambios": cambios,
                "avisos_tributarios": avisos,
            }
        )

    @extend_schema(
        request=DesdeRutEmpresaSerializer,
        responses={
            201: OpenApiTypes.OBJECT,
            200: OpenApiTypes.OBJECT,
            409: OpenApiTypes.OBJECT,
            422: OpenApiTypes.OBJECT,
        },
    )
    @action(detail=False, methods=["post"], url_path="desde-rut", url_name="desde-rut")
    def desde_rut(self, request: Request) -> Response:
        """
        POST /empresas/desde-rut/ -- crea (o actualiza con `sobrescribir`) la empresa central con el resultado del RUT
        ya revisado, y lanza la sincronizacion posterior en paralelo (consultar en GET sincronizacion/<id>/).

        201 = creada; 200 = actualizada; 409 = ya existe y no se pidio sobrescribir; 422 = el RUT no pasa la
        validacion tributaria (DV, CIIU, correo...). Requiere rol ADMIN.
        """
        entrada = DesdeRutEmpresaSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                empresa, creada = EmpresaService.registrar_desde_rut(
                    entrada.validated_data["datos"],
                    sobrescribir=entrada.validated_data["sobrescribir"],
                    ajustes=entrada.validated_data.get("ajustes"),
                )
        except EmpresaExistenteError as exc:
            return Response(
                {
                    "codigo": "empresa_existente",
                    "mensaje": "La empresa ya esta configurada; confirma para actualizarla con este RUT.",
                    "nit": exc.empresa.nit,
                    "razon_social": exc.empresa.razon_social,
                },
                status=status.HTTP_409_CONFLICT,
            )
        except (DRFValidationError, DjangoValidationError) as exc:
            detalle = exc.detail if isinstance(exc, DRFValidationError) else exc.message_dict
            return Response(
                {"codigo": "datos_invalidos", "mensaje": "El RUT no es valido", "detalle": detalle},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        vincular_rut(entrada.validated_data.get("archivo_rut_uuid"), "EMPRESA", empresa.pk)
        cuerpo = {
            "empresa": EmpresaDetailSerializer(empresa, context=self.get_serializer_context()).data,
            "creada": creada,
            "sincronizacion": None,
        }
        if entrada.validated_data["sincronizar"]:
            estado = sincronizacion.iniciar(request.user.pk)
            transaction.on_commit(lambda: sincronizacion.lanzar(estado["id"]))
            cuerpo["sincronizacion"] = estado
        return Response(cuerpo, status=status.HTTP_201_CREATED if creada else status.HTTP_200_OK)

    @extend_schema(responses={200: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT})
    @action(
        detail=False,
        methods=["get"],
        url_path=r"sincronizacion/(?P<sync_id>[0-9a-fA-F-]{36})",
        url_name="sincronizacion",
    )
    def sincronizacion_estado(self, request: Request, sync_id: str) -> Response:
        """GET /empresas/sincronizacion/<id>/ -- avance de cada paso de la sincronizacion (solo para quien la inicio)."""
        estado = sincronizacion.leer(sync_id, request.user.pk)
        if estado is None:
            return Response(
                {
                    "codigo": "sincronizacion_no_encontrada",
                    "mensaje": "La sincronizacion no existe o expiro.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(estado)

    @action(detail=False, methods=["get"], url_path="current-header", url_name="current-header")
    def current_header(self, request: Request) -> Response:
        """Datos basicos del emisor para el encabezado de documentos."""
        empresa = EmpresaSelector.get_detail()
        if not empresa:
            return Response(
                {"detail": "No existe una empresa configurada."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            EmpresaHeaderSerializer(empresa, context=self.get_serializer_context()).data
        )

    @transaction.atomic
    def create(self, request: Request, *args, **kwargs) -> Response:
        if Empresa.objects.filter(singleton_key=1).exists():
            return Response(
                {
                    "error": "singleton_violation",
                    "detail": "Ya existe la empresa. Use PATCH para actualizar.",
                },
                status=status.HTTP_409_CONFLICT,
            )
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        empresa, _ = EmpresaService.upsert_empresa(serializer.validated_data)
        # Igual que mi-empresa: crear la empresa obliga a alinear los modulos, por cualquier endpoint.
        return self._detail(empresa, status.HTTP_201_CREATED, self._lanzar_sincronizacion(request))

    @action(detail=False, methods=["get"], url_path="gestor-offcanvas")
    def gestor_offcanvas(self, request: Request) -> HttpResponse:
        """HTML del formulario de empresa para el offcanvas HTMX."""
        html = render_to_string(
            "empresa/offcanvas_form.html",
            {"empresa": EmpresaSelector.get_detail()},
            request=request,
        )
        return HttpResponse(html, content_type="text/html")

    @transaction.atomic
    def update(self, request: Request, *args, **kwargs) -> Response:
        partial = kwargs.pop("partial", False)
        empresa = self.get_object()
        serializer = self.get_serializer(empresa, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        nit_anterior = empresa.nit
        empresa = EmpresaService.update_empresa(serializer.validated_data)
        # Igual que mi-empresa: un cambio de NIT obliga a alinear los modulos, por cualquier endpoint.
        sync = self._lanzar_sincronizacion(request) if empresa.nit != nit_anterior else None
        return self._detail(empresa, sincronizacion=sync)

    def destroy(self, request: Request, *args, **kwargs) -> Response:
        return Response(
            {"detail": "La empresa no se puede eliminar desde la API."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([permissions.IsAuthenticated])
def form_metadata(request):
    """Opciones de los selects del formulario de empresa."""
    return Response(
        {
            "tipo_contribuyente": {
                "clases": [
                    {"codigo": "PN", "nombre": "Persona Natural"},
                    {"codigo": "PJ", "nombre": "Persona Juridica"},
                ]
            },
            "segmentos_dian": [
                {"value": codigo, "label": nombre} for codigo, nombre in get_segmento_dian_choices()
            ],
            "regimenes_renta": [
                {"codigo": codigo, "nombre": nombre} for codigo, nombre in get_regimen_choices()
            ],
            "responsabilidades_rut": [
                {"codigo": codigo, "nombre": nombre}
                for codigo, nombre in get_responsabilidad_rut_choices()
            ],
        }
    )


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([permissions.IsAuthenticated])
def actividades_lookup(request):
    """CIIU es texto libre: se retorna lista vacia (contrato heredado del CRM)."""
    try:
        int(request.GET.get("limit", 10))
    except ValueError:
        return Response(
            {"detail": "El parametro limit debe ser un numero entero"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response([])


class _CatalogoViewSet(BaseModelViewSet):
    """Base comun de Sede/Area: escritura ADMIN, errores de negocio -> 400."""

    permission_classes = [IsAdminOrReadOnly]
    parser_classes = [JSONParser, FormParser]
    renderer_classes = [JSONRenderer]

    @staticmethod
    def _error(exc: Exception) -> Response:
        return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)


class SedeViewSet(_CatalogoViewSet):
    def get_serializer_class(self):
        if self.action == "list":
            return SedeListSerializer
        if self.action == "retrieve":
            return SedeDetailSerializer
        return SedeUpsertSerializer

    def get_queryset(self):
        if self.action == "list":
            return SedeSelector.get_list(search=self.request.query_params.get("search"))
        return Sede.objects.all()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            sede = SedeService.crear_sede(serializer.validated_data)
        except ValueError as e:
            return self._error(e)
        return Response(SedeDetailSerializer(sede).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(
            instance, data=request.data, partial=kwargs.get("partial", False)
        )
        serializer.is_valid(raise_exception=True)
        try:
            sede = SedeService.actualizar_sede(instance.uuid, serializer.validated_data)
        except ValueError as e:
            return self._error(e)
        return Response(SedeDetailSerializer(sede).data)

    def destroy(self, request, *args, **kwargs):
        try:
            SedeService.eliminar_sede(self.get_object().uuid)
        except ValueError as e:
            return self._error(e)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["get"], url_path="render-offcanvas", url_name="render-offcanvas")
    def render_offcanvas(self, request: Request, *args, **kwargs) -> HttpResponse:
        sede_uuid = request.query_params.get("uuid")
        instance = SedeSelector.get_by_uuid(sede_uuid) if sede_uuid else None
        template = (
            "empresa/offcanvas_editar_sede.html"
            if instance
            else "empresa/offcanvas_crear_sede.html"
        )
        html = render_to_string(
            template, {"sede": instance, "is_edit": instance is not None}, request=request
        )
        return HttpResponse(html, content_type="text/html")


class AreaViewSet(_CatalogoViewSet):
    def get_serializer_class(self):
        if self.action == "list":
            return AreaListSerializer
        if self.action == "retrieve":
            return AreaDetailSerializer
        return AreaUpsertSerializer

    def get_queryset(self):
        if self.action == "list":
            qs = AreaSelector.get_list(search=self.request.query_params.get("search"))
            sede_uuid = self.request.query_params.get("sede_uuid")
            return qs.filter(sede__uuid=sede_uuid) if sede_uuid else qs
        return Area.objects.select_related("sede")

    @staticmethod
    def _payload(validated_data) -> dict:
        return {
            "sede": validated_data["sede"].id,
            "nombre": validated_data["nombre"],
            "codigo_funcionamiento": validated_data["codigo_funcionamiento"],
        }

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            area = AreaService.crear_area(self._payload(serializer.validated_data))
        except ValueError as e:
            return self._error(e)
        return Response(AreaDetailSerializer(area).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        partial = kwargs.get("partial", False)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        data = {
            "sede": instance.sede_id,
            "nombre": instance.nombre,
            "codigo_funcionamiento": instance.codigo_funcionamiento,
            **serializer.validated_data,
        }
        if not isinstance(data["sede"], int):
            data["sede"] = data["sede"].id
        try:
            area = AreaService.actualizar_area(instance.uuid, data)
        except ValueError as e:
            return self._error(e)
        return Response(AreaDetailSerializer(area).data)

    def destroy(self, request, *args, **kwargs):
        AreaService.eliminar_area(self.get_object().uuid)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["get"], url_path="render-offcanvas", url_name="render-offcanvas")
    def render_offcanvas(self, request: Request, *args, **kwargs) -> HttpResponse:
        area_uuid = request.query_params.get("uuid")
        instance = AreaSelector.get_by_uuid(area_uuid) if area_uuid else None
        template = (
            "empresa/offcanvas_editar_area.html"
            if instance
            else "empresa/offcanvas_crear_area.html"
        )
        context = {
            "area": instance,
            "is_edit": instance is not None,
            "sedes": SedeSelector.get_list(),
        }
        html = render_to_string(template, context, request=request)
        return HttpResponse(html, content_type="text/html")


class MailInboxConfigViewSet(_CatalogoViewSet):
    """
    Buzones de correo para la ingesta de facturas (Fase 6).

    Lectura para autenticados (sin secretos); escritura y pruebas de conexion
    solo ADMIN y, fuera de DEBUG, solo por HTTPS (el body lleva credenciales).
    Filtros del listado: ?search=, ?is_active=true|false, ?provider=gmail|custom.
    """

    permission_classes = [IsAdminOrReadOnly, RequiresHTTPSForWrites]

    def get_serializer_class(self):
        if self.action == "list":
            return MailInboxConfigListSerializer
        if self.action == "retrieve":
            return MailInboxConfigDetailSerializer
        if self.action == "test_connection":
            return MailInboxConfigTestConnectionSerializer
        return MailInboxConfigUpsertSerializer

    def get_queryset(self):
        if self.action == "list":
            params = self.request.query_params
            is_active = params.get("is_active")
            return MailInboxConfigSelector.get_list(
                search=params.get("search"),
                is_active=None if is_active is None else is_active.lower() == "true",
                provider=params.get("provider"),
            )
        return MailInboxConfig.objects.only(*MAILINBOX_DETAIL_FIELDS)

    def _detalle(self, config, status_code=status.HTTP_200_OK) -> Response:
        return Response(MailInboxConfigDetailSerializer(config).data, status=status_code)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            config = MailInboxConfigService.crear(serializer.validated_data)
        except ValueError as e:
            return self._error(e)
        log.info("[mailinbox] creada %s", config.uuid)
        return self._detalle(config, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(
            instance, data=request.data, partial=kwargs.get("partial", False)
        )
        serializer.is_valid(raise_exception=True)
        try:
            config = MailInboxConfigService.actualizar(instance.uuid, serializer.validated_data)
        except ValueError as e:
            return self._error(e)
        return self._detalle(config)

    def destroy(self, request, *args, **kwargs):
        MailInboxConfigService.eliminar(self.get_object().uuid)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(responses={(200, "text/html"): OpenApiTypes.STR})
    @action(detail=False, methods=["get"], url_path="render-offcanvas", url_name="render-offcanvas")
    def render_offcanvas(self, request: Request, *args, **kwargs) -> HttpResponse:
        """Formulario HTMX: ?uuid= edita, sin uuid crea."""
        config_uuid = request.query_params.get("uuid")
        instance = MailInboxConfigSelector.get_by_uuid(config_uuid) if config_uuid else None
        template = (
            "empresa/offcanvas_editar_mailinboxconfig.html"
            if instance
            else "empresa/offcanvas_crear_mailinboxconfig.html"
        )
        html = render_to_string(
            template, {"config": instance, "is_edit": instance is not None}, request=request
        )
        return HttpResponse(html, content_type="text/html")

    @staticmethod
    def _resultado_prueba(ok: bool, message: str) -> Response:
        return Response(
            {"ok": ok, "message": message},
            status=status.HTTP_200_OK if ok else status.HTTP_400_BAD_REQUEST,
        )

    @extend_schema(
        operation_id="empresas_mail_inbox_config_test_connection", responses=OpenApiTypes.OBJECT
    )
    @action(detail=False, methods=["post"], url_path="test-connection", url_name="test-connection")
    def test_connection(self, request: Request) -> Response:
        """Prueba credenciales del formulario sin persistir nada."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._resultado_prueba(
            *MailInboxConfigService.probar_conexion(serializer.validated_data)
        )

    @extend_schema(
        operation_id="empresas_mail_inbox_config_test_connection_saved",
        request=None,
        responses=OpenApiTypes.OBJECT,
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="test-connection",
        url_name="test-connection-detail",
    )
    def test_connection_saved(self, request: Request, uuid=None) -> Response:
        """Prueba la configuracion guardada (con su contrasena descifrada)."""
        return self._resultado_prueba(
            *MailInboxConfigService.probar_conexion_guardada(self.get_object().uuid)
        )
