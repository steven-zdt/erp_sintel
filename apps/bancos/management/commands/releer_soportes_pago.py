"""
Vuelve a leer los datos de los soportes de pago ya guardados con el lector actual (p. ej. tras mejorarlo
para un formato de banco). Solo recalcula los campos extraidos del texto guardado; no toca el estado, el
movimiento vinculado ni la cuenta asignada. Con --dry-run solo muestra lo que cambiaria.
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.bancos.models import SoportePagoCorreo
from services.maildigester import soportes_pago

CAMPOS = {
    "banco": "banco",
    "monto": "monto",
    "fecha_pago": "fecha_pago",
    "referencia": "referencia",
    "cuenta_origen": "cuenta_origen",
    "cuenta_destino": "cuenta_destino",
    "beneficiario": "beneficiario",
    "pagador": "pagador",
    "sentido": "sentido",
    "facturas_referidas": "facturas",
    "documento_tercero": "documento_tercero",
}
LARGOS = {"referencia": 40, "cuenta_origen": 40, "cuenta_destino": 40, "documento_tercero": 20}


class Command(BaseCommand):
    help = "Relee los datos de los soportes de pago guardados con el lector actual."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Solo muestra los cambios")

    def handle(self, *args, **opciones):
        cambiados = 0
        with transaction.atomic():
            for s in SoportePagoCorreo.objects.exclude(texto_resumen=""):
                datos = soportes_pago.extraer_datos(s.texto_resumen, s.asunto, s.remitente)
                cambios = {}
                for campo, clave in CAMPOS.items():
                    nuevo = datos.get(clave)
                    if campo == "facturas_referidas":
                        # conserva las facturas leidas del cuerpo/asunto del correo (detalle_facturas)
                        citadas = [f for f in (nuevo or "").split(", ") if f]
                        citadas += [
                            d["numero"]
                            for d in s.detalle_facturas or []
                            if d["numero"] not in citadas
                        ]
                        nuevo = ", ".join(citadas)
                    if isinstance(nuevo, str):
                        nuevo = nuevo[: LARGOS.get(campo, 120)]
                    if nuevo in (None, "") or nuevo == getattr(s, campo):
                        continue
                    cambios[campo] = nuevo
                if not cambios:
                    continue
                cambiados += 1
                self.stdout.write(f"{s.uuid} {s.nombre_adjunto or s.asunto[:40]}: {cambios}")
                if not opciones["dry_run"]:
                    for campo, valor in cambios.items():
                        setattr(s, campo, valor)
                    s.save(update_fields=[*cambios, "updated_at"])
            if opciones["dry_run"]:
                transaction.set_rollback(True)
        verbo = "cambiarian" if opciones["dry_run"] else "actualizados"
        self.stdout.write(self.style.SUCCESS(f"{cambiados} soportes {verbo}."))
