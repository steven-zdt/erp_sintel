"""
Fixtures de tests de Gastos (single-tenant).

`empresa`, `usuario_*` y `api_*` vienen del conftest raiz. Los fixtures
`tenant1`/`tenant2` del CRM (esquemas django-tenants) desaparecen: los tests
que solo probaban aislamiento entre tenants se reescribieron contra datos
inexistentes.
"""
