"""
Fixtures de tests de Facturas (single-tenant).

`empresa`, `usuario_*` y `api_*` vienen del conftest raiz. En el CRM
`tenant1`/`tenant2` creaban esquemas django-tenants con su Empresa; aqui
`tenant1` devuelve la Empresa singleton con el NIT que esperan los tests
(111) y `tenant2` desaparece junto con los tests de aislamiento entre tenants.
"""

import pytest

from apps.empresa.models import Empresa


@pytest.fixture
def tenant1(db):
    empresa = Empresa.get_solo()
    if empresa is None:
        empresa = Empresa.objects.create(
            nit="111", razon_social="Empresa 1 SAS", direccion="Calle 1"
        )
    return empresa
