"""Proceso worker: cola de avisos/recordatorios y mantenimiento periódico."""

import signal
import socket
import threading
import time
import uuid
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy.exc import SQLAlchemyError

from altoque.adaptadores.archivos.local import AlmacenamientoLocal
from altoque.adaptadores.archivos.s3 import AlmacenamientoS3
from altoque.adaptadores.correo.local import CorreoLocal
from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.cola import Cola, Manejador
from altoque.adaptadores.registro import configurar_registro
from altoque.adaptadores.reloj import RelojSistema
from altoque.aplicacion.puertos import PuertoAlmacenamiento
from altoque.composicion.config import Configuracion, cargar_configuracion
from altoque.worker.manejadores import construir_manejadores
from altoque.worker.mantenimiento import (
    expirar_solicitudes_vencidas,
    limpiar_archivos_huerfanos,
    retirar_borradores_productos_vencidos,
)

INTERVALO_MANTENIMIENTO_SEGUNDOS = 60.0
MANEJADORES: Mapping[str, Manejador] = construir_manejadores()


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


def main() -> None:
    config = cargar_configuracion()
    logger = configurar_registro("worker")
    detener = threading.Event()

    def _solicitar_cierre(_signum: int, _frame: object) -> None:
        detener.set()

    signal.signal(signal.SIGTERM, _solicitar_cierre)
    signal.signal(signal.SIGINT, _solicitar_cierre)

    motor = crear_motor(
        config.database_url.get_secret_value(),
        pool_size=max(2, config.db_pool_size // 2),
        max_overflow=max(2, config.db_max_overflow // 2),
    )
    reloj = RelojSistema()
    almacenamiento = _construir_almacenamiento(config)
    if isinstance(almacenamiento, AlmacenamientoS3):
        try:
            almacenamiento.asegurar_bucket()
        except httpx.HTTPError:
            logger.warning("No se pudo asegurar bucket S3 en worker")
    correo = CorreoLocal(
        smtp_host=config.smtp_host,
        smtp_port=config.smtp_port,
        smtp_from=config.smtp_from,
    )
    manejadores = construir_manejadores(correo=correo, almacenamiento=almacenamiento)
    cola = Cola(
        motor,
        reloj,
        manejadores,
        identidad=f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}",
        max_intentos=config.worker_max_intentos,
        reserva=timedelta(seconds=config.worker_reserva_segundos),
        espera=timedelta(seconds=config.worker_espera_segundos),
    )
    logger.info(
        "arranque",
        extra={
            "entorno": config.entorno.value,
            "storage": almacenamiento.proveedor,
            "smtp": bool(config.smtp_host),
        },
    )
    proximo_mantenimiento = 0.0
    try:
        while not detener.is_set():
            try:
                ahora_mono = time.monotonic()
                if ahora_mono >= proximo_mantenimiento:
                    with motor.begin() as cx:
                        ahora = reloj.ahora()
                        archivos_ret = limpiar_archivos_huerfanos(cx, almacenamiento, reloj)
                        sols_exp = expirar_solicitudes_vencidas(cx, ahora)
                        prods_ret = retirar_borradores_productos_vencidos(cx, ahora)
                        if archivos_ret or sols_exp or prods_ret:
                            logger.info(
                                "mantenimiento",
                                extra={
                                    "archivos_retirados": archivos_ret,
                                    "solicitudes_expiradas": sols_exp,
                                    "borradores_retirados": prods_ret,
                                },
                            )
                    proximo_mantenimiento = ahora_mono + INTERVALO_MANTENIMIENTO_SEGUNDOS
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
