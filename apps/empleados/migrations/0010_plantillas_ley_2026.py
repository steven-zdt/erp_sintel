"""Plantillas de liquidacion al dia con la ley de 2026 (nueva version de cada plantilla activa).

La plantilla es el marco de referencia de TODOS los tipos de liquidacion (prima, cesantias,
vacaciones y definitiva): porcentajes, dias base, que entra en cada base y las reglas de conteo
salen de ella, no del codigo. Cada plantilla activa pasa a una version nueva con los valores
explicitos para que se vean y se editen en la UI:
- SMMLV 2026 = $1.750.905 (Decreto 1470 de 2025);
- febrero cuenta como mes de 30 dias, auxilio de transporte en los dias pendientes;
- vacaciones tomadas en dias habiles (CST art. 186);
- prima: descuento de licencias no remuneradas y prima extralegal (en cero hasta que se pacte).

La version anterior queda como historial (inactiva) y los contratos que la usaban pasan a la nueva;
las liquidaciones ya hechas conservan su copia. Idempotente.
"""

import copy
import datetime

from django.db import migrations

SMMLV_2026 = 1750905


def sembrar(apps, schema_editor):
    Plantilla = apps.get_model("empleados", "PlantillaLiquidacion")
    Contrato = apps.get_model("empleados", "Contrato")
    for vieja in Plantilla.objects.filter(activa=True):
        if "febrero_30" in (vieja.parametros or {}).get("general", {}):
            continue  # ya esta al dia
        parametros = copy.deepcopy(vieja.parametros or {})
        parametros.setdefault("general", {}).update(
            {"smlmv": SMMLV_2026, "febrero_30": True, "auxilio_dias_pendientes": True}
        )
        prima = parametros.setdefault("prima", {})
        for clave, valor in (
            ("descontar_no_remunerados", True),
            ("extralegal_dias", 0),
            ("extralegal_pct", 0),
            ("extralegal_valor", 0),
        ):
            prima.setdefault(clave, valor)
        parametros.setdefault("vacaciones", {}).setdefault("tomados_en_habiles", True)

        vieja.activa = False
        vieja.save(update_fields=["activa"])
        nueva = Plantilla.objects.create(
            nombre=vieja.nombre,
            version=vieja.version + 1,
            descripcion=(
                (vieja.descripcion + " " if vieja.descripcion else "")
                + "Actualizada a la ley de 2026 (SMMLV $1.750.905, Decreto 1470/2025)."
            ),
            ambito=vieja.ambito,
            parametros=parametros,
            activa=True,
            vigente_desde=datetime.date(2026, 1, 1),
        )
        for contrato in Contrato.objects.filter(plantilla_id=vieja.id):
            contrato.plantilla = nueva
            contrato.plantilla_snapshot = {
                "uuid": str(nueva.uuid),
                "nombre": nueva.nombre,
                "version": nueva.version,
                "ambito": nueva.ambito,
                "parametros": nueva.parametros,
            }
            contrato.save(update_fields=["plantilla", "plantilla_snapshot"])


class Migration(migrations.Migration):
    dependencies = [("empleados", "0009_prima_servicios_en_nomina")]

    operations = [migrations.RunPython(sembrar, migrations.RunPython.noop)]
