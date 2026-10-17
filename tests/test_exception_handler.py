"""Handler global de excepciones DRF (apps.core.api.exceptions)."""

import pytest
from django.db.models.deletion import ProtectedError

from apps.core.api.exceptions import exception_handler
from apps.empresa.models import Sede


@pytest.mark.django_db
def test_protected_error_es_409_y_nombra_el_modelo_que_bloquea(empresa):
    sede = Sede.objects.create(nombre="Sede bloqueante")
    exc = ProtectedError("bloqueado", [sede])

    response = exception_handler(exc, {})

    assert response.status_code == 409
    assert response.data["detail_code"] == "registro_en_uso"
    assert str(Sede._meta.verbose_name) in str(response.data["detail"])
