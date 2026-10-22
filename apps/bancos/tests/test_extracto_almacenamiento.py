"""Los extractos subidos se guardan en MEDIA_ROOT/bancos/ (decision del usuario 2026-10-21)."""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase

from apps.bancos.models import CuentaBancaria, ExtractoBancario


class ExtractoAlmacenamientoTests(TestCase):
    def test_archivo_nuevo_queda_en_media_bancos(self):
        cuenta = CuentaBancaria.objects.create(nombre="Cta", tipo="AHORROS", numero="123")
        extracto = ExtractoBancario.objects.create(
            cuenta=cuenta,
            mes=8,
            anio=2026,
            archivo_s3=SimpleUploadedFile("ext.csv", b"fecha,valor\n"),
        )
        self.assertTrue(extracto.archivo_s3.name.startswith("bancos/"), extracto.archivo_s3.name)
        self.assertTrue(extracto.archivo_s3.storage.exists(extracto.archivo_s3.name))


class ExtractoUploadToTests(SimpleTestCase):
    def test_upload_to_es_bancos(self):
        campo = ExtractoBancario._meta.get_field("archivo_s3")
        self.assertEqual(campo.upload_to, "bancos/")
