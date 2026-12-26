"""Errores de dominio identificados por un código estable."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorDeCampo:
    field: str
    message: str


class ErrorAplicacion(Exception):
    """Error esperado. El adaptador HTTP traduce `code` a un estado."""

    def __init__(self, code: str, message: str, campos: tuple[ErrorDeCampo, ...] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.campos = campos


# Códigos de docs/specs/00-contratos-y-convenciones.md.
AUTHENTICATION_REQUIRED = "authentication_required"
REAUTHENTICATION_REQUIRED = "reauthentication_required"
ACTION_FORBIDDEN = "action_forbidden"
RESOURCE_UNAVAILABLE = "resource_unavailable"
IDEMPOTENCY_CONFLICT = "idempotency_conflict"
VERSION_CONFLICT = "version_conflict"
OFFER_EXPIRED = "offer_expired"
REQUEST_CLOSED = "request_closed"
CHAT_READ_ONLY = "chat_read_only"
REOPEN_REJECTED = "reopen_rejected"
FOUNDER_CAPACITY_EXHAUSTED = "founder_capacity_exhausted"
MEMBERSHIP_REQUIRED = "membership_required"
VALIDATION_FAILED = "validation_failed"
USAGE_LIMIT_REACHED = "usage_limit_reached"
INTEGRATION_UNAVAILABLE = "integration_unavailable"
PROFILE_SETUP_REQUIRED = "profile_setup_required"
