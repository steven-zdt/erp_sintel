"""
Solo lectura: prepara los F-2593 (anticipo bimestral del Regimen SIMPLE) de un ano para presentarlos en MUISCA.

Por cada bimestre cerrado calcula el borrador con `borradores_dian.borrador_f2593` (la UNICA formula, la misma de la
pantalla DIAN) y lo deja en JSON con casillas, origen de cada valor, avisos, palancas y comparacion con lo ya
presentado. Agrega el estado de la conciliacion DIAN del ano y las facturas del periodo que no cuentan.

Uso (contenedor web):  python scripts/djrun.py --revertir scripts/preparar_f2593_anio.py 2026 [ruta_salida.json]
"""

import json
import sys
from datetime import date

from django.apps import apps as django_apps
from django.db.models import Count

from apps.empresa.services.borradores_dian import borrador_f2593, rango_bimestre
from apps.empresa.services.liquidacion_dian import como_json

anio = int(sys.argv[1])
salida = sys.argv[2] if len(sys.argv) > 2 else f"/tmp/f2593_{anio}.json"
hoy = date.today()

Declaracion = django_apps.get_model("empresa", "DeclaracionDian")
Factura = django_apps.get_model("facturas", "Factura")
Conciliacion = django_apps.get_model("facturas", "ConciliacionDian")
Linea = django_apps.get_model("facturas", "ConciliacionDianLinea")

presentadas = list(
    Declaracion.objects.filter(formulario="F-2593")
    .order_by("anio", "periodo")
    .values("anio", "periodo", "numero_formulario", "fecha_pago", "tarifa")
)

bimestres = []
for b in range(1, 7):
    inicio, fin = rango_bimestre(anio, b)
    if fin >= hoy:
        bimestres.append({"periodo": b, "estado": "ABIERTO", "fecha_fin": fin.isoformat()})
        continue
    borrador = borrador_f2593(anio, b)
    facturas = Factura.objects.filter(fecha_emision__date__range=(inicio, fin))
    borrador["facturas_periodo"] = list(
        facturas.values("naturaleza", "tipo", "estado").annotate(n=Count("id")).order_by()
    )
    borrador["facturas_no_aceptadas"] = list(
        facturas.exclude(estado="ACEPTADA").values_list("numero", "naturaleza", "estado")
    )
    bimestres.append(borrador)

conciliaciones = list(
    Conciliacion.objects.order_by("-created_at").values(
        "uuid", "created_at", "periodo_inicio", "periodo_fin", "cobertura", "conteos", "estado"
    )[:5]
)
lineas_abiertas = list(
    Linea.objects.filter(
        estado__in=["POR_REVISAR", "CONFLICTO"], conciliacion__periodo_inicio__year=anio
    )
    .values("conciliacion__uuid", "regla", "estado", "identidad", "mensaje", "diferencias")
    .order_by("regla")[:200]
)

datos = {
    "generado": hoy.isoformat(),
    "anio": anio,
    "presentadas": presentadas,
    "bimestres": bimestres,
    "conciliaciones_recientes": conciliaciones,
    "conciliacion_lineas_abiertas": lineas_abiertas,
}
with open(salida, "w", encoding="utf-8") as fh:
    json.dump(como_json(datos), fh, ensure_ascii=False, indent=1, default=str)
print(f"OK {salida}")
for b in bimestres:
    if b.get("estado") == "ABIERTO":
        print(f"bimestre {b['periodo']}: abierto (cierra {b['fecha_fin']})")
        continue
    cas = {c["casilla"]: c["valor"] for s in b["secciones"] for c in s["casillas"]}
    print(
        f"bimestre {b['periodo']}: ingresos(39)={cas.get(39)} tarifa(36)={cas.get(36)} anticipo(56)={cas.get(56)} "
        f"ICA(76)={cas.get(76)} IVA(74)={cas.get(74)} total={b['total_a_pagar']} arrastre={b['arrastres']['fuente']} "
        f"avisos={len(b['avisos'])}"
    )
print("presentadas:", [(p["anio"], p["periodo"]) for p in presentadas])
print("lineas de conciliacion abiertas del ano:", len(lineas_abiertas))
