"""
Storage privado (PRIVATE_MEDIA_ROOT) de proyectos y requisiciones.

- Los FileField usan un callable: la migracion no graba la ruta absoluta del
  servidor (antes `0001_initial` tenia `location='I:\\erp_sintel\\media_private'`
  y `makemigrations --check` fallaria en cualquier otro despliegue).
- El fixture autouse de `conftest.py` redirige estos storages a `tmp_path`.
"""

from django.conf import settings

from apps.compras.requisiciones.models import RequisicionDocumento, requisiciones_storage
from apps.proyectos.models import CotizacionCostoProyecto, DocumentoProyecto, documentos_storage


def test_filefields_privados_no_graban_la_ruta_en_la_migracion():
    campos = (
        DocumentoProyecto._meta.get_field("archivo"),
        CotizacionCostoProyecto._meta.get_field("archivo_pdf"),
        RequisicionDocumento._meta.get_field("archivo"),
    )
    for campo in campos:
        _nombre, _ruta, _args, kwargs = campo.deconstruct()
        assert callable(kwargs["storage"]), campo


def test_storages_privados_apuntan_a_tmp_en_los_tests(tmp_path):
    for storage in (documentos_storage, requisiciones_storage):
        assert storage.location == str(settings.PRIVATE_MEDIA_ROOT)
        assert str(tmp_path) in storage.path("x.pdf")
