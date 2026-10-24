from django.urls import path

from .rut import RutDigestEstadoView, RutDigestView

urlpatterns = [
    path("digest/", RutDigestView.as_view(), name="rut-digest"),
    path("digest/<uuid:job_id>/", RutDigestEstadoView.as_view(), name="rut-digest-estado"),
]
