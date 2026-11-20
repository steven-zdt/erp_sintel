"""Completa la lectura de los F-2593 ya cargados: hoja 2 (ICA, casillas 84-90 y 95-105) y valores a pagar 77-79.

Relee el PDF guardado de cada `DeclaracionDian` F-2593 con el lector actual (`services/declaraciones_dian/f2593.py`)
y SOLO AGREGA claves que falten en `detalle["ica"]` y en `valores`. Nunca cambia un valor ya leido ni borra nada:
la declaracion es el rastro de lo presentado. Si un valor nuevo contradice uno existente, lo reporta y no lo toca.
Idempotente.

Uso (contenedor web, BD real; dry-run primero):
    docker compose exec -T web python scripts/djrun.py --revertir scripts/completar_ica_f2593.py
    docker compose exec -T web python scripts/djrun.py scripts/completar_ica_f2593.py
"""

from apps.empresa.models import DeclaracionDian
from services.declaraciones_dian import leer_f2593

cambios = 0
for d in DeclaracionDian.objects.filter(formulario="F-2593").order_by("anio", "periodo"):
    with d.archivo.open("rb") as fh:
        lectura = leer_f2593(fh.read())
    if lectura.get("numero_formulario") and lectura["numero_formulario"] != d.numero_formulario:
        print(f"[OMITE] {d}: el PDF guardado es el formulario {lectura['numero_formulario']}")
        continue

    detalle = dict(d.detalle or {})
    ica = dict(detalle.get("ica") or {})
    valores = dict(d.valores or {})
    agregados = []
    for destino, nuevos, etiqueta in (
        (ica, lectura.get("ica") or {}, "ica"),
        (valores, lectura["valores"], "valores"),
    ):
        for clave, valor in nuevos.items():
            if clave not in destino:
                destino[clave] = valor
                agregados.append(f"{etiqueta}.{clave}={valor}")
            elif str(destino[clave]) != str(valor):
                print(
                    f"[DIFIERE] {d} {etiqueta}.{clave}: guardado={destino[clave]} PDF={valor} (no se toca)"
                )
    if agregados:
        detalle["ica"] = ica
        d.detalle = detalle
        d.valores = valores
        d.save(update_fields=["detalle", "valores", "updated_at"])
        cambios += 1
        print(f"[COMPLETA] {d}: {', '.join(agregados)}")
    else:
        print(f"[OK] {d}: nada que agregar")

print(f"\nDeclaraciones completadas: {cambios}")
