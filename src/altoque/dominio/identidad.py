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

    `habilitada` es True únicamente cuando `usuarios.estado == 'activa'`.
    `roles` contiene solo las asignaciones vigentes (`revocado_en IS NULL`).
    `capacidades_admin` separa soporte, moderacion y reportes (PD-14).
    """

    usuario_id: uuid.UUID
    roles: frozenset[Rol]
    habilitada: bool
    capacidades_admin: frozenset[str] = frozenset()
