"""Proceso worker. Todavía sin manejadores; cada cambio agrega los suyos."""

import socket
import time
import uuid
from collections.abc import Mapping
from datetime import timedelta

from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.cola import Cola, Manejador
from altoque.adaptadores.registro import configurar_registro
from altoque.adaptadores.reloj import RelojSistema
from altoque.composicion.config import cargar_configuracion

MANEJADORES: Mapping[str, Manejador] = {}


def main() -> None:
    config = cargar_configuracion()
    logger = configurar_registro("worker")
    cola = Cola(
        crear_motor(config.database_url.get_secret_value()),
        RelojSistema(),
        MANEJADORES,
        identidad=f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}",
        max_intentos=config.worker_max_intentos,
        reserva=timedelta(seconds=config.worker_reserva_segundos),
        espera=timedelta(seconds=config.worker_espera_segundos),
    )
    logger.info("arranque", extra={"entorno": config.entorno.value})
    while True:
        if not cola.procesar_uno():
            time.sleep(1)


if __name__ == "__main__":
    main()
