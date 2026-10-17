"""
API Mixins de Empresa: inyeccion de selectores y servicios en ViewSets.
"""

from apps.empresa.services.business_service import EmpresaService
from apps.empresa.services.selectors import EmpresaSelector


class EmpresaServiceMixin:
    selector_class = EmpresaSelector
    business_service_class = EmpresaService

    def get_qs_list(self):
        search = self.request.query_params.get("search") if hasattr(self, "request") else None
        return self.selector_class.get_list(search=search)

    def get_qs_detail(self):
        return self.selector_class.get_detail()
