"""
Crea en la BD los clientes de las cotizaciones extraidas, con NIT provisional.

Autorizado por el usuario (2026-10-24): "crea clientes con NIT provisional". Idempotente: un cliente
ya creado por este script (observaciones con la marca) no se duplica.

  .\\.venv\\Scripts\\python.exe scripts\\djrun.py --revertir scripts\\cotizaciones_clientes.py <dir_json>   # prueba
  .\\.venv\\Scripts\\python.exe scripts\\djrun.py scripts\\cotizaciones_clientes.py <dir_json>              # real

Escribe <dir_json>/../clientes_mapa.csv (codigo cotizacion -> cliente) para el cargador.
"""

import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from apps.clientes.models import Cliente

MARCA = "NIT provisional: importado de cotizaciones Excel 2026"
dir_json = Path(sys.argv[-1])


def clave(nombre):
    s = unicodedata.normalize("NFKD", nombre or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\bcojunto\b", "conjunto", s)
    s = re.sub(r"\bel[e]?ctronics?\b", "electronic", s)
    s = re.sub(r"\bsystems\b", "system", s)
    s = re.sub(r"\b(s ?a ?s|ltda|s a)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


por_clave = defaultdict(Counter)
cot_cliente = {}
for p in sorted(dir_json.glob("*.json")):
    d = json.loads(p.read_text(encoding="utf-8"))
    nombre = re.sub(r"\s+", " ", d["cliente_detectado"]).strip()
    if not nombre:
        continue
    k = clave(nombre)
    por_clave[k][nombre] += 1
    cot_cliente[d["codigo"]] = k

# Nombre canonico = la variante mas frecuente de cada clave.
canonico = {k: c.most_common(1)[0][0][:180] for k, c in por_clave.items()}
existentes = {
    clave(c.razon_social): c for c in Cliente.objects.filter(observaciones__startswith=MARCA)
}
creados = 0
for i, (k, nombre) in enumerate(sorted(canonico.items(), key=lambda kv: kv[1].lower()), start=1):
    if k in existentes:
        continue
    Cliente.objects.create(
        tipo_persona="JURIDICA",
        tipo_documento="NIT",
        numero_documento=f"PENDIENTE-{i:04d}",
        razon_social=nombre,
        nombre_comercial=nombre,  # la UI y la API de cotizaciones muestran este campo
        regimen_tributario="ORDINARIO",
        activo=True,
        observaciones=MARCA,
    )
    creados += 1

mapa = {c.razon_social: c for c in Cliente.objects.filter(observaciones__startswith=MARCA)}
ruta = dir_json.parent / "clientes_mapa.csv"
with ruta.open("w", encoding="utf-8-sig", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["codigo", "cliente_razon_social", "cliente_uuid", "numero_documento"])
    for cod, k in sorted(cot_cliente.items()):
        c = mapa.get(canonico[k])
        w.writerow([cod, canonico[k], c.uuid if c else "", c.numero_documento if c else ""])
print(
    f"claves de cliente: {len(canonico)} | creados ahora: {creados} | total marcados: {len(mapa)}"
)
variantes = {canonico[k]: list(c) for k, c in por_clave.items() if len(c) > 1}
print(f"nombres con variantes unificadas: {len(variantes)}")
for n, v in list(variantes.items())[:8]:
    print(f"  {n!r} <- {v}")
