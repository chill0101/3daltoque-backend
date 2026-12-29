"""Adaptador y guardas contra un Better Auth simulado."""

import json
import logging
import uuid
from datetime import timedelta
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from altoque.adaptadores.api.correlacion import registrar_correlacion
from altoque.adaptadores.api.errores import registrar_manejadores
from altoque.adaptadores.api.identidad import crear_dependencias
from altoque.adaptadores.identidad.better_auth import COOKIE_SEGURA, ResolverBetterAuth
from altoque.adaptadores.registro import FormateadorJson
from altoque.aplicacion.identidad import (
    Actor,
    CredencialBearer,
    CredencialCookie,
    SesionExterna,
    exigir_propietario,
    exigir_rol,
)
from altoque.composicion.config import Configuracion
from altoque.dominio.errores import ErrorAplicacion
from altoque.dominio.identidad import CuentaLocal, Rol

ORIGEN = "https://web.prueba.test"
TOKEN = "token-secreto-nativo"
DUENO = uuid.UUID(int=1)


class BetterAuthSimulado:
    def __init__(self, reloj) -> None:
        self.reloj = reloj
        self.peticiones: list[httpx.Request] = []
        self.cabeceras: list[tuple[str, str]] = []
        self.respuesta: object = self.sesion()

    def sesion(self, **cambios) -> dict:
        ahora = self.reloj.ahora()
        datos = {
            "user": {"id": "ident-1", "email": "persona@prueba.test", "emailVerified": True},
            "session": {
                "userId": "ident-1",
                "token": TOKEN,
                "createdAt": ahora.isoformat(),
                "expiresAt": (ahora + timedelta(days=7)).isoformat(),
            },
        }
        for clave, valor in cambios.items():
            datos["session"][clave] = valor
        return datos

    def __call__(self, peticion: httpx.Request) -> httpx.Response:
        self.peticiones.append(peticion)
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        if isinstance(self.respuesta, httpx.Response):
            return self.respuesta
        return httpx.Response(
            200, content=json.dumps(self.respuesta).encode(), headers=self.cabeceras
        )


class Cuentas:
    def __init__(self) -> None:
        self.cuenta: CuentaLocal | None = CuentaLocal(DUENO, frozenset({Rol.CLIENTE}), True)

    def buscar_por_identidad(self, identidad_id: str) -> CuentaLocal | None:
        return self.cuenta if identidad_id == "ident-1" else None


class Escenario:
    def __init__(self, reloj) -> None:
        self.auth = BetterAuthSimulado(reloj)
        self.cuentas = Cuentas()
        self.mutaciones = 0
        self.resolver = ResolverBetterAuth(
            "https://auth.prueba.test", transporte=httpx.MockTransport(self.auth)
        )
        dependencias = crear_dependencias(
            resolver=self.resolver,
            cuentas=self.cuentas,
            reloj=reloj,
            nombre_cookie=COOKIE_SEGURA,
            origenes_permitidos=frozenset({ORIGEN}),
        )
        app = FastAPI()
        registrar_manejadores(app)
        registrar_correlacion(app)
        ActorActual = Annotated[Actor, Depends(dependencias.actor)]

        @app.get("/solo-sesion")
        def solo_sesion(s: Annotated[SesionExterna, Depends(dependencias.sesion)]) -> str:
            return s.identidad_id

        @app.get("/recurso")
        @app.post("/recurso")
        def recurso(actor: ActorActual) -> str:
            self.mutaciones += 1
            return str(actor.cuenta.usuario_id)

        @app.get("/maker")
        def maker(actor: ActorActual) -> None:
            exigir_rol(actor, Rol.MAKER)

        @app.get("/propio/{propietario}")
        def propio(propietario: uuid.UUID, actor: ActorActual) -> None:
            exigir_propietario(actor, propietario)

        self.cliente = TestClient(app)

    def get(self, ruta: str = "/recurso", **cabeceras: str) -> httpx.Response:
        return self.cliente.get(ruta, headers={"authorization": "Bearer abc.def", **cabeceras})


@pytest.fixture
def escenario(reloj):
    return Escenario(reloj)


def cookie(valor: str = "firmado.abc%3D") -> dict[str, str]:
    return {"cookie": f"{COOKIE_SEGURA}={valor}; otra=privada"}


def codigo(respuesta: httpx.Response) -> tuple[int, str]:
    return respuesta.status_code, respuesta.json()["code"]


def test_bearer_valido_reenvia_solo_authorization(escenario) -> None:
    respuesta = escenario.get(cookie=f"{COOKIE_SEGURA}=ignorada")
    assert respuesta.status_code == 200
    enviada = escenario.auth.peticiones[0]
    assert str(enviada.url) == "https://auth.prueba.test/api/auth/get-session"
    assert enviada.headers["authorization"] == "Bearer abc.def"
    assert "cookie" not in enviada.headers
    assert respuesta.headers["cache-control"] == "no-store"


