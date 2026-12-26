"""Dependencias de autenticación para las rutas de FastAPI.

`sesion` sirve a `/identidad/perfil`, que admite una identidad sin cuenta local.
`actor` exige además una cuenta de negocio habilitada.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Request

from altoque.aplicacion.identidad import (
    Actor,
    Credencial,
    CredencialBearer,
    CredencialCookie,
    RepositorioCuentas,
    ResolverSesion,
    SesionExterna,
    autenticar,
    obtener_actor,
    sin_sesion,
)
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e

METODOS_SEGUROS = frozenset({"GET", "HEAD", "OPTIONS"})
_BEARER = re.compile(r"(?i:bearer) ([A-Za-z0-9._~+/=%-]{1,4096})")
# Caracteres admitidos en un valor de cookie (RFC 6265), sin separadores.
_VALOR_COOKIE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,4096}")


def extraer_credencial(request: Request, nombre_cookie: str) -> Credencial:
    autorizacion = request.headers.get("authorization")
    if autorizacion is not None:
        # Con Authorization se ignoran las cookies: así la exención de la
        # comprobación de origen nunca autentica mediante una cookie.
        coincidencia = _BEARER.fullmatch(autorizacion)
        if coincidencia is None:
            raise sin_sesion()
        return CredencialBearer(coincidencia.group(1))
    valor = request.cookies.get(nombre_cookie)
    if valor is None or not _VALOR_COOKIE.fullmatch(valor):
        raise sin_sesion()
    return CredencialCookie(nombre_cookie, valor)


@dataclass(frozen=True)
class DependenciasIdentidad:
    sesion: Callable[[Request], SesionExterna]
    actor: Callable[[Request], Actor]


def crear_dependencias(
    *,
    resolver: ResolverSesion,
    cuentas: RepositorioCuentas,
    reloj: Reloj,
    nombre_cookie: str,
    origenes_permitidos: frozenset[str],
) -> DependenciasIdentidad:
    def sesion(request: Request) -> SesionExterna:
        credencial = extraer_credencial(request, nombre_cookie)
        # Protección CSRF por origen y Content-Type JSON en mutaciones con cookie.
        if isinstance(credencial, CredencialCookie) and request.method not in METODOS_SEGUROS:
            if request.headers.get("origin") not in origenes_permitidos:
                raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "La acción no está permitida.")
            content_length = request.headers.get("content-length", "0")
            tiene_cuerpo = content_length not in ("", "0") or "transfer-encoding" in request.headers
            tipo = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if tiene_cuerpo and tipo != "application/json":
                raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "La acción no está permitida.")
        resuelta = autenticar(credencial, resolver, reloj)
        # Se agregan a la respuesta aunque una guarda posterior la rechace.
        request.state.cabeceras_respuesta = (
            *resuelta.cabeceras_renovacion,
            ("cache-control", "no-store"),
        )
        return resuelta.sesion

    def actor(request: Request) -> Actor:
        return obtener_actor(sesion(request), cuentas)

    return DependenciasIdentidad(sesion=sesion, actor=actor)
