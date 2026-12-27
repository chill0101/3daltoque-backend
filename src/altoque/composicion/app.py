import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from altoque.adaptadores.api.archivos_rutas import (
    crear_router_archivos,
    crear_router_storage_local,
)
from altoque.adaptadores.api.catalogo_rutas import crear_router_catalogo
from altoque.adaptadores.api.correlacion import registrar_correlacion
from altoque.adaptadores.api.errores import registrar_manejadores
from altoque.adaptadores.api.identidad import crear_dependencias
from altoque.adaptadores.api.identidad_rutas import crear_router_identidad
from altoque.adaptadores.api.membresias_rutas import crear_router_membresias
from altoque.adaptadores.api.operacion_rutas import crear_router_operacion
from altoque.adaptadores.api.pedidos_rutas import crear_router_pedidos
from altoque.adaptadores.api.perfiles_rutas import crear_router_perfiles
from altoque.adaptadores.api.pruebas import crear_router_pruebas
from altoque.adaptadores.api.salud import crear_router_salud
from altoque.adaptadores.api.solicitudes_rutas import crear_router_solicitudes
from altoque.adaptadores.archivos.local import AlmacenamientoLocal
from altoque.adaptadores.identidad.better_auth import (
    COOKIE_LOCAL,
    COOKIE_SEGURA,
    ResolverBetterAuth,
)
from altoque.adaptadores.persistencia.base import base_disponible, crear_motor
from altoque.adaptadores.persistencia.cuentas import RepositorioCuentasSql
from altoque.adaptadores.registro import configurar_registro
from altoque.adaptadores.reloj import RelojAjustable, RelojSistema
from altoque.aplicacion.identidad import Credencial, ResolverSesion, SesionResuelta
from altoque.aplicacion.paginacion import CodificadorCursor
from altoque.composicion.config import Configuracion, Entorno, cargar_configuracion
from altoque.dominio import errores as e


class _ResolverNoConfigurado:
    def resolver(self, _credencial: Credencial) -> SesionResuelta | None:
        raise e.ErrorAplicacion(
            e.INTEGRATION_UNAVAILABLE, "El servicio de autenticación no está configurado."
        )


def crear_app(
    configuracion: Configuracion | None = None,
    *,
    resolver_sesion: ResolverSesion | None = None,
) -> FastAPI:
    config = configuracion or cargar_configuracion()
    configurar_registro("api")
    motor = crear_motor(config.database_url.get_secret_value())
    reloj: RelojSistema | RelojAjustable = (
        RelojAjustable() if config.entorno is Entorno.PRUEBA else RelojSistema()
    )
    adaptador_ba: ResolverBetterAuth | None = None
    resolver: ResolverSesion
    if resolver_sesion is not None:
        resolver = resolver_sesion
    elif config.auth_url is not None:
        adaptador_ba = ResolverBetterAuth(
            config.auth_url, timeout_segundos=config.auth_timeout_segundos
        )
        resolver = adaptador_ba
    else:
        resolver = _ResolverNoConfigurado()

    cuentas = RepositorioCuentasSql(motor)
    codificador = CodificadorCursor(config.cursor_secret.get_secret_value().encode("utf-8"))
    almacenamiento = AlmacenamientoLocal(
        Path(config.storage_dir),
        config.cursor_secret.get_secret_value().encode("utf-8"),
        config.public_api_url,
    )
    nombre_cookie = COOKIE_SEGURA if config.auth_cookie_segura else COOKIE_LOCAL
    deps = crear_dependencias(
        resolver=resolver,
        cuentas=cuentas,
        reloj=reloj,
        nombre_cookie=nombre_cookie,
        origenes_permitidos=config.origenes,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if adaptador_ba is not None:
                adaptador_ba.cerrar()
            motor.dispose()

    # El contrato publicado es contrato/openapi.json; se desactiva el generado.
    app = FastAPI(
        title="3DAltoque", openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan
    )
    app.state.motor = motor
    app.state.config = config
    app.state.reloj = reloj
    app.state.deps = deps
    app.state.cuentas = cuentas
    app.state.almacenamiento = almacenamiento
    registrar_manejadores(app)
    registrar_correlacion(app)
    app.include_router(crear_router_salud(lambda: base_disponible(motor)))
    app.include_router(crear_router_identidad(deps=deps, cuentas=cuentas, reloj=reloj))
    app.include_router(crear_router_perfiles(motor=motor, deps=deps, reloj=reloj))
    app.include_router(
        crear_router_membresias(
            motor=motor, deps=deps, reloj=reloj, config=config, codificador=codificador
        )
    )
    app.include_router(
        crear_router_solicitudes(motor=motor, deps=deps, reloj=reloj, codificador=codificador)
    )
    app.include_router(
        crear_router_catalogo(motor=motor, deps=deps, reloj=reloj, codificador=codificador)
    )
    app.include_router(
        crear_router_pedidos(motor=motor, deps=deps, reloj=reloj, codificador=codificador)
    )
    app.include_router(
        crear_router_operacion(motor=motor, deps=deps, reloj=reloj, codificador=codificador)
    )
    app.include_router(
        crear_router_archivos(motor=motor, deps=deps, reloj=reloj, almacenamiento=almacenamiento)
    )
    app.include_router(crear_router_storage_local(almacenamiento=almacenamiento, reloj=reloj))
    if isinstance(reloj, RelojAjustable):
        app.include_router(crear_router_pruebas(reloj))

    logging.getLogger("altoque").info(
        "arranque", extra={"entorno": config.entorno.value, "cobros": config.cobros.value}
    )
    return app
