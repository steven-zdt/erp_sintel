from django.db import migrations
from django.db.models.functions import Lower


def emails_en_minusculas(apps, schema_editor):
    User = apps.get_model("usuarios", "User")
    vistos: dict[str, str] = {}
    for pk, email in User.objects.order_by("pk").values_list("pk", "email"):
        clave = (email or "").strip().lower()
        if clave in vistos:
            raise RuntimeError(
                f"Hay dos usuarios con el mismo email sin distinguir mayusculas ({vistos[clave]!r} y "
                f"{email!r}): unificalos o cambia uno antes de migrar."
            )
        vistos[clave] = email
    User.objects.exclude(email=Lower("email")).update(email=Lower("email"))


class Migration(migrations.Migration):
    dependencies = [("usuarios", "0001_initial")]

    operations = [migrations.RunPython(emails_en_minusculas, migrations.RunPython.noop)]
