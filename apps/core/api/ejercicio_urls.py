from django.urls import path

from .ejercicios import EjercicioListCreateView

urlpatterns = [path("ejercicios/", EjercicioListCreateView.as_view(), name="ejercicios")]
