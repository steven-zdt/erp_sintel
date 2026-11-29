from math import ceil

from django import forms
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm

from apps.usuarios import intentos


class AvisoDeBloqueo:
    """Dice que el acceso esta bloqueado en vez de "credenciales incorrectas" (exista o no la cuenta)."""

    def get_invalid_login_error(self):
        segundos = intentos.segundos_restantes(self.cleaned_data.get("username") or "")
        if not segundos:
            return super().get_invalid_login_error()
        minutos = ceil(segundos / 60)
        return forms.ValidationError(
            f"Acceso bloqueado por {intentos.MAX_INTENTOS} intentos fallidos. Se libera solo en "
            f"{minutos} {'minuto' if minutos == 1 else 'minutos'}; el administrador puede desbloquearlo antes.",
            code="acceso_bloqueado",
        )


class LoginForm(AvisoDeBloqueo, AuthenticationForm):
    """Login con email o usuario; widgets con clases de Bootstrap."""

    username = forms.CharField(
        label="Email o usuario",
        widget=forms.TextInput(
            attrs={"autofocus": True, "class": "form-control", "autocomplete": "username"}
        ),
    )
    password = forms.CharField(
        label="Contraseña",
        strip=False,
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "autocomplete": "current-password"}
        ),
    )


class AdminLoginForm(AvisoDeBloqueo, AdminAuthenticationForm):
    """El mismo aviso en /admin/."""
