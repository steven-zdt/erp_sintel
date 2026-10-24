"""
Carga las cotizaciones extraidas de los Excel (JSON de I:\\open_code\\trabajo\\extraccion\\json).

Usa los servicios de la app (no escribe tablas a mano): numeracion, cabecera y totales los calcula
CotizacionService; el PDF no se genera (se genera bajo demanda desde la UI). Estado BORRADOR.
Despues de crear se fija `numero_cotizacion` = codigo del archivo (decision del usuario).

  # prueba (todo se deshace al final):
  .\\.venv\\Scripts\\python.exe scripts\\djrun.py --revertir scripts\\cotizaciones_cargar.py <dir_json> <clientes_mapa.csv> [codigos...]
  # real:
  .\\.venv\\Scripts\\python.exe scripts\\djrun.py scripts\\cotizaciones_cargar.py <dir_json> <clientes_mapa.csv> [codigos...]

Sin codigos carga todos los JSON de <dir_json> salvo los de `excluir.txt` (junto a clientes_mapa.csv).
Idempotente: una cotizacion cuyo numero_cotizacion ya existe en la configuracion se omite.
Escribe <dir_json>/../carga_resultado.csv con total ERP vs Excel por cotizacion.
"""

import csv
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.db import transaction

from apps.clientes.models import Cliente
from apps.cotizaciones.models import Cotizacion
from apps.cotizaciones.services.business_service import CotizacionService
from apps.cotizaciones.services.crud_service import CotizacionCRUDService

args = sys.argv[1:]
dir_json, mapa_csv = Path(args[0]), Path(args[1])
solo = set(args[2:])
excluir_txt = mapa_csv.parent / "excluir.txt"
excluir = set(excluir_txt.read_text().split()) if excluir_txt.exists() else set()
lineas_txt = mapa_csv.parent / "modo_lineas.txt"  # codigos cargados con AIU/IVA como lineas
modo_lineas_codigos = set(lineas_txt.read_text().split()) if lineas_txt.exists() else set()
if modo_lineas_codigos:
    excluir -= modo_lineas_codigos  # los autorizados en modo lineas ya no estan excluidos

uuid_por_codigo = {
    r["codigo"]: r["cliente_uuid"] for r in csv.DictReader(mapa_csv.open(encoding="utf-8-sig"))
}
configuracion = CotizacionService.get_configuracion(None)
filas, creadas, omitidas, fallidas = [], 0, 0, 0

for ruta in sorted(dir_json.glob("*.json")):
    d = json.loads(ruta.read_text(encoding="utf-8"))
    cod = d["codigo"]
    if (solo and cod not in solo) or cod in excluir:
        continue
    if Cotizacion.objects.filter(configuracion=configuracion, numero_cotizacion=cod).exists():
        omitidas += 1
        continue
    try:
        with transaction.atomic():
            cliente = Cliente.objects.get(uuid=uuid_por_codigo[cod])
            h = d["cabecera"]
            fecha = date.fromisoformat(h["fecha_emision"]) if h["fecha_emision"] else date.today()
            # Modo lineas (decision del usuario 2026-10-24, opcion B): el ERP no puede representar el
            # regimen de IVA/AIU del Excel; se cargan AIU/IVA de cabecera en 0 y cada concepto del
            # resumen del Excel como una linea de texto, para que el total coincida con el Excel.
            modo_lineas = cod in modo_lineas_codigos
            cero = "0.00"
            datos = {
                "fecha_emision": fecha,
                "tipo_cotizacion": h["tipo_cotizacion"],
                "iva_porcentaje": cero if modo_lineas else h["iva_porcentaje"],
                "porcentaje_aiu_admin": cero if modo_lineas else h["porcentaje_aiu_admin"],
                "porcentaje_aiu_imprevistos": cero
                if modo_lineas
                else h["porcentaje_aiu_imprevistos"],
                "porcentaje_aiu_utilidad": cero if modo_lineas else h["porcentaje_aiu_utilidad"],
            }
            codigo_unico = CotizacionService.generar_codigo_unico(configuracion.id)
            cot = CotizacionCRUDService.create_cotizacion(
                cliente=cliente,
                configuracion=configuracion,
                numero_cotizacion=cod,
                codigo_unico=codigo_unico,
                estado=Cotizacion.Estado.BORRADOR,
                **CotizacionService._build_header_fields(configuracion, datos),
            )
            items = [
                {
                    "tipo_item": i["tipo_item"],
                    "descripcion": i["descripcion"],
                    "marca": i["marca"],
                    "referencia": i["referencia"],
                    "unidad": i["unidad"],
                    "cantidad": Decimal(i["cantidad"]),
                    "costo_unitario": Decimal(i["costo_unitario"]),
                    "porcentaje_utilidad": Decimal(i["porcentaje_utilidad"]),
                    "orden": i["orden"],
                }
                for i in d["items"]
            ]
            if modo_lineas:
                for n, lin in enumerate(d["resumen_lineas"], start=len(items) + 1):
                    items.append(
                        {
                            "tipo_item": "SERVICIO",
                            "descripcion": lin["concepto"],
                            "marca": "",
                            "referencia": "",
                            "unidad": "UND",
                            "cantidad": Decimal("1"),
                            "costo_unitario": Decimal(lin["valor"]),
                            "porcentaje_utilidad": Decimal("0"),
                            "orden": n,
                        }
                    )
            CotizacionService._sync_items(cot, items)
            CotizacionService.calcular_totales(cot.id)
            cot.refresh_from_db()
        creadas += 1
        te = d["_excel"]["total"]
        filas.append(
            {
                "codigo": cod,
                "items": cot.items.count(),
                "total_erp": cot.total_con_impuestos,
                "total_excel": te,
                "diferencia": cot.total_con_impuestos - Decimal(te)
                if te not in ("None", "")
                else "",
                "fecha_sin_dato": "" if h["fecha_emision"] else "SI",
                "error": "",
            }
        )
    except Exception as exc:  # una cotizacion defectuosa no debe frenar el resto
        fallidas += 1
        filas.append({"codigo": cod, "error": f"{type(exc).__name__}: {exc}"[:200]})

campos = ["codigo", "items", "total_erp", "total_excel", "diferencia", "fecha_sin_dato", "error"]
with (dir_json.parent / "carga_resultado.csv").open("w", encoding="utf-8-sig", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=campos)
    w.writeheader()
    w.writerows(filas)
print(f"creadas: {creadas} | omitidas (ya existian): {omitidas} | fallidas: {fallidas}")
print(
    f"en BD ahora: cotizaciones={Cotizacion.objects.count()} items={sum(c.items.count() for c in Cotizacion.objects.all())}"
)
