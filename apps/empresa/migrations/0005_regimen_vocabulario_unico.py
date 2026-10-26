"""Unifica el vocabulario del regimen tributario de la empresa con el de Cliente y Proveedor.

Antes: NO_RESPONDE / SIMPLIFICADO / COMUN. Ahora: NO_RESP / SIMPLE / ORDINARIO (decision del usuario, 2026-10-24).
Si la empresa tiene su RUT cargado, el regimen sale de sus responsabilidades (47 -> SIMPLE, 48 -> ORDINARIO, si no NO_RESP);
si no, se traduce el valor historico (COMUN -> ORDINARIO y queda como responsable de IVA, que es lo que ese valor significaba
para Ventas; SIMPLIFICADO -> SIMPLE; el resto -> NO_RESP).
"""

from django.db import migrations, models

HISTORICO = {"COMUN": "ORDINARIO", "SIMPLIFICADO": "SIMPLE", "NO_RESPONDE": "NO_RESP"}
INVERSO = {"ORDINARIO": "COMUN", "SIMPLE": "SIMPLIFICADO", "NO_RESP": "NO_RESPONDE"}


def _desde_rut(datos):
    codigos = {r.get("codigo") for r in (datos or {}).get("responsabilidades", [])}
    if "47" in codigos:
        return "SIMPLE"
    return "ORDINARIO" if "48" in codigos else "NO_RESP"


def al_vocabulario_nuevo(apps, schema_editor):
    Empresa = apps.get_model("empresa", "Empresa")
    for e in Empresa.objects.all():
        if e.datos_rut:
            nuevo = _desde_rut(e.datos_rut)
        else:
            nuevo = HISTORICO.get((e.regimen_tributario or "").upper(), "NO_RESP")
            if (e.regimen_tributario or "").upper() == "COMUN":
                e.responsable_iva = True
        if nuevo != e.regimen_tributario or e.responsable_iva:
            e.regimen_tributario = nuevo
            # update() evita Empresa.save(), que corre full_clean() sobre un modelo historico incompleto
            Empresa.objects.filter(pk=e.pk).update(
                regimen_tributario=nuevo, responsable_iva=e.responsable_iva
            )


def al_vocabulario_viejo(apps, schema_editor):
    Empresa = apps.get_model("empresa", "Empresa")
    for e in Empresa.objects.all():
        Empresa.objects.filter(pk=e.pk).update(
            regimen_tributario=INVERSO.get(e.regimen_tributario, "NO_RESPONDE")
        )


class Migration(migrations.Migration):
    dependencies = [
        ("empresa", "0004_identificacion_rut"),
    ]

    operations = [
        migrations.AlterField(
            model_name="empresa",
            name="regimen_tributario",
            field=models.CharField(
                blank=True,
                choices=[
                    ("ORDINARIO", "Régimen Ordinario"),
                    ("SIMPLE", "Régimen Simple"),
                    ("NO_RESP", "No responsable de IVA"),
                ],
                default="NO_RESP",
                max_length=50,
                verbose_name="Regimen Tributario",
            ),
        ),
        migrations.RunPython(al_vocabulario_nuevo, al_vocabulario_viejo),
    ]
