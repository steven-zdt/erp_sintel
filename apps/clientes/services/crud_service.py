import logging

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from rest_framework.exceptions import ValidationError

from ..models import Cliente, ContactoCliente

logger = logging.getLogger(__name__)


class ClienteCRUDService:
    """Atomic database mutations for Cliente."""

    @staticmethod
    @transaction.atomic
    def create_cliente(data: dict) -> Cliente:
        """Creates a new client record safely."""
        try:
            return Cliente.objects.create(**data)
        except IntegrityError as e:
            if "uniq_doc_cliente" in str(e):
                raise ValidationError(
                    {
                        "numero_documento": [
                            "Ya existe un cliente con este documento."
                        ]
                    }
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def update_cliente(cliente: Cliente, data: dict) -> Cliente:
        """Updates an existing client record."""
        for field, value in data.items():
            setattr(cliente, field, value)
        try:
            cliente.save()
            return cliente
        except IntegrityError as e:
            if "uniq_doc_cliente" in str(e):
                raise ValidationError(
                    {
                        "numero_documento": [
                            "Ya existe otro cliente con este documento."
                        ]
                    }
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def delete_cliente(cliente: Cliente):
        """Deletes a client only if inactive."""
        if cliente.activo:
            raise ValidationError(
                {"detail": "No se puede eliminar un cliente activo. Inactívelo primero."}
            )
        try:
            cliente.delete()
        except ProtectedError as e:
            modelos = ", ".join({obj.__class__.__name__ for obj in e.protected_objects})
            raise ValidationError(
                {
                    "detail": f"No se puede eliminar el cliente porque tiene registros vinculados: {modelos}."
                }
            ) from e


class ContactoCRUDService:
    """Atomic database mutations for ContactoCliente."""

    @staticmethod
    @transaction.atomic
    def create_contacto(data: dict) -> ContactoCliente:
        try:
            return ContactoCliente.objects.create(**data)
        except IntegrityError as e:
            if "uniq_contacto_cliente_email" in str(e):
                raise ValidationError(
                    {"email": ["Ya existe un contacto con este email para este cliente."]}
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def update_contacto(contacto: ContactoCliente, data: dict) -> ContactoCliente:
        for field, value in data.items():
            setattr(contacto, field, value)
        try:
            contacto.save()
            return contacto
        except IntegrityError as e:
            if "uniq_contacto_cliente_email" in str(e):
                raise ValidationError(
                    {"email": ["Ya existe otro contacto con este email para este cliente."]}
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def delete_contacto(contacto: ContactoCliente):
        contacto.delete()


class CarteraCRUDService:
    """Atomic database mutations for Cartera."""

    @staticmethod
    @transaction.atomic
    def create_cartera(data: dict):
        from ..models import Cartera

        try:
            return Cartera.objects.create(**data)
        except IntegrityError as e:
            if "uniq_cartera_factura_cliente" in str(e):
                raise ValidationError(
                    {
                        "numero_factura": [
                            "Ya existe este numero de factura registrado para este cliente."
                        ]
                    }
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def update_cartera(cartera, data: dict):
        for field, value in data.items():
            setattr(cartera, field, value)
        try:
            cartera.save()
            return cartera
        except IntegrityError as e:
            if "uniq_cartera_factura_cliente" in str(e):
                raise ValidationError(
                    {
                        "numero_factura": [
                            "Ya existe otro registro con este numero de factura para este cliente."
                        ]
                    }
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def delete_cartera(cartera):
        try:
            cartera.delete()
        except ProtectedError as e:
            modelos = ", ".join({obj.__class__.__name__ for obj in e.protected_objects})
            raise ValidationError(
                {
                    "detail": f"No se puede eliminar el registro de cartera porque tiene registros vinculados: {modelos}."
                }
            ) from e


class ClienteCuentaBancariaCRUDService:
    """Atomic database mutations for ClienteCuentaBancaria (LOOP 7, PLAN_BANCOS)."""

    @staticmethod
    @transaction.atomic
    def create_cuenta(data: dict):
        from ..models import ClienteCuentaBancaria

        try:
            return ClienteCuentaBancaria.objects.create(**data)
        except IntegrityError as e:
            if "uniq_cuenta_bancaria_cliente" in str(e):
                raise ValidationError(
                    {
                        "numero_cuenta": [
                            "Ya existe una cuenta bancaria registrada con este numero."
                        ]
                    }
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def update_cuenta(cuenta, data: dict):
        for field, value in data.items():
            setattr(cuenta, field, value)
        try:
            cuenta.save()
            return cuenta
        except IntegrityError as e:
            if "uniq_cuenta_bancaria_cliente" in str(e):
                raise ValidationError(
                    {
                        "numero_cuenta": [
                            "Ya existe otra cuenta bancaria registrada con este numero."
                        ]
                    }
                ) from e
            raise e

    @staticmethod
    @transaction.atomic
    def delete_cuenta(cuenta):
        cuenta.delete()
