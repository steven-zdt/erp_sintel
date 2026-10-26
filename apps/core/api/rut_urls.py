from django.urls import path

from .rut import (
    RutArchivoDescargaView,
    RutArchivoListView,
    RutDigestEstadoView,
    RutDigestView,
)

urlpatterns = [
    path("digest/", RutDigestView.as_view(), name="rut-digest"),
    path("digest/<uuid:job_id>/", RutDigestEstadoView.as_view(), name="rut-digest-estado"),
    path("archivos/", RutArchivoListView.as_view(), name="rut-archivos"),
    path(
        "archivos/<uuid:archivo_uuid>/",
        RutArchivoDescargaView.as_view(),
        name="rut-archivo-descarga",
    ),
]
