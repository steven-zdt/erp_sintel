"""Carga en el ERP una lectura de MUISCA «Consulta Obligacion Financiera» (JSON) -> pestaña DIAN > Estado de cuenta.

Uso (BD del stack Docker):
  docker compose exec -T web python scripts/djrun.py scripts/cargar_obligaciones_muisca.py reportes/contador/muisca_obligaciones_AAAA-MM-DD.json
Con `djrun.py --revertir` (ANTES del script) se prueba sin guardar.
El JSON: {consultado_en, fuente, nota, filas: [{obligacion, impuesto, anio, periodo, estado_saldo, valor}]}.
"""

import json
import sys

from django.utils.dateparse import parse_datetime

from apps.empresa.services.obligaciones_muisca import ObligacionesDianService

ruta = sys.argv[1]
with open(ruta, encoding="utf-8") as f:
    doc = json.load(f)
sinc = ObligacionesDianService.sincronizar(
    doc["filas"],
    consultado_en=parse_datetime(doc["consultado_en"]),
    fuente=doc["fuente"],
    nota=doc.get("nota", ""),
)
print(json.dumps(sinc.resumen, ensure_ascii=False, indent=1))
