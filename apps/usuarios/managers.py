from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import IntegrityError, transaction
from django.utils.text import slugify


class UserManager(DjangoUserManager):
    """
    Genera el username desde el email cuando no se proporciona.

    Si hay colision agrega sufijo incremental: user, user2, user3, ...
    Los superusuarios reciben rol ADMIN por defecto.
    """

    def _unique_username(self, email: str) -> str:
        base = slugify(email.split("@")[0].lower()) or "user"
        username, i = base, 1
        while self.model.objects.filter(username=username).exists():
            i += 1
            username = f"{base}{i}"
        return username

    def _create_user(self, username, email, password, **extra_fields):
        if not email:
            raise ValueError("El email es obligatorio.")
        email = self.normalize_email(email).lower()
        if username:
            return super()._create_user(username, email, password, **extra_fields)
        # Dos altas simultaneas pueden elegir el mismo username libre: se reintenta con el siguiente.
        for _ in range(5):
            try:
                with transaction.atomic():
                    return super()._create_user(
                        self._unique_username(email), email, password, **extra_fields
                    )
            except IntegrityError:
                if self.model.objects.filter(email__iexact=email).exists():
                    raise
        return super()._create_user(self._unique_username(email), email, password, **extra_fields)

    def create_user(self, username=None, email=None, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(username, email, password, **extra_fields)

    def create_superuser(self, username=None, email=None, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("rol", "ADMIN")
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(username, email, password, **extra_fields)
