"""
Lista los accesos bloqueados por intentos fallidos y los desbloquea.

    manage.py desbloquear_acceso                      # lista los bloqueados
    manage.py desbloquear_acceso ana@sintel.co        # desbloquea la cuenta (por su email y por su usuario)
    manage.py desbloquear_acceso --todos
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from apps.usuarios import intentos
from apps.usuarios.models import AccesoFallido


class Command(BaseCommand):
    help = "Lista y desbloquea accesos bloqueados por intentos fallidos de inicio de sesion."

    def add_arguments(self, parser):
        parser.add_argument("identificadores", nargs="*", help="Email o usuario a desbloquear.")
        parser.add_argument("--todos", action="store_true", help="Desbloquea todos.")

    def handle(self, *args, identificadores, todos, **options):
        if todos and identificadores:
            raise CommandError("Indique identificadores o --todos, no ambos.")
        if todos:
            cuantos, _ = AccesoFallido.objects.all().delete()
            self.stdout.write(self.style.SUCCESS(f"Desbloqueados todos ({cuantos} registros)."))
            return
        if not identificadores:
            self._listar()
            return
        User = get_user_model()
        for identificador in identificadores:
            # La misma cuenta pudo bloquearse escribiendo el email o el usuario: se liberan los dos.
            usuario = User.objects.filter(
                Q(email__iexact=identificador) | Q(username__iexact=identificador)
            ).first()
            claves = {identificador} | ({usuario.email, usuario.username} if usuario else set())
            estaba = any(intentos.bloqueado(clave) for clave in claves if clave)
            for clave in claves:
                if clave:
                    intentos.reiniciar(clave)
            if estaba:
                self.stdout.write(self.style.SUCCESS(f"{identificador}: desbloqueado."))
            else:
                self.stdout.write(f"{identificador}: no estaba bloqueado.")
            if usuario is None:
                self.stdout.write(self.style.WARNING(f"{identificador}: no hay ningun usuario."))
            elif not usuario.is_active:
                self.stdout.write(self.style.WARNING(f"{identificador}: la cuenta esta inactiva."))

    def _listar(self):
        filas = list(intentos.bloqueados())
        if not filas:
            self.stdout.write("No hay accesos bloqueados.")
            return
        for fila in filas:
            hasta = timezone.localtime(fila.bloqueado_hasta).strftime("%Y-%m-%d %H:%M")
            self.stdout.write(
                f"{fila.identificador}: {fila.fallos} fallos, bloqueado hasta {hasta}"
            )
