import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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
from altoque.adaptadores.archivos.s3 import AlmacenamientoS3
from altoque.adaptadores.identidad.better_auth import (
    COOKIE_LOCAL,
    COOKIE_SEGURA,
    ResolverBetterAuth,
)
from altoque.adaptadores.pagos.mercadopago import AdaptadorMercadoPago, AdaptadorPagosLocal
from altoque.adaptadores.persistencia.base import base_disponible, crear_motor
from altoque.adaptadores.persistencia.cuentas import RepositorioCuentasSql
from altoque.adaptadores.registro import configurar_registro
from altoque.adaptadores.reloj import RelojAjustable, RelojSistema
from altoque.aplicacion.identidad import Credencial, ResolverSesion, SesionResuelta
from altoque.aplicacion.paginacion import CodificadorCursor
from altoque.aplicacion.puertos import ProveedorPagos, PuertoAlmacenamiento
from altoque.composicion.config import Cobros, Configuracion, Entorno, cargar_configuracion
from altoque.dominio import errores as e


class _ResolverNoConfigurado:
    def resolver(self, _credencial: Credencial) -> SesionResuelta | None:
        raise e.ErrorAplicacion(
            e.INTEGRATION_UNAVAILABLE, "El servicio de autenticación no está configurado."
        )


def _construir_almacenamiento(config: Configuracion) -> PuertoAlmacenamiento:
    if config.storage_backend == "s3":
        assert config.s3_endpoint is not None
        assert config.s3_access_key is not None
        assert config.s3_secret_key is not None
        return AlmacenamientoS3(
            endpoint=config.s3_endpoint,
            public_endpoint=config.s3_public_endpoint,
            bucket=config.s3_bucket,
            region=config.s3_region,
            access_key=config.s3_access_key.get_secret_value(),
            secret_key=config.s3_secret_key.get_secret_value(),
        )
    return AlmacenamientoLocal(
        Path(config.storage_dir),
        config.cursor_secret.get_secret_value().encode("utf-8"),
        config.public_api_url,
    )


def _construir_pagos(config: Configuracion) -> ProveedorPagos:
    webhook_secret = (
        config.mp_webhook_secret.get_secret_value().encode("utf-8")
        if config.mp_webhook_secret is not None
        else config.cursor_secret.get_secret_value().encode("utf-8")
    )
    if config.cobros is Cobros.REALES and config.mp_access_token is not None:
        return AdaptadorMercadoPago(
            access_token=config.mp_access_token.get_secret_value(),
            webhook_secret=webhook_secret,
            notification_url=config.mp_notification_url,
            back_url=config.mp_back_url,
        )
    return AdaptadorPagosLocal(webhook_secret)


def crear_app(
    configuracion: Configuracion | None = None,
    *,
    resolver_sesion: ResolverSesion | None = None,
    proveedor_pagos: ProveedorPagos | None = None,
    almacenamiento_override: PuertoAlmacenamiento | None = None,
) -> FastAPI:
    config = configuracion or cargar_configuracion()
    configurar_registro("api")
    motor = crear_motor(
        config.database_url.get_secret_value(),
        pool_size=config.db_pool_size,
        max_overflow=config.db_max_overflow,
    )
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
    almacenamiento = almacenamiento_override or _construir_almacenamiento(config)
    if isinstance(almacenamiento, AlmacenamientoS3) and config.entorno in {
        Entorno.LOCAL,
        Entorno.PRUEBA,
    }:
        try:
            almacenamiento.asegurar_bucket()
        except httpx.HTTPError:
            logging.getLogger("altoque").warning("No se pudo asegurar bucket S3 al iniciar")
    pagos = proveedor_pagos or _construir_pagos(config)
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
    app.state.pagos = pagos
    registrar_manejadores(app)
    registrar_correlacion(app)
    if config.origenes:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=sorted(config.origenes),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-Id"],
            expose_headers=["X-Request-Id", "Retry-After"],
        )

    def comprobar_ready() -> bool:
        if not base_disponible(motor):
            return False
        if almacenamiento.proveedor == "s3" and not almacenamiento.disponible():
            return False
        return True

    app.include_router(crear_router_salud(comprobar_ready))
    app.include_router(crear_router_identidad(deps=deps, cuentas=cuentas, reloj=reloj, motor=motor))
    app.include_router(crear_router_perfiles(motor=motor, deps=deps, reloj=reloj))
    app.include_router(
        crear_router_membresias(
            motor=motor,
            deps=deps,
            reloj=reloj,
            config=config,
            codificador=codificador,
            proveedor_pagos=pagos,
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
    if isinstance(almacenamiento, AlmacenamientoLocal):
        app.include_router(crear_router_storage_local(almacenamiento=almacenamiento, reloj=reloj))
    if isinstance(reloj, RelojAjustable):
        app.include_router(crear_router_pruebas(reloj))

    logging.getLogger("altoque").info(
        "arranque",
        extra={
            "entorno": config.entorno.value,
            "cobros": config.cobros.value,
            "storage": almacenamiento.proveedor,
        },
    )
    return app
