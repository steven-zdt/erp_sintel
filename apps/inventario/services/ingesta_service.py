# apps/inventario/services/ingesta_service.py
# v3.10.4: Servicio de materializacion masiva e idempotente de catalogo (DT-INV-05)

from decimal import Decimal
from typing import Any

from django.db import transaction

from apps.inventario.models import (
    ActivoFijo,
    CategoriaItem,
    MovimientoInventario,
    Producto,
    Servicio,
)

from .business_service import KardexService


def materializar_inventario_desde_dto(dto: dict) -> tuple:
    """
    Materializa inventario desde DTO canonico del pipeline de documentos.

    Args:
        dto: DTO canonico con campos: tipo, codigo, nombre, categoria,
             precio_venta, stock_actual (solo productos), etc.

    Returns:
        Tuple (payload, status_code): 201 (creado), 200 (actualizado), 422 (error).
    """
    tipo = dto.get("tipo", "producto").lower()
    codigo = dto.get("codigo")
    nombre = dto.get("nombre")
    categoria_nombre = dto.get("categoria", "General")

    if not codigo or not nombre:
        return {
            "error": "missing_required_fields",
            "message": "Faltan campos obligatorios: codigo, nombre",
        }, 422

    try:
        with transaction.atomic():
            # SINTEL v3.5: Idempotencia Garantizada - Busqueda insensitiva manual
            categoria = (
                CategoriaItem.objects.filter(nombre__iexact=categoria_nombre)
                .only("id", "nombre", "aplicacion")
                .first()
            )

            if not categoria:
                categoria = CategoriaItem.objects.create(
                    nombre=categoria_nombre,
                    aplicacion=(
                        CategoriaItem.Aplicacion.PRODUCTO
                        if tipo == "producto"
                        else CategoriaItem.Aplicacion.SERVICIO
                        if tipo == "servicio"
                        else CategoriaItem.Aplicacion.ACTIVO
                    ),
                    descripcion="Auto-generada desde DTO",
                )

            if tipo == "producto":
                producto, created = Producto.objects.update_or_create(
                    codigo=codigo,
                    defaults={
                        "nombre": nombre,
                        "categoria": categoria,
                        "descripcion": dto.get("descripcion", ""),
                        "unidad": dto.get("unidad", "UND"),
                        "precio_venta": Decimal(str(dto.get("precio_venta", "0"))),
                        "costo_promedio": Decimal(str(dto.get("costo_promedio", "0"))),
                        "activo": True,
                    },
                )
                if created and dto.get("stock_actual"):
                    stock_inicial = Decimal(str(dto.get("stock_actual", "0")))
                    if stock_inicial > 0:
                        KardexService.registrar_movimiento(
                            producto_id=producto.id,
                            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                            cantidad=stock_inicial,
                            observaciones="Carga desde DTO",
                        )
                return {
                    "id": producto.id,
                    "codigo": producto.codigo,
                    "nombre": producto.nombre,
                    "created": created,
                }, 201 if created else 200

            elif tipo == "servicio":
                servicio, created = Servicio.objects.update_or_create(
                    codigo=codigo,
                    defaults={
                        "nombre": nombre,
                        "categoria": categoria,
                        "descripcion": dto.get("descripcion", ""),
                        "precio_venta": Decimal(str(dto.get("precio_venta", "0"))),
                        "activo": True,
                    },
                )
                return {
                    "id": servicio.id,
                    "codigo": servicio.codigo,
                    "nombre": servicio.nombre,
                    "created": created,
                }, 201 if created else 200

            elif tipo == "activo":
                activo, created = ActivoFijo.objects.update_or_create(
                    codigo=codigo,
                    defaults={
                        "nombre": nombre,
                        "categoria": categoria,
                        "descripcion": dto.get("descripcion", ""),
                        "costo_adquisicion": Decimal(str(dto.get("costo_adquisicion", "0"))),
                        "estado": dto.get("estado", ActivoFijo.Estado.ACTIVO),
                        "ubicacion": dto.get("ubicacion"),
                        "responsable": dto.get("responsable"),
                    },
                )
                return {
                    "id": activo.id,
                    "codigo": activo.codigo,
                    "nombre": activo.nombre,
                    "created": created,
                }, 201 if created else 200

            return {
                "error": "invalid_type",
                "message": f"Tipo invalido: {tipo}. Use 'producto', 'servicio' o 'activo'.",
            }, 422

    except Exception as e:
        return {
            "error": "materialization_error",
            "message": f"Error al materializar inventario: {str(e)}",
        }, 422


