"""Proceso worker. Todavía sin manejadores; cada cambio agrega los suyos."""

import signal
import socket
import threading
import uuid
from collections.abc import Mapping
from datetime import timedelta

from sqlalchemy.exc import SQLAlchemyError

from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.cola import Cola, Manejador
from altoque.adaptadores.registro import configurar_registro
from altoque.adaptadores.reloj import RelojSistema
from altoque.composicion.config import cargar_configuracion
from altoque.worker.manejadores import construir_manejadores

MANEJADORES: Mapping[str, Manejador] = construir_manejadores()


def main() -> None:
    config = cargar_configuracion()
    logger = configurar_registro("worker")
    detener = threading.Event()

    def _solicitar_cierre(_signum: int, _frame: object) -> None:
        detener.set()

    signal.signal(signal.SIGTERM, _solicitar_cierre)
    signal.signal(signal.SIGINT, _solicitar_cierre)

    motor = crear_motor(config.database_url.get_secret_value())
    cola = Cola(
        motor,
        RelojSistema(),
        MANEJADORES,
        identidad=f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}",
        max_intentos=config.worker_max_intentos,
        reserva=timedelta(seconds=config.worker_reserva_segundos),
        espera=timedelta(seconds=config.worker_espera_segundos),
    )
    logger.info("arranque", extra={"entorno": config.entorno.value})
    try:
        while not detener.is_set():
            try:
                if not cola.procesar_uno():
                    detener.wait(timeout=1.0)
            except SQLAlchemyError:
                logger.warning("corte temporal de base en worker", exc_info=True)
                detener.wait(timeout=2.0)
    finally:
        motor.dispose()
        logger.info("cierre", extra={"entorno": config.entorno.value})


if __name__ == "__main__":
    main()
