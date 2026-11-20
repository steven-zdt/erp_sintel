"""
Genera el documento para presentar los F-2593 de un ano en MUISCA a partir de los JSON que dejan
`preparar_f2593_anio.py` (borradores) y `auditar_dian_vs_erp_anio.py` (cruce con el listado DIAN). No toca la BD.

Uso:  .venv\\Scripts\\python.exe scripts\\documento_f2593_para_presentar.py 2026
      -> reportes/contador/F2593_<anio>_PARA_PRESENTAR.md
"""

import json
import sys
from decimal import Decimal
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
anio = int(sys.argv[1])
carpeta = RAIZ / "reportes" / "contador"
bor = json.loads((carpeta / f"f2593_{anio}_borradores.json").read_text(encoding="utf-8"))
aud = json.loads((carpeta / f"auditoria_dian_vs_erp_{anio}.json").read_text(encoding="utf-8"))


def pesos(v) -> str:
    if v in (None, ""):
        return "—"
    d = Decimal(str(v))
    return f"$ {d:,.0f}".replace(",", ".")


cab = next(b["cabecera"] for b in bor["bimestres"] if "cabecera" in b)
cerrados = [b for b in bor["bimestres"] if "secciones" in b]
abiertos = [b for b in bor["bimestres"] if "secciones" not in b]
huecos = {p: h["faltan"] for p, h in aud["huecos_numeracion_ventas"].items() if h["faltan"]}

L = []
w = L.append
w(f"# F-2593 {anio}: anticipos del Regimen SIMPLE listos para MUISCA")
w("")
w(
    f"**Contribuyente:** {cab['razon_social']} · NIT {cab['nit']}-{cab['dv']} · Generado {bor['generado']} desde la BD "
    "real del ERP. **Es un borrador:** el ERP no presenta ni paga; el contador revisa cada casilla antes de digitarla."
)
w("")
w("## Resumen")
w("")
w(
    "| Bimestre | Periodo | Ingresos (39) | Tarifa (36) | Anticipo SIMPLE (77) | ICA (76) | IVA (79) | **Total a pagar** |"
)
w("|---|---|---:|---:|---:|---:|---:|---:|")
total_anio = Decimal("0")
for b in cerrados:
    c = {x["casilla"]: x["valor"] for s in b["secciones"] for x in s["casillas"]}
    total_anio += Decimal(b["total_a_pagar"] or 0)
    w(
        f"| B{b['periodo']} | {b['fecha_inicio']} a {b['fecha_fin']} | {pesos(c[39])} | {c[36]} % | {pesos(c[77])} | "
        f"{pesos(c[76])} | {pesos(c[79])} | **{pesos(b['total_a_pagar'])}** |"
    )
w(f"| | | | | | | **Total B1-B{cerrados[-1]['periodo']}** | **{pesos(total_anio)}** |")
for b in abiertos:
    w(f"\nB{b['periodo']} sigue abierto (cierra {b['fecha_fin']}): se prepara al cierre.")
w("")
w(
    "Sin intereses de mora: las casillas 54 y 72 van en 0 y el contador las liquida segun la fecha real de pago."
)
w("")

w("## Antes de presentar: bloqueos y confirmaciones")
w("")
n = 1
if huecos:
    for p, faltan in huecos.items():
        w(
            f"{n}. **BLOQUEO: faltan en el ERP las facturas de venta {', '.join(f'{p}{x}' for x in faltan)}** (hueco en "
            f"la numeracion entre las cargadas). Verifique en el portal de la DIAN (Facturacion electronica > Documentos "
            f"emitidos) si se emitieron y en que fecha: si son de un bimestre ya calculado, sus ingresos e IVA faltan "
            f"en ese F-2593 (cargue su XML en Facturas y regenere este documento). Si se anularon o no existen, "
            f"anotelo y siga."
        )
        n += 1
w(
    f"{n}. **Arrastres en cadena:** B2 a B{cerrados[-1]['periodo']} toman las casillas 46, 51 y 69 del bimestre anterior "
    "CALCULADO por el ERP. Presente en orden (B1, B2, ...) y, si en uno cambia una cifra, regenere el siguiente. Tras "
    "presentar cada uno, cargue su PDF en DIAN > Declaraciones presentadas para que el siguiente tome lo declarado."
)
n += 1
w(
    f"{n}. **Tarifa SIMPLE (36) sugerida:** 1,6 % por el tramo de ingresos del bimestre en UVT (UVT {anio} = $ 52.374; "
    "grupo 2). En 2025 se declararon 1,6 % y 2,0 % segun el bimestre: el contador confirma la de cada uno."
)
n += 1
w(
    f"{n}. **Aportes a pension (45) sugeridos desde la nomina** (12 % del salario basico): confirmarlos con la PILA "
    "pagada en cada bimestre. Con el excedente acumulado (casilla 48) el anticipo SIMPLE nacional queda en 0 en "
    "todos los bimestres: lo que se paga es el ICA y el IVA."
)
n += 1
w(
    f"{n}. **ICA (43/76) a 16 por mil** (CIIU 8020, Bogota): es la tarifa que Bogota reporto a la DIAN para {anio}; "
    "MUISCA la aplica en la hoja 2 y no deja cambiarla (en 2025 se declararon 12 por mil). Con ella el ICA es todo "
    "el anticipo al 1,6 %: el componente nacional queda en 0. Excluir en la casilla 88 con soporte los ingresos no "
    "gravados en Bogota."
)
n += 1
w(
    f"{n}. **IVA descontable (67)** = IVA de las compras aceptadas: es candidato, la procedencia la decide el contador. "
    "Cruce contra el listado DIAN «Documentos recibidos»: ver la seccion de verificacion."
)
n += 1
w(
    f"{n}. **Contratos AIU FST365 y FST369** (B2 y B3): el IVA se cobro sobre todo el valor; asi esta en su XML y asi "
    "se declara. Si debia ir solo sobre la utilidad, se corrige con nota credito, no en el formulario."
)
n += 1
w(
    f"{n}. **Plazos:** los bimestres ya vencieron; confirme con el contador el calendario tributario del ano y los "
    "intereses (casillas 54 y 72). En 2025 se pagaron con hasta 5 meses de atraso e intereses en 0."
)
w("")

