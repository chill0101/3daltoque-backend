import logging

from fastapi import FastAPI

from altoque.adaptadores.api.correlacion import registrar_correlacion
from altoque.adaptadores.api.errores import registrar_manejadores
from altoque.adaptadores.api.salud import crear_router_salud
from altoque.adaptadores.persistencia.base import base_disponible, crear_motor
from altoque.adaptadores.registro import configurar_registro
from altoque.composicion.config import Configuracion, cargar_configuracion


def crear_app(configuracion: Configuracion | None = None) -> FastAPI:
    config = configuracion or cargar_configuracion()
    configurar_registro("api")
    motor = crear_motor(config.database_url.get_secret_value())

    # El contrato publicado es contrato/openapi.json; se desactiva el generado.
    app = FastAPI(title="3DAltoque", openapi_url=None, docs_url=None, redoc_url=None)
    registrar_manejadores(app)
    registrar_correlacion(app)
    app.include_router(crear_router_salud(lambda: base_disponible(motor)))

    logging.getLogger("altoque").info(
        "arranque", extra={"entorno": config.entorno.value, "cobros": config.cobros.value}
    )
    return app
