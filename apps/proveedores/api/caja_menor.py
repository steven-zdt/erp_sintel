"""
API de Caja Menor (D-P7). `/api/v1/proveedores/caja-menor/fondos/` y `/caja-menor/egresos/`.

La logica vive en `CajaMenorService`; aqui solo se valida la forma de la entrada y se serializa. Todo el modulo
es ADMIN/OPERADOR (el VISOR no ve el efectivo); las acciones de ADMIN las vuelve a exigir el servicio.
"""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.core.api.base import BaseModelViewSet
from apps.core.api.eliminacion import EliminacionEnCascadaMixin
from apps.core.api.mixins import ServiceErrorMixin
from apps.core.api.pagination import StandardResultsSetPagination
from apps.core.api.permissions import IsOperadorOrAdmin
from apps.perfil.models import Perfil
from apps.perfil.services.crud_service import PerfilCRUDService
from apps.proveedores.models import EgresoCajaMenor, FondoCajaMenor, ReposicionCajaMenor
from apps.proveedores.services.caja_menor_service import CajaMenorService


def _nombre(perfil) -> str:
    user = getattr(perfil, "user", None)
    return (user.get_full_name() or user.get_username()) if user else "—"


class ReposicionCajaMenorSerializer(serializers.ModelSerializer):
    registrado_por = serializers.SerializerMethodField()

    class Meta:
        model = ReposicionCajaMenor
        fields = ["uuid", "fecha", "valor", "nota", "registrado_por"]
        read_only_fields = fields

    def get_registrado_por(self, obj) -> str:
        return _nombre(obj.registrado_por)


class EgresoCajaMenorSerializer(serializers.ModelSerializer):
    registrado_por = serializers.SerializerMethodField()
    resuelto_por = serializers.SerializerMethodField()
    fondo_uuid = serializers.UUIDField(source="fondo.uuid", read_only=True)
    cuenta_pagar_uuid = serializers.UUIDField(
        source="cuenta_pagar.uuid", read_only=True, allow_null=True
    )
    factura = serializers.CharField(
        source="cuenta_pagar.numero_factura", read_only=True, allow_null=True
    )

    class Meta:
        model = EgresoCajaMenor
        fields = [
            "uuid",
            "fondo_uuid",
            "fecha",
            "valor",
            "beneficiario",
            "concepto",
            "categoria",
            "soporte_tipo",
            "soporte_referencia",
            "cuenta_pagar_uuid",
            "factura",
            "estado",
            "registrado_por",
            "resuelto_por",
            "resuelto_at",
            "motivo",
        ]
        read_only_fields = fields

    def get_registrado_por(self, obj) -> str:
        return _nombre(obj.registrado_por)

    def get_resuelto_por(self, obj) -> str | None:
        return _nombre(obj.resuelto_por) if obj.resuelto_por_id else None


class FondoCajaMenorSerializer(serializers.ModelSerializer):
    custodio = serializers.SerializerMethodField()
    custodio_uuid = serializers.UUIDField(source="custodio.uuid", read_only=True)
    resumen = serializers.SerializerMethodField()

    class Meta:
        model = FondoCajaMenor
        fields = [
            "uuid",
            "periodo",
            "estado",
            "monto_asignado",
            "saldo_inicial",
            "tope_egreso",
            "custodio",
            "custodio_uuid",
            "efectivo_contado",
            "diferencia",
            "explicacion_diferencia",
            "cerrado_at",
            "resumen",
        ]
        read_only_fields = fields

    def get_custodio(self, obj) -> str:
        return _nombre(obj.custodio)

    def get_resumen(self, obj) -> dict:
        return {k: str(v) for k, v in CajaMenorService.resumen(obj).items()}


class FondoCajaMenorDetalleSerializer(FondoCajaMenorSerializer):
    egresos = EgresoCajaMenorSerializer(many=True, read_only=True)
    reposiciones = ReposicionCajaMenorSerializer(many=True, read_only=True)

    class Meta(FondoCajaMenorSerializer.Meta):
        fields = [*FondoCajaMenorSerializer.Meta.fields, "egresos", "reposiciones"]
        read_only_fields = fields


class CustodioCajaMenorSerializer(serializers.ModelSerializer):
    nombre = serializers.SerializerMethodField()
    rol = serializers.CharField(source="user.rol", read_only=True)

    class Meta:
        model = Perfil
        fields = ["uuid", "nombre", "rol"]
        read_only_fields = fields

    def get_nombre(self, obj) -> str:
        return _nombre(obj)


