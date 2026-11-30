"""Adaptador de sesión de Better Auth (ADR-004).

Consulta `GET /api/auth/get-session` en una dirección fija, sin caché. El campo
`session.token` de la respuesta se descarta. Toda respuesta inesperada se trata
como falla del componente: nunca concede acceso.
"""

import logging
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx
from pydantic import AwareDatetime, BaseModel, ValidationError

from altoque.aplicacion.identidad import (
    Credencial,
    CredencialBearer,
    SesionExterna,
    SesionResuelta,
)
from altoque.dominio import errores as e

COOKIE_SEGURA = "__Secure-better-auth.session_token"
COOKIE_LOCAL = "better-auth.session_token"
_RUTA = "/api/auth/get-session"
logger = logging.getLogger("altoque.identidad")


class _Usuario(BaseModel):
    id: str
    email: str
    emailVerified: bool


class _Sesion(BaseModel):
    userId: str
    createdAt: AwareDatetime
    expiresAt: AwareDatetime


class _Respuesta(BaseModel):
    user: _Usuario
    session: _Sesion


def _no_disponible(causa: str) -> e.ErrorAplicacion:
    logger.warning("autenticación no disponible", extra={"resultado": causa})
    return e.ErrorAplicacion(
        e.INTEGRATION_UNAVAILABLE, "No pudimos comprobar la sesión. Probá de nuevo."
    )


class ResolverBetterAuth:
    def __init__(
        self,
        url_base: str,
        *,
        timeout_segundos: float = 3.0,
        transporte: httpx.BaseTransport | None = None,
    ) -> None:
        # El cliente se comparte entre usuarios. Sin esta política, httpx guardaría
        # las cookies de una respuesta y las enviaría en la consulta siguiente.
        sin_cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
        self._cliente = httpx.Client(
            base_url=url_base,
            timeout=timeout_segundos,
            transport=transporte,
            cookies=sin_cookies,
            follow_redirects=False,
            trust_env=False,  # Las credenciales no pasan por proxies del entorno.
        )

    def cerrar(self) -> None:
        self._cliente.close()

    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        if isinstance(credencial, CredencialBearer):
            cabeceras = {"Authorization": f"Bearer {credencial.token}"}
        else:
            cabeceras = {"Cookie": f"{credencial.nombre}={credencial.valor}"}
        try:
            respuesta = self._cliente.get(_RUTA, headers=cabeceras)
        except (httpx.HTTPError, UnicodeError) as error:
            raise _no_disponible(type(error).__name__) from None

        if respuesta.status_code == 401:
            return None
        if respuesta.status_code != 200:
            raise _no_disponible(f"http_{respuesta.status_code}")
        try:
            cuerpo = respuesta.json()
            if cuerpo is None:
                return None
            datos = _Respuesta.model_validate(cuerpo)
        except (ValueError, ValidationError):
            # `from None`: el detalle de validación incluiría datos de la sesión.
            raise _no_disponible("respuesta_invalida") from None
        if datos.user.id != datos.session.userId:
            raise _no_disponible("identidad_inconsistente")

        return SesionResuelta(
            SesionExterna(
                identidad_id=datos.user.id,
                email=datos.user.email,
                correo_verificado=datos.user.emailVerified,
                creada_en=datos.session.createdAt,
                expira_en=datos.session.expiresAt,
            ),
            _renovacion(respuesta, credencial),
        )


def _renovacion(respuesta: httpx.Response, credencial: Credencial) -> tuple[tuple[str, str], ...]:
    """Solo la cookie de sesión y, para Bearer, `set-auth-token`."""
    cabeceras = [
        ("set-cookie", valor)
        for valor in respuesta.headers.get_list("set-cookie")
        if valor.split("=", 1)[0].strip() in (COOKIE_SEGURA, COOKIE_LOCAL)
    ]
    if isinstance(credencial, CredencialBearer):
        token = respuesta.headers.get("set-auth-token")
        if token:
            cabeceras.append(("set-auth-token", token))
    return tuple(cabeceras)