def test_cookie_valida_reenvia_solo_la_cookie_de_sesion(escenario) -> None:
    assert escenario.cliente.get("/recurso", headers=cookie()).status_code == 200
    assert escenario.auth.peticiones[0].headers["cookie"] == f"{COOKIE_SEGURA}=firmado.abc%3D"


@pytest.mark.parametrize(
    "cabeceras",
    [{}, {"authorization": "Basic abc"}, {"authorization": "Bearer a b"}, {"cookie": "otra=1"}],
)
def test_sin_credencial_util_es_401_sin_consultar(escenario, cabeceras) -> None:
    respuesta = escenario.cliente.get("/recurso", headers=cabeceras)
    assert codigo(respuesta) == (401, "authentication_required")
    assert escenario.auth.peticiones == []


def test_sesion_revocada_se_rechaza_sin_cache(escenario) -> None:
    assert escenario.get().status_code == 200
    escenario.auth.respuesta = None
    assert codigo(escenario.get()) == (401, "authentication_required")
    assert len(escenario.auth.peticiones) == 2


def test_401_del_componente_y_sesion_vencida(escenario, reloj) -> None:
    escenario.auth.respuesta = httpx.Response(401, json={"code": "X", "message": "x"})
    assert escenario.get().status_code == 401
    escenario.auth.respuesta = escenario.auth.sesion(expiresAt=reloj.ahora().isoformat())
    assert escenario.get().status_code == 401


@pytest.mark.parametrize(
    "falla",
    [
        httpx.ConnectTimeout("t"),
        httpx.ConnectError("c"),
        httpx.Response(500),
        httpx.Response(429),
        httpx.Response(403, json={"code": "X", "message": "x"}),
        httpx.Response(302, headers={"location": "https://otro.test"}),
        httpx.Response(200, content=b"<html>"),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"user": {"id": "ident-1"}}),
    ],
)
def test_falla_del_componente_es_503_sin_efectos(escenario, falla) -> None:
    escenario.auth.respuesta = falla
    respuesta = escenario.cliente.post("/recurso", headers={"authorization": "Bearer abc"})
    assert codigo(respuesta) == (503, "integration_unavailable")
    assert escenario.mutaciones == 0
    assert len(escenario.auth.peticiones) == 1  # No sigue redirecciones ni reintenta.


@pytest.mark.parametrize(
    "cambios",
    [{"userId": "otra-identidad"}, {"expiresAt": "2030-01-01T00:00:00"}],
)
def test_respuesta_inconsistente_no_concede_acceso(escenario, cambios) -> None:
    escenario.auth.respuesta = escenario.auth.sesion(**cambios)
    assert escenario.get().status_code == 503


def test_identidad_sin_cuenta_local(escenario) -> None:
    escenario.cuentas.cuenta = None
    assert codigo(escenario.get()) == (409, "profile_setup_required")
    assert escenario.get("/solo-sesion").status_code == 200


def test_cuenta_no_habilitada(escenario) -> None:
    escenario.cuentas.cuenta = CuentaLocal(DUENO, frozenset({Rol.CLIENTE}), False)
    assert codigo(escenario.get()) == (403, "action_forbidden")
    assert escenario.mutaciones == 0


def test_rol_y_propiedad(escenario) -> None:
    assert codigo(escenario.get("/maker")) == (403, "action_forbidden")
    escenario.cuentas.cuenta = CuentaLocal(DUENO, frozenset({Rol.MAKER}), True)
    assert escenario.get("/maker").status_code == 200
    assert escenario.get(f"/propio/{DUENO}").status_code == 200
    ajeno = escenario.get(f"/propio/{uuid.UUID(int=2)}")
    assert codigo(ajeno) == (404, "resource_unavailable")


def test_rol_administrador_queda_bloqueado_hasta_su_guarda(escenario, reloj) -> None:
    cuenta = CuentaLocal(DUENO, frozenset({Rol.ADMINISTRADOR}), True)
    ahora = reloj.ahora()
    actor = Actor(cuenta, SesionExterna("i", "a@prueba.test", True, ahora, ahora))
    with pytest.raises(ValueError, match="exigir_admin"):
        exigir_rol(actor, Rol.ADMINISTRADOR)


@pytest.mark.parametrize("origen", [None, "https://atacante.test", "null"])
def test_mutacion_con_cookie_y_origen_ajeno(escenario, origen) -> None:
    cabeceras = cookie() | ({"origin": origen} if origen else {})
    respuesta = escenario.cliente.post("/recurso", headers=cabeceras)
    assert codigo(respuesta) == (403, "action_forbidden")
    assert escenario.auth.peticiones == []
    assert escenario.mutaciones == 0


