import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from altoque.adaptadores.api.correlacion import registrar_correlacion
from altoque.adaptadores.api.errores import registrar_manejadores
from altoque.adaptadores.api.pruebas import crear_router_pruebas
from altoque.adaptadores.api.salud import crear_router_salud
from altoque.adaptadores.persistencia.base import base_disponible, crear_motor
from altoque.adaptadores.registro import configurar_registro
from altoque.adaptadores.reloj import RelojAjustable, RelojSistema
from altoque.composicion.config import Configuracion, Entorno, cargar_configuracion


def crear_app(configuracion: Configuracion | None = None) -> FastAPI:
    config = configuracion or cargar_configuracion()
    configurar_registro("api")
    motor = crear_motor(config.database_url.get_secret_value())
    reloj: RelojSistema | RelojAjustable = (
        RelojAjustable() if config.entorno is Entorno.PRUEBA else RelojSistema()
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            motor.dispose()

    # El contrato publicado es contrato/openapi.json; se desactiva el generado.
    app = FastAPI(
        title="3DAltoque", openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan
    )
    app.state.motor = motor
    app.state.config = config
    app.state.reloj = reloj
    registrar_manejadores(app)
    registrar_correlacion(app)
    app.include_router(crear_router_salud(lambda: base_disponible(motor)))
    if isinstance(reloj, RelojAjustable):
        app.include_router(crear_router_pruebas(reloj))

    logging.getLogger("altoque").info(
        "arranque", extra={"entorno": config.entorno.value, "cobros": config.cobros.value}
    )
    return app