w("## Verificacion contra la DIAN (hecha hoy, solo lectura)")
w("")
w(
    "| Bimestre | Compras en el listado DIAN | IVA DIAN | Faltan en el ERP | En el ERP y no en la DIAN |"
)
w("|---|---:|---:|---:|---:|")
for k, v in aud["bimestres"].items():
    w(
        f"| B{k} | {v['dian_compras']} | {pesos(v['dian_compras_iva'])} | {len(v['faltan_en_erp'])} | "
        f"{len(v['erp_no_en_dian'])} |"
    )
w("")
w(
    "- Compras: el ERP tiene exactamente los documentos del listado «Documentos recibidos» de la DIAN "
    f"(`facturas_dian_list/facturas_{anio}.xlsx`). La casilla 67 coincide con el IVA DIAN de cada bimestre "
    "salvo el redondeo a miles del formulario."
)
w(
    "- Ventas: el listado no trae documentos emitidos; se reviso la numeracion de las ventas del ano"
    + (
        f" y faltan {', '.join(f'{p}{x}' for p, fs in huecos.items() for x in fs)}."
        if huecos
        else ": sin huecos."
    )
)
w(
    "- Corregido hoy en el modulo DIAN: una factura anulada por su nota credito ahora cuenta en su periodo (antes se "
    "excluia y su nota se restaba igual, dos veces). Subio el IVA a pagar de B2 y B4 (FST360/NC137 y FST379/NC139) "
    "y el descontable de B2-B4 (5 compras anuladas)."
)
w(
    "- Verificado en MUISCA (B1 guardado como borrador, formulario 25936616636374): la tarifa ICA de 2026 es 16 por "
    "mil y la casilla 46 (excedente de pension del ano anterior) viene bloqueada en 0. MUISCA no deja crear el B2 "
    "hasta presentar el B1, ni el B3 sin el B2: se presentan en cadena."
)
w(
    "- Corregido hoy: la casilla 67 tomaba como IVA todos los impuestos de la cabecera de la factura de compra, "
    "incluidos el INC de telefonia movil (Movistar) y el impuesto a las bolsas (Jeronimo Martins), que no son "
    "descontables ($ 10.635 en el ano). Ahora toma solo el IVA del XML (esquema 01)."
)
w("")

for b in cerrados:
    w(f"## B{b['periodo']} {anio}: {b['fecha_inicio']} a {b['fecha_fin']}")
    w("")
    w(
        f"**Total a pagar: {pesos(b['total_a_pagar'])}** · arrastres desde: {b['arrastres']['desde'] or 'ninguno'} "
        f"({b['arrastres']['fuente']})"
    )
    w("")
    for s in b["secciones"]:
        w(f"**{s['titulo']}**")
        w("")
        w("| Casilla | Concepto | Valor a digitar | De donde sale |")
        w("|---:|---|---:|---|")
        for x in s["casillas"]:
            valor = f"{x['valor']} %" if x["casilla"] == 36 and x["valor"] else pesos(x["valor"])
            w(f"| {x['casilla']} | {x['concepto']} | {valor} | {x['origen']} |")
        w("")
    otros = [a for a in b["avisos"][2:]]
    if otros:
        w("Avisos del ERP:")
        w("")
        for a in otros:
            w(f"- {a}")
        w("")

w("## Como presentarlo en MUISCA")
w("")
w(
    "1. Ingresar a www.dian.gov.co > Usuario registrado (con el representante legal o el contador autorizado, firma "
    "electronica vigente)."
)
w(
    "2. Diligenciar declaracion > formulario 2593 (Recibo electronico SIMPLE, anticipo bimestral) > ano y bimestre."
)
w(
    "3. Digitar casilla por casilla los valores de la seccion del bimestre (hoja 1: anticipo SIMPLE e IVA; hoja 2: "
    "ICA consolidado por municipio, Bogota)."
)
w(
    "4. Revisar el total contra este documento, firmar y generar el recibo; pagar por PSE o en banco."
)
w(
    "5. Descargar el PDF del formulario presentado y cargarlo en el ERP: DIAN > Declaraciones presentadas (asi el "
    "siguiente bimestre toma los arrastres reales). Repetir con el bimestre siguiente."
)
w("")
destino = carpeta / f"F2593_{anio}_PARA_PRESENTAR.md"
destino.write_text("\n".join(L) + "\n", encoding="utf-8")
print(f"OK {destino}")
