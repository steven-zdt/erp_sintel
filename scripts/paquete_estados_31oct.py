"""Genera y verifica el paquete de estados financieros al 31-oct-2026 (corte intermedio real del plan v2).

Imprime los controles de aceptacion del plan (seccion 7.1) y deja el PDF y el XLSX en reportes_estados/.

Uso (contenedor web, BD real):
    docker compose exec -T web python scripts/djrun.py scripts/paquete_estados_31oct.py
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

from apps.contabilidad.services import estados_financieros as ef
from apps.contabilidad.services import estados_financieros_export as export

CORTE = date(2026, 10, 31)
INICIO = date(2026, 1, 1)
CERO = Decimal("0")
SALIDA = Path("/app/reportes_estados")


def money(v) -> str:
    return f"{v:>18,.2f}" if v is not None else " " * 18


esf = ef.situacion_financiera(CORTE)
er = ef.estado_resultados(INICIO, CORTE)
ecp = ef.cambios_patrimonio(INICIO, CORTE)
flujo = ef.flujo_efectivo(INICIO, CORTE)
notas = ef.notas_estados_financieros(CORTE)

tot = esf["totales"]
activo = tot["total_activos"]["valor"]
patrimonio = tot["total_patrimonio"]["valor"]
nota10 = next(n for n in notas["notas"] if n["numero"] == 10)["total"]["valor"]
nota11 = next(n for n in notas["notas"] if n["numero"] == 11)["total"]["valor"]
resultado = er["utilidad_neta"]
ecp_final = next(f for f in ecp["filas"] if f["clave"] == "saldo_final")["total"]

print("=" * 96)
print(f"ESTADOS FINANCIEROS INTERMEDIOS AL {CORTE} (periodo {INICIO} a {CORTE})")
print("=" * 96)
print("\nESTADO DE SITUACION FINANCIERA")
for seccion in esf["secciones"]:
    print(f"  {seccion['etiqueta'].upper()}")
    for linea in seccion["lineas"]:
        if linea["valor"]:
            print(f"      {linea['etiqueta']:<46} {money(linea['valor'])}")
print(f"  {'TOTAL ACTIVOS':<50} {money(activo)}")
print(f"  {'TOTAL PASIVOS MAS PATRIMONIO':<50} {money(tot['total_pasivos_patrimonio']['valor'])}")

print("\nESTADO DE RESULTADOS")
for linea in er["lineas"]:
    if linea["valor"]:
        print(f"      {linea['etiqueta']:<46} {money(linea['valor'])}")

print("\nESTADO DE CAMBIOS EN EL PATRIMONIO")
for f in ecp["filas"]:
    print(f"      {f['etiqueta']:<46} {money(f['total'])}")
    for d in f.get("detalle", []):
        print(f"          {d['numero']:<22} {money(d['total'])}  {d['descripcion'][:44]}")

print("\nESTADO DE FLUJOS DE EFECTIVO")
for act in flujo["actividades"]:
    for linea in act["lineas"]:
        if linea["valor"]:
            print(f"      {linea['etiqueta']:<46} {money(linea['valor'])}")
    print(f"    {act['total']['etiqueta']:<48} {money(act['total']['valor'])}")
for clave in ("flujo_neto", "efectivo_inicial", "efectivo_final"):
    r = flujo["resumen"][clave]
    print(f"      {r['etiqueta']:<46} {money(r['valor'])}")
for nm in flujo["no_monetarias"]:
    print(f"      [no monetaria] {nm['etiqueta'][:40]:<40} {money(nm['valor'])}")

print("\n" + "=" * 96)
print("CONTROLES DE ACEPTACION (plan v2, seccion 7.1)")
print("=" * 96)
controles = [
    ("Activos = pasivos + patrimonio", esf["verificacion"]["cuadra"]),
    ("Total de Nota 10 = patrimonio del balance", nota10 == patrimonio),
    (
        "Resultado del ER = resultado del periodo en el ECP",
        next(f for f in ecp["filas"] if f["clave"] == "resultado_periodo")["total"] == resultado,
    ),
    ("Resultado del ER = total de Nota 11", nota11 == resultado),
    ("Patrimonio final del ECP = patrimonio del balance", ecp_final == patrimonio),
    ("Flujo neto = variacion real del efectivo", flujo["verificacion"]["cuadra"]),
    (
        "Ajustes de apertura desglosados por comprobante",
        bool(next(f for f in ecp["filas"] if f["clave"] == "ajustes_apertura")["detalle"]),
    ),
    ("ECP cuadra con activos menos pasivos", ecp["verificacion"]["cuadra"]),
]
for etiqueta, ok in controles:
    print(f"  [{'OK' if ok else 'NO'}] {etiqueta}")

print(f"\n  Nota 10 {money(nota10)}  vs patrimonio del balance {money(patrimonio)}")
print(f"  Nota 11 {money(nota11)}  vs resultado del ER        {money(resultado)}")
print(f"  ECP final {money(ecp_final)}")

SALIDA.mkdir(exist_ok=True)
for formato in ("pdf", "xlsx"):
    contenido, nombre, _tipo = export.exportar(CORTE, formato)
    destino = SALIDA / f"Estados_financieros_{CORTE}.{formato}"
    destino.write_bytes(contenido)
    print(f"\n[GENERADO] {destino} ({len(contenido):,} bytes)")
