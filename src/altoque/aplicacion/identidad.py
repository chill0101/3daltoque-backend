"""Sesión externa y guardas de cuenta, rol y propiedad."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e
from altoque.dominio.identidad import CuentaLocal, Rol

MAX_ANTIGUEDAD_ADMIN = timedelta(hours=8)


@dataclass(frozen=True)
class CredencialBearer:
    token: str = field(repr=False)


@dataclass(frozen=True)
class CredencialCookie:
    nombre: str
    valor: str = field(repr=False)


Credencial = CredencialBearer | CredencialCookie


@dataclass(frozen=True)
class SesionExterna:
    identidad_id: str
    email: str = field(repr=False)
    correo_verificado: bool
    creada_en: datetime
    expira_en: datetime


@dataclass(frozen=True)
class SesionResuelta:
    sesion: SesionExterna
    # Cabeceras de renovación que deben llegar al cliente. Contienen credenciales.
    cabeceras_renovacion: tuple[tuple[str, str], ...] = field(default=(), repr=False)


class ResolverSesion(Protocol):
    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        """None: sin sesión vigente. Ante una falla del componente lanza
        `ErrorAplicacion(INTEGRATION_UNAVAILABLE)`."""
        ...


class RepositorioCuentas(Protocol):
    def buscar_por_identidad(self, identidad_id: str) -> CuentaLocal | None: ...


@dataclass(frozen=True)
class Actor:
    cuenta: CuentaLocal
    sesion: SesionExterna


def sin_sesion() -> e.ErrorAplicacion:
    return e.ErrorAplicacion(e.AUTHENTICATION_REQUIRED, "Iniciá sesión para continuar.")


def _denegado() -> e.ErrorAplicacion:
    return e.ErrorAplicacion(e.ACTION_FORBIDDEN, "La acción no está permitida.")


def autenticar(credencial: Credencial, resolver: ResolverSesion, reloj: Reloj) -> SesionResuelta:
    resuelta = resolver.resolver(credencial)
    if resuelta is None or resuelta.sesion.expira_en <= reloj.ahora():
        raise sin_sesion()
    return resuelta


def obtener_actor(sesion: SesionExterna, cuentas: RepositorioCuentas) -> Actor:
    cuenta = cuentas.buscar_por_identidad(sesion.identidad_id)
    if cuenta is None:
        raise e.ErrorAplicacion(
            e.PROFILE_SETUP_REQUIRED, "Completá el alta de tu perfil para continuar."
        )
    if not cuenta.habilitada:
        raise _denegado()
    return Actor(cuenta, sesion)


def exigir_rol(actor: Actor, rol: Rol) -> None:
    if rol is Rol.ADMINISTRADOR:
        raise ValueError(
            "Usar exigir_admin(actor, reloj, capacidad) para rutas administrativas (DC-19)."
        )
    if rol not in actor.cuenta.roles:
        raise _denegado()


def calcular_admin_expires_at(sesion: SesionExterna) -> datetime:
    """DC-19: menor valor entre vencimiento de sesión y creación más 8 horas."""
    return min(sesion.expira_en, sesion.creada_en + MAX_ANTIGUEDAD_ADMIN)


def exigir_admin(actor: Actor, reloj: Reloj, capacidad: str | None = None) -> None:
    """Aplica rol administrador, antigüedad < 8 h desde createdAt y capacidad granular (PD-14)."""
    if Rol.ADMINISTRADOR not in actor.cuenta.roles:
        raise _denegado()
    limite = calcular_admin_expires_at(actor.sesion)
    if reloj.ahora() >= limite:
        raise e.ErrorAplicacion(
            e.REAUTHENTICATION_REQUIRED,
            "Volvé a iniciar sesión para continuar con esta acción administrativa.",
        )
    if capacidad is not None and capacidad not in actor.cuenta.capacidades_admin:
        raise _denegado()


def exigir_propietario(actor: Actor, propietario_id: uuid.UUID) -> None:
    """Responde como recurso no disponible para proteger su existencia."""
    if actor.cuenta.usuario_id != propietario_id:
        raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El recurso no está disponible.")
