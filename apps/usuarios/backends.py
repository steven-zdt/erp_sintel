"""
Backend de autenticacion: acepta email o username como identificador.

Lo usan el login web (LoginView) y el endpoint JWT (TokenObtainPairView).
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from apps.usuarios import intentos


class EmailOrUsernameBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if not username or password is None:
            return None

        User = get_user_model()
        identificador = username.strip()
        if intentos.bloqueado(identificador):
            # Sin comprobar la contrasena: ni siquiera la correcta entra durante el bloqueo.
            return None
        campo = "email__iexact" if "@" in identificador else "username__iexact"
        user = User._default_manager.filter(**{campo: identificador}).first()
        if user is None:
            # Mitiga timing attacks igual que ModelBackend.
            User().set_password(password)
            intentos.registrar_fallo(identificador)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            intentos.reiniciar(identificador)
            return user
        intentos.registrar_fallo(identificador)
        return None
