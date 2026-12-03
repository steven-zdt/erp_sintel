"""Ficha contable de activos y auxiliar conciliado con el mayor (auditoria, fase 7.1)."""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.contabilidad.models import (
    AsientoContable,
    FichaActivoFijo,
    MovimientoContable,
    PeriodoContable,
)
from apps.contabilidad.services import activos_service
from apps.inventario.models import ActivoFijo
from tests.base import SintelTestCase

D = Decimal
API = "/api/v1/contabilidad/activos-fijos/"
CORTE = date(2026, 3, 31)


class ActivosFijosTests(SintelTestCase):
    def setUp(self):
        super().setUp()
        call_command("seed_cuentas_puc_pymes", verbosity=0)
        PeriodoContable.objects.create(
            periodo="2026-01", fecha_inicio=date(2026, 1, 1), fecha_fin=date(2026, 12, 31)
        )
        self.activo = ActivoFijo.objects.create(
            codigo="AF-1",
            nombre="Taladro",
            descripcion="Taladro percutor",
            ubicacion="Bodega",
            responsable="Custodio",
            costo_adquisicion=D("1200.00"),
        )

    def _api(self, rol):
        usuario, _ = get_user_model().objects.get_or_create(
            username=rol.lower(), defaults={"email": f"{rol.lower()}@test.sintel.local", "rol": rol}
        )
        cliente = APIClient()
        cliente.force_authenticate(user=usuario)
        return cliente

    def _asiento(self, numero, cuenta, debe, haber="0", activo=None, fecha=date(2026, 1, 15)):
        asiento = AsientoContable.objects.create(
            numero=numero,
            fecha=fecha,
            descripcion=numero,
            estado="APROBADO",
            documento_origen_modelo="ActivoFijo" if activo else None,
            documento_origen_id=activo.id if activo else None,
        )
        otra = "329505"
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=cuenta, debe=D(debe), haber=D(haber), orden=1
        )
        MovimientoContable.objects.create(
            asiento=asiento, cuenta_codigo=otra, debe=D(haber), haber=D(debe), orden=2
        )

    def _ficha_completa(self, **cambios):
        datos = {
            "soporte": "Factura FE-9 archivada",
            "origen": "COMPRA",
            "proveedor_nit": "800111222",
            "proveedor_nombre": "Ferreteria",
            "factura_numero": "FE-9",
            "titularidad_verificada": True,
            "vida_util_meses": 12,
            "valor_residual": "0.00",
            "metodo": "LINEA_RECTA",
            "fecha_inicio_depreciacion": "2026-01-01",
        }
        return {**datos, **cambios}

    def _completar_activo(self):
        from apps.inventario.models import CategoriaItem

        self.activo.categoria = CategoriaItem.objects.create(nombre="Herramientas")
        self.activo.fecha_adquisicion = date(2026, 1, 1)
        self.activo.save()

    def test_sin_datos_no_se_supone_nada(self):
        self._asiento("A-1", "151605", "1200", activo=self.activo)
        informe = activos_service.auxiliar(CORTE)
        fila = informe["activos"][0]
        self.assertEqual(fila["cuenta"], "151605")  # la del asiento que lo reconocio
        self.assertIsNone(fila["depreciacion"])
        self.assertFalse(fila["respaldo_confirmado"])
        for falta in ("fecha de adquisición", "soporte", "vida útil", "titularidad verificada"):
            self.assertIn(falta, fila["faltantes"])
        self.assertEqual(informe["resumen"]["costo_sin_respaldo_confirmado"], D("1200.00"))
        self.assertIsNone(informe["depreciacion"]["diferencia"])
        self.assertFalse(informe["cuadra"])

    def test_cuenta_del_mayor_sin_activos_aparece_como_diferencia(self):
        self._asiento("A-2", "152405", "5000")
        informe = activos_service.auxiliar(CORTE)
        por_cuenta = {c["cuenta"]: c for c in informe["conciliacion"]}
        self.assertEqual(por_cuenta["152405"]["diferencia"], D("5000.00"))
        self.assertEqual(por_cuenta["152405"]["activos"], 0)
        # El activo sin asiento ni cuenta queda aparte, no se le asigna una.
        self.assertEqual(por_cuenta[""]["auxiliar"], D("1200.00"))

    def test_el_origen_decide_que_soportes_faltan(self):
        self._completar_activo()
        sin_tercero = {"proveedor_nit": "", "proveedor_nombre": "", "factura_numero": ""}
        for origen, pide_proveedor in (
            ("COMPRA", True),
            ("FINANCIADO", True),
            ("LEASING", True),
            ("APORTE", False),
        ):
            ficha = FichaActivoFijo(origen=origen, **sin_tercero)
            faltan = activos_service.faltantes(self.activo, ficha, "151605")
            for dato in ("proveedor", "factura o contrato"):
                self.assertEqual(dato in faltan, pide_proveedor, f"{origen}: {dato}")

    def test_ficha_completa_calcula_y_concilia(self):
        self._completar_activo()
        self._asiento("A-3", "151605", "1200", activo=self.activo)
        self._asiento("D-3", "159215", "0", "300")
        resp = self.api_client.put(
            f"{API}{self.activo.uuid}/", self._ficha_completa(), format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["faltantes"], [])
        informe = self.api_client.get(API, {"corte": "2026-03-31"}).json()
        self.assertEqual(D(str(informe["activos"][0]["depreciacion"])), D("300"))
        self.assertEqual(D(str(informe["depreciacion"]["diferencia"])), D("0"))
        self.assertTrue(informe["cuadra"])
        # Guardar la ficha no toca el libro.
        self.assertEqual(AsientoContable.objects.count(), 2)

    def test_depreciacion_cuenta_fines_de_mes_y_no_pasa_de_la_base(self):
        self._completar_activo()
        ficha = FichaActivoFijo(
            activo=self.activo,
            vida_util_meses=7,
            valor_residual=D("200"),
            metodo="LINEA_RECTA",
            fecha_inicio_depreciacion=date(2026, 1, 1),
        )
        calc = activos_service.depreciacion_calculada
        self.assertEqual(calc(self.activo, ficha, date(2026, 1, 30)), D("0"))
        self.assertEqual(calc(self.activo, ficha, date(2026, 1, 31)), D("142.86"))
        self.assertEqual(calc(self.activo, ficha, date(2026, 7, 31)), D("1000.00"))
        self.assertEqual(calc(self.activo, ficha, date(2030, 1, 1)), D("1000.00"))

    def test_cambiar_exige_motivo_y_queda_en_el_historial(self):
        url = f"{API}{self.activo.uuid}/"
        self.assertEqual(
            self.api_client.put(url, {"soporte": "Acta 01 de aporte"}, format="json").status_code,
            200,
        )
        sin_motivo = self.api_client.put(url, {"origen": "APORTE"}, format="json")
        self.assertEqual(sin_motivo.status_code, 400, sin_motivo.content)
        con_motivo = self.api_client.put(
            url, {"origen": "APORTE", "motivo": "Se revisó el acta"}, format="json"
        )
        self.assertEqual(con_motivo.status_code, 200, con_motivo.content)
        cuerpo = con_motivo.json()
        self.assertEqual(cuerpo["ficha"]["soporte"], "Acta 01 de aporte")  # no se borro
        self.assertEqual(len(cuerpo["historial"]), 2)
        # Repetir sin cambios no pide motivo ni agrega historial.
        igual = self.api_client.put(url, {"origen": "APORTE"}, format="json")
        self.assertEqual(igual.status_code, 200, igual.content)
        self.assertEqual(len(igual.json()["historial"]), 2)

    def test_validaciones(self):
        self._completar_activo()
        url = f"{API}{self.activo.uuid}/"
        for campo, valor in (
            ("soporte", ""),
            ("cuenta_costo", "159215"),
            ("cuenta_costo", "111005"),
            ("valor_residual", "1200.01"),
            ("valor_residual", "-1"),
            ("vida_util_meses", 0),
            ("fecha_inicio_depreciacion", "2025-12-31"),
            ("metodo", "OTRO"),
        ):
            resp = self.api_client.put(url, self._ficha_completa(**{campo: valor}), format="json")
            self.assertIn(resp.status_code, (400, 422), f"{campo}={valor}: {resp.content}")
        self.assertFalse(FichaActivoFijo.objects.exists())

    def test_solo_admin_escribe_y_el_activo_con_ficha_se_borra_con_su_ficha(self):
        url = f"{API}{self.activo.uuid}/"
        datos = {"soporte": "Acta 01 de aporte"}
        for cliente in (self._api("OPERADOR"), self._api("VISOR")):
            self.assertEqual(cliente.put(url, datos, format="json").status_code, 403)
            self.assertEqual(cliente.get(url).status_code, 200)
        self.assertEqual(self.api_client.put(url, datos, format="json").status_code, 200)
        self.assertEqual(self.api_client.post(API, datos).status_code, 405)
        self.assertEqual(self.api_client.delete(url).status_code, 405)
        # Decision del usuario 2026-11-30: se elimina en cualquier estado, con su ficha contable.
        borrado = self.api_client.delete(f"/api/v1/inventario/activos/{self.activo.uuid}/")
        self.assertEqual(borrado.status_code, 200, borrado.content)
        self.assertFalse(FichaActivoFijo.objects.filter(activo_id=self.activo.pk).exists())

    def test_pantallas(self):
        self._asiento("A-4", "151605", "1200", activo=self.activo)
        ficha = self.api_client.get(f"{API}{self.activo.uuid}/render-offcanvas/ficha/")
        self.assertContains(ficha, "offcanvas-ficha-activo")
        self.assertContains(ficha, "ficha-activo-guardar")
        visor = self._api("VISOR").get(f"{API}{self.activo.uuid}/render-offcanvas/ficha/")
        self.assertNotContains(visor, "ficha-activo-guardar")
        informe = self._api("VISOR").get(f"{API}render-offcanvas/auxiliar/?corte=2026-03-31")
        self.assertContains(informe, "AF-1")
        self.assertContains(informe, "151605")