class AbrirFondoCajaMenorSerializer(serializers.Serializer):
    periodo = serializers.DateField(help_text="Cualquier fecha del mes del fondo.")
    monto_asignado = serializers.DecimalField(max_digits=15, decimal_places=2)
    tope_egreso = serializers.DecimalField(
        max_digits=15, decimal_places=2, required=False, allow_null=True
    )
    custodio_uuid = serializers.UUIDField(
        required=False, help_text="Perfil del custodio; por defecto, quien abre el fondo."
    )


class RegistrarEgresoCajaMenorSerializer(serializers.Serializer):
    fecha = serializers.DateField()
    valor = serializers.DecimalField(max_digits=15, decimal_places=2)
    beneficiario = serializers.CharField(max_length=200)
    concepto = serializers.CharField(max_length=300)
    categoria = serializers.CharField(max_length=60, required=False, allow_blank=True)
    soporte_tipo = serializers.ChoiceField(choices=EgresoCajaMenor.SOPORTES)
    soporte_referencia = serializers.CharField(max_length=80)
    cuenta_pagar_uuid = serializers.UUIDField(required=False, allow_null=True)


class ReponerCajaMenorSerializer(serializers.Serializer):
    valor = serializers.DecimalField(max_digits=15, decimal_places=2)
    fecha = serializers.DateField(required=False)
    nota = serializers.CharField(max_length=300, required=False, allow_blank=True)


class CerrarCajaMenorSerializer(serializers.Serializer):
    efectivo_contado = serializers.DecimalField(max_digits=15, decimal_places=2)
    explicacion = serializers.CharField(max_length=300, required=False, allow_blank=True)


class MotivoCajaMenorSerializer(serializers.Serializer):
    motivo = serializers.CharField(max_length=300, required=False, allow_blank=True)


class FondoCajaMenorViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """Fondos mensuales de Caja Menor: abrir, ver, registrar egresos, reponer y cerrar (arqueo)."""

    queryset = FondoCajaMenor.objects.all()
    http_method_names = ["get", "post", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    permission_classes = [IsOperadorOrAdmin]

    def get_serializer_class(self):
        return (
            FondoCajaMenorDetalleSerializer
            if self.action == "retrieve"
            else FondoCajaMenorSerializer
        )

    def get_queryset(self):
        return FondoCajaMenor.objects.select_related("custodio__user").order_by("-periodo")

    def _perfil(self, request):
        return PerfilCRUDService.perfil_de(request.user)

    @extend_schema(request=AbrirFondoCajaMenorSerializer, responses={201: FondoCajaMenorSerializer})
    def create(self, request, *args, **kwargs):
        entrada = AbrirFondoCajaMenorSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        d = entrada.validated_data
        custodio = None
        if d.get("custodio_uuid"):
            custodio = Perfil.objects.filter(uuid=d["custodio_uuid"]).first()
            if custodio is None:
                raise ValidationError({"custodio_uuid": ["El custodio no existe."]})
        fondo = CajaMenorService.abrir_fondo(
            usuario=request.user,
            perfil=self._perfil(request),
            periodo=d["periodo"],
            monto_asignado=d["monto_asignado"],
            tope_egreso=d.get("tope_egreso"),
            custodio=custodio,
        )
        return Response(FondoCajaMenorSerializer(fondo).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={200: CustodioCajaMenorSerializer(many=True)})
    @action(detail=False, methods=["get"], url_path="custodios", pagination_class=None)
    def custodios(self, request):
        """Usuarios que pueden custodiar el fondo (OPERADOR o ADMIN activos). Solo lo usa un ADMIN al abrirlo."""
        if getattr(request.user, "rol", None) != "ADMIN":
            raise PermissionDenied("Solo un ADMIN elige al custodio del fondo.")
        perfiles = (
            Perfil.objects.filter(user__rol__in=["ADMIN", "OPERADOR"], user__is_active=True)
            .select_related("user")
            .order_by("user__first_name", "user__email")
        )
        return Response(CustodioCajaMenorSerializer(perfiles, many=True).data)

    @extend_schema(
        request=RegistrarEgresoCajaMenorSerializer, responses={201: EgresoCajaMenorSerializer}
    )
    @action(detail=True, methods=["post"], url_path="egresos")
    def registrar_egreso(self, request, uuid=None):
        entrada = RegistrarEgresoCajaMenorSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        egreso = CajaMenorService.registrar_egreso(
            usuario=request.user,
            perfil=self._perfil(request),
            fondo_uuid=uuid,
            **entrada.validated_data,
        )
        return Response(EgresoCajaMenorSerializer(egreso).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=ReponerCajaMenorSerializer, responses={201: ReposicionCajaMenorSerializer}
    )
    @action(detail=True, methods=["post"], url_path="reposiciones")
    def reponer(self, request, uuid=None):
        entrada = ReponerCajaMenorSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        repo = CajaMenorService.reponer(
            usuario=request.user,
            perfil=self._perfil(request),
            fondo_uuid=uuid,
            **entrada.validated_data,
        )
        return Response(ReposicionCajaMenorSerializer(repo).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=CerrarCajaMenorSerializer, responses={200: FondoCajaMenorSerializer})
    @action(detail=True, methods=["post"], url_path="cerrar")
    def cerrar(self, request, uuid=None):
        entrada = CerrarCajaMenorSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        fondo = CajaMenorService.cerrar(
            usuario=request.user,
            perfil=self._perfil(request),
            fondo_uuid=uuid,
            **entrada.validated_data,
        )
        return Response(FondoCajaMenorSerializer(fondo).data)


class EgresoCajaMenorViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """Egresos de Caja Menor: bandeja y su resolucion (aprobar, rechazar, anular)."""

    queryset = EgresoCajaMenor.objects.all()
    serializer_class = EgresoCajaMenorSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    permission_classes = [IsOperadorOrAdmin]

    def get_queryset(self):
        qs = EgresoCajaMenor.objects.select_related(
            "fondo", "cuenta_pagar", "registrado_por__user", "resuelto_por__user"
        )
        estado = self.request.query_params.get("estado")
        if estado:
            qs = qs.filter(estado=estado)
        fondo = self.request.query_params.get("fondo_uuid")
        if fondo:
            qs = qs.filter(fondo__uuid=fondo)
        return qs

    @extend_schema(exclude=True)  # se registran desde el fondo: este POST no existe
    def create(self, request, *args, **kwargs):
        return Response(status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def _resolver(self, request, uuid, funcion, **extra):
        return Response(
            EgresoCajaMenorSerializer(
                funcion(
                    usuario=request.user,
                    perfil=PerfilCRUDService.perfil_de(request.user),
                    egreso_uuid=uuid,
                    **extra,
                )
            ).data
        )

    @extend_schema(request=None, responses={200: EgresoCajaMenorSerializer})
    @action(detail=True, methods=["post"], url_path="aprobar")
    def aprobar(self, request, uuid=None):
        return self._resolver(request, uuid, CajaMenorService.aprobar)

    @extend_schema(request=MotivoCajaMenorSerializer, responses={200: EgresoCajaMenorSerializer})
    @action(detail=True, methods=["post"], url_path="rechazar")
    def rechazar(self, request, uuid=None):
        motivo = MotivoCajaMenorSerializer(data=request.data)
        motivo.is_valid(raise_exception=True)
        return self._resolver(
            request, uuid, CajaMenorService.rechazar, motivo=motivo.validated_data.get("motivo", "")
        )

    @extend_schema(request=MotivoCajaMenorSerializer, responses={200: EgresoCajaMenorSerializer})
    @action(detail=True, methods=["post"], url_path="anular")
    def anular(self, request, uuid=None):
        motivo = MotivoCajaMenorSerializer(data=request.data)
        motivo.is_valid(raise_exception=True)
        return self._resolver(
            request, uuid, CajaMenorService.anular, motivo=motivo.validated_data.get("motivo", "")
        )


class ReposicionCajaMenorViewSet(EliminacionEnCascadaMixin, ServiceErrorMixin, BaseModelViewSet):
    """Reposiciones del fondo: consulta y eliminacion (solo ADMIN)."""

    queryset = ReposicionCajaMenor.objects.all()
    serializer_class = ReposicionCajaMenorSerializer
    http_method_names = ["get", "delete", "head", "options"]
    pagination_class = StandardResultsSetPagination
    renderer_classes = [JSONRenderer]
    permission_classes = [IsOperadorOrAdmin]

    def get_queryset(self):
        return ReposicionCajaMenor.objects.select_related("fondo", "registrado_por__user")