def test_mutaciones_admitidas(escenario) -> None:
    con_cookie = escenario.cliente.post("/recurso", headers=cookie() | {"origin": ORIGEN})
    con_bearer = escenario.cliente.post("/recurso", headers={"authorization": "Bearer abc"})
    assert (con_cookie.status_code, con_bearer.status_code) == (200, 200)


def test_renovacion_se_propaga_incluso_si_la_guarda_rechaza(escenario) -> None:
    renovada = f"{COOKIE_SEGURA}=nueva; Path=/; HttpOnly; Secure; SameSite=Lax"
    escenario.auth.cabeceras = [
        ("set-cookie", renovada),
        ("set-cookie", "rastreo=1; Path=/"),
        ("set-auth-token", "token-renovado"),
    ]
    # Para Bearer solo se propaga set-auth-token, sin inyectar cookies.
    respuesta = escenario.get("/maker")
    assert respuesta.status_code == 403
    assert respuesta.headers.get_list("set-cookie") == []
    assert respuesta.headers["set-auth-token"] == "token-renovado"
    escenario.cliente.cookies.clear()
    # Para Cookie solo se propaga la cookie de sesión configurada.
    con_cookie = escenario.cliente.get("/recurso", headers=cookie())
    assert con_cookie.headers.get_list("set-cookie") == [renovada]
    assert "set-auth-token" not in con_cookie.headers


def test_las_cookies_no_pasan_de_un_usuario_a_otro(escenario) -> None:
    """El cliente HTTP compartido no debe recordar cookies de respuestas."""
    escenario.auth.cabeceras = [("set-cookie", f"{COOKIE_SEGURA}=sesion-del-usuario-a; Path=/")]
    escenario.resolver.resolver(CredencialCookie(COOKIE_SEGURA, "usuario-a"))
    escenario.resolver.resolver(CredencialBearer("usuario-b"))
    assert "cookie" not in escenario.auth.peticiones[1].headers


def test_secretos_fuera_de_logs_respuestas_y_repr(escenario) -> None:
    lineas: list[str] = []

    class Capturador(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lineas.append(FormateadorJson("api").format(record))

    capturador = Capturador(level=logging.DEBUG)
    logger = logging.getLogger("altoque")
    logger.addHandler(capturador)
    try:
        escenario.auth.respuesta = escenario.auth.sesion(expiresAt="no-es-fecha")
        respuesta = escenario.get()
    finally:
        logger.removeHandler(capturador)
    salida = "".join(lineas) + respuesta.text
    for secreto in (TOKEN, "abc.def", "persona@prueba.test"):
        assert secreto not in salida
    assert "secreto" not in repr(CredencialBearer("secreto"))
    assert "secreto" not in repr(CredencialCookie(COOKIE_SEGURA, "secreto"))


def base(**cambios) -> dict:
    return {
        "entorno": "produccion",
        "database_url": "postgresql+psycopg://u:p@h/db",
        "cursor_secret": "x" * 32,
    } | cambios


@pytest.mark.parametrize(
    "cambios",
    [
        {"auth_url": "http://auth.ejemplo.test"},
        {"auth_url": "https://usuario:clave@auth.ejemplo.test"},
        {"auth_url": "https://auth.ejemplo.test/?destino=x"},
        {"auth_url": "ftp://auth.ejemplo.test"},
        {"auth_cookie_segura": False},
        {"origenes_permitidos": "*"},
        {"origenes_permitidos": "http://web.ejemplo.test"},
        {"origenes_permitidos": "https://web.test/ruta"},
    ],
)
def test_configuracion_de_identidad_insegura_se_rechaza(cambios) -> None:
    with pytest.raises(ValueError):
        Configuracion(**base(**cambios))


def test_configuracion_de_identidad_valida() -> None:
    otro = "https://app.prueba.test:8443"
    config = Configuracion(
        **base(
            auth_url="https://auth.ejemplo.test",
            origenes_permitidos=f"{ORIGEN}, {otro}",
            public_api_url="https://api.ejemplo.test",
            storage_backend="s3",
            s3_endpoint="https://s3.ejemplo.test",
            s3_access_key="ak-test",
            s3_secret_key="sk-test",
        )
    )
    assert config.origenes == frozenset({ORIGEN, otro})
    Configuracion(
        **base(
            entorno="local",
            auth_url="http://127.0.0.1:3000",
            auth_cookie_segura=False,
            origenes_permitidos="http://localhost:3000",
        )
    )


def test_error_de_integracion_no_filtra_detalle(escenario) -> None:
    escenario.auth.respuesta = httpx.ConnectError("host interno auth:3000")
    with pytest.raises(ErrorAplicacion) as error:
        escenario.resolver.resolver(CredencialBearer("x"))
    assert "auth:3000" not in error.value.message
    assert error.value.__cause__ is None
