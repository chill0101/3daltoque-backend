"""Paginación por cursor opaco firmado HMAC para endpoints HTTP (DC-28, ADR-005 D5-02)."""

from collections.abc import Sequence
from typing import Any

from altoque.aplicacion.paginacion import CodificadorCursor, validar_limite
from altoque.dominio.errores import VALIDATION_FAILED, ErrorAplicacion, ErrorDeCampo


def decodificar_offset(
    codificador: CodificadorCursor,
    cursor: str | None,
    ambito: str,
) -> int:
    if not cursor:
        return 0
    posicion = codificador.decodificar(cursor, ambito)
    if (
        not isinstance(posicion, list)
        or len(posicion) != 1
        or not isinstance(posicion[0], int)
        or isinstance(posicion[0], bool)
        or posicion[0] < 0
    ):
        raise ErrorAplicacion(
            VALIDATION_FAILED,
            "El cursor no es válido.",
            (ErrorDeCampo("cursor", "El cursor no es válido."),),
        )
    return posicion[0]


def paginar_lista[T](
    codificador: CodificadorCursor,
    items: Sequence[T],
    *,
    limit: int | None,
    cursor: str | None,
    ambito: str,
) -> dict[str, Any]:
    """Aplica paginación firmada por ámbito sobre una lista ya ordenada."""
    lim = validar_limite(limit)
    offset = decodificar_offset(codificador, cursor, ambito)
    ventana = list(items[offset : offset + lim + 1])
    hay_mas = len(ventana) > lim
    pagina = ventana[:lim]
    next_cursor = codificador.codificar([offset + lim], ambito) if hay_mas else None
    return {"items": pagina, "next_cursor": next_cursor}
