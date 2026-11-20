import uuid

from django.db import migrations, models


def poblar_uuid(apps, schema_editor):
    Dato = apps.get_model("empresa", "DatoContadorF2593")
    for d in Dato.objects.all():
        d.uuid = uuid.uuid4()
        d.save(update_fields=["uuid"])


class Migration(migrations.Migration):
    dependencies = [("empresa", "0009_municipio_prestacion_y_datos_f2593")]

    operations = [
        migrations.AddField(
            model_name="datocontadorf2593",
            name="uuid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, null=True),
        ),
        migrations.RunPython(poblar_uuid, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="datocontadorf2593",
            name="uuid",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
