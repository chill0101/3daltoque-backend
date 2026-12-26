"""Paginación por cursor opaco (ADR-005 D5-02, DC-28).

El cursor está firmado y ligado a un ámbito (usuario, rol y filtros). Reutilizarlo
en otro ámbito o alterarlo produce `validation_failed`.
"""

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

from altoque.dominio.errores import VALIDATION_FAILED, ErrorAplicacion, ErrorDeCampo

LIMITE_POR_DEFECTO = 20
LIMITE_MAXIMO = 100


@dataclass(frozen=True)
class Pagina[T]:
    items: list[T]
    next_cursor: str | None


def _invalido(campo: str, mensaje: str) -> ErrorAplicacion:
    return ErrorAplicacion(VALIDATION_FAILED, mensaje, (ErrorDeCampo(campo, mensaje),))


def validar_limite(limit: int | None) -> int:
    if limit is None:
        return LIMITE_POR_DEFECTO
    if not 1 <= limit <= LIMITE_MAXIMO:
        raise _invalido("limit", f"El límite admite valores entre 1 y {LIMITE_MAXIMO}.")
    return limit


class CodificadorCursor:
    def __init__(self, secreto: bytes) -> None:
        self._secreto = secreto

    def _firma(self, cuerpo: bytes, ambito: str) -> bytes:
        mensaje = len(cuerpo).to_bytes(8, "big") + cuerpo + ambito.encode()
        return hmac.new(self._secreto, mensaje, hashlib.sha256).digest()

    def codificar(self, posicion: list[Any], ambito: str) -> str:
        cuerpo = json.dumps(posicion, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(self._firma(cuerpo, ambito) + cuerpo).decode()

    def decodificar(self, cursor: str, ambito: str) -> list[Any]:
        try:
            crudo = base64.b64decode(cursor.encode("ascii"), altchars=b"-_", validate=True)
        except ValueError as error:
            raise _invalido("cursor", "El cursor no es válido.") from error
        firma, cuerpo = crudo[:32], crudo[32:]
        if not hmac.compare_digest(firma, self._firma(cuerpo, ambito)):
            raise _invalido("cursor", "El cursor no es válido para esta consulta.")
        posicion: list[Any] = json.loads(cuerpo)
        return posicion
