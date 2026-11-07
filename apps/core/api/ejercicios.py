"""API de ejercicios anuales: GET /api/v1/core/ejercicios/ y POST (solo ADMIN)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core import ejercicios
from apps.core.models import Ejercicio

from .permissions import IsAdminRole, IsOperadorOrAdminOrReadOnly


class EjercicioSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ejercicio
        fields = [
            "uuid", "anio", "fecha_inicio", "fecha_fin", "estado",
            "tratamiento_contable", "observaciones",
        ]  # fmt: skip
        read_only_fields = ["uuid", "fecha_inicio", "fecha_fin", "estado"]
        extra_kwargs = {"anio": {"validators": []}}


class EjercicioListaSerializer(serializers.Serializer):
    results = EjercicioSerializer(many=True)
    actual = serializers.IntegerField(allow_null=True)


class EjercicioListCreateView(APIView):
    """Lista los ejercicios (cualquier rol autenticado) y crea uno nuevo (solo ADMIN)."""

    serializer_class = EjercicioSerializer

    def get_permissions(self):
        return [IsAdminRole()] if self.request.method == "POST" else [IsOperadorOrAdminOrReadOnly()]

    @extend_schema(
        responses=EjercicioListaSerializer,
        parameters=[
            OpenApiParameter(
                "ejercicio", str, description="Año o `todos`; tambien cabecera X-Ejercicio"
            )
        ],
    )
    def get(self, request):
        data = EjercicioSerializer(ejercicios.listar_ejercicios(), many=True).data
        actual = ejercicios.ejercicio_de_request(request)
        return Response({"results": data, "actual": actual.anio if actual else None})

    @extend_schema(request=EjercicioSerializer, responses={201: EjercicioSerializer})
    def post(self, request):
        ser = EjercicioSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from apps.perfil.services import PerfilCRUDService

        try:
            nuevo = ejercicios.crear_ejercicio(
                anio=ser.validated_data["anio"],
                tratamiento_contable=ser.validated_data.get("tratamiento_contable")
                or Ejercicio.Tratamiento.CONTABILIZA,
                observaciones=ser.validated_data.get("observaciones", ""),
                perfil=PerfilCRUDService.perfil_de(request.user),
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(getattr(exc, "message_dict", exc.messages)) from exc
        return Response(EjercicioSerializer(nuevo).data, status=status.HTTP_201_CREATED)
