"""Utilidad determinística de idempotencia por huella SHA-256 (ADR-005 D5-05, C-03)."""

import hashlib
import json
from typing import Any

from altoque.dominio import errores as e


def huella_contenido(payload: Any) -> str:
    serializado = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serializado.encode("utf-8")).hexdigest()


def validar_clave_idempotencia(clave: str | None) -> str:
    valor = (clave or "").strip()
    if not valor or len(valor) > 128:
        raise e.ErrorAplicacion(
            e.VALIDATION_FAILED,
            "Revisá los datos enviados.",
            (e.ErrorDeCampo("Idempotency-Key", "Indicá una clave entre 1 y 128 caracteres."),),
        )
    return valor


def conflicto_idempotencia(
    mensaje: str = "La clave de operación ya se usó con otro contenido.",
) -> e.ErrorAplicacion:
    return e.ErrorAplicacion(e.IDEMPOTENCY_CONFLICT, mensaje)
