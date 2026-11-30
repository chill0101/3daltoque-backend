import uuid
from dataclasses import dataclass
from enum import StrEnum


class Rol(StrEnum):
    CLIENTE = "cliente"
    MAKER = "maker"
    ADMINISTRADOR = "administrador"


@dataclass(frozen=True)
class CuentaLocal:
    """Cuenta de negocio vinculada a una identidad de Better Auth.

    `habilitada` resume `usuarios.estado`; sus valores siguen pendientes.
    `roles` contiene solo las asignaciones vigentes.
    """

    usuario_id: uuid.UUID
    roles: frozenset[Rol]
    habilitada: bool
