"""
ViewSet base con lookup por UUID y Dual-Auth (JWT + Session).

- lookup_field="uuid": las URLs nunca exponen el PK interno.
- JWTAuthentication: clientes API e integraciones.
- SessionAuthentication: workspace en navegador (HTMX, CSRF).

A diferencia de crm_sintel no existe RelaxedJWTAuthentication: un token
invalido responde 401 tambien en DEBUG.
"""

from rest_framework import viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework_simplejwt.authentication import JWTAuthentication


class BaseModelViewSet(viewsets.ModelViewSet):
    lookup_field = "uuid"
    lookup_url_kwarg = "uuid"
    authentication_classes = [JWTAuthentication, SessionAuthentication]