def materializar_carga_masiva_productos(lista_datos, usuario=None):
    """
    Recibe lista de dicts procesados por document_parser y los materializa en BD.

    Args:
        lista_datos: Lista de dicts [{'codigo': ..., 'nombre': ..., ...}].
        usuario: Usuario que realiza la carga (opcional).

    Returns:
        dict: Resumen (creados, actualizados, errores).
    """
    resumen: dict[str, Any] = {"creados": 0, "actualizados": 0, "errores": []}

    with transaction.atomic():
        for index, fila in enumerate(lista_datos):
            codigo = None
            try:
                codigo = fila.get("codigo")
                nombre = fila.get("nombre")
                categoria_nombre = fila.get("categoria")

                if not codigo or not nombre:
                    resumen["errores"].append(f"Fila {index + 1}: Falta codigo o nombre.")
                    continue

                existente = Producto.objects.filter(codigo__iexact=codigo).first()
                # Reingestar un producto existente solo actualiza lo que la fila trae: el costo
                # promedio lo mueve el Kardex y no se pisa; categoria/unidad/descripcion omitidas
                # se conservan (antes se reseteaban a "General"/"UND"/vacio/0).
                defaults = {"nombre": nombre, "activo": True}
                if categoria_nombre or existente is None:
                    categoria_nombre = categoria_nombre or "General"
                    # SINTEL v3.5: Idempotencia Garantizada - Busqueda insensitiva manual
                    categoria = (
                        CategoriaItem.objects.filter(nombre__iexact=categoria_nombre)
                        .only("id", "nombre", "aplicacion")
                        .first()
                    )
                    if not categoria:
                        categoria = CategoriaItem.objects.create(
                            nombre=categoria_nombre,
                            aplicacion=CategoriaItem.Aplicacion.PRODUCTO,
                            descripcion="Auto-generada por carga masiva",
                        )
                    defaults["categoria"] = categoria
                if "descripcion" in fila:
                    defaults["descripcion"] = fila["descripcion"]
                if "unidad" in fila and fila["unidad"]:
                    defaults["unidad"] = fila["unidad"]
                if "precio_venta" in fila:
                    defaults["precio_venta"] = Decimal(str(fila["precio_venta"]))
                if existente is None and "costo_promedio" in fila:
                    defaults["costo_promedio"] = Decimal(str(fila["costo_promedio"]))

                stock_inicial = Decimal(str(fila.get("stock_actual", "0")))

                if existente is None:
                    producto, created = Producto.objects.update_or_create(
                        codigo=codigo, defaults=defaults
                    )
                else:
                    producto, created = existente, False
                    for campo, valor in defaults.items():
                        setattr(producto, campo, valor)
                    producto.save()

                if created:
                    resumen["creados"] += 1
                    if stock_inicial > 0:
                        KardexService.registrar_movimiento(
                            producto_id=producto.id,
                            tipo=MovimientoInventario.TipoMovimiento.ENTRADA_AJUSTE,
                            cantidad=stock_inicial,
                            observaciones="Carga Masiva Inicial",
                        )
                else:
                    resumen["actualizados"] += 1

            except Exception as e:
                resumen["errores"].append(
                    f"Fila {index + 1} ({codigo if codigo else '?'}): {str(e)}"
                )

    return resumen


class IngestaService:
    """Servicio de materializacion masiva e idempotente de catalogo."""

    @staticmethod
    def materializar_inventario_desde_dto(dto: dict) -> tuple:
        """Materializa un DTO canonico de inventario."""
        return materializar_inventario_desde_dto(dto)

    @staticmethod
    def materializar_carga_masiva_productos(lista_datos, usuario=None):
        """Materializa una lista de productos."""
        return materializar_carga_masiva_productos(lista_datos, usuario=usuario)
