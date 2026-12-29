import logging

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger("altoque.persistencia")


def crear_motor(url: str, *, pool_size: int = 10, max_overflow: int = 20) -> Engine:
    # hide_parameters evita que los valores de las consultas lleguen a excepciones.
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=pool_size,
        max_overflow=max_overflow,
        hide_parameters=True,
        connect_args={"connect_timeout": 3},
    )


def base_disponible(motor: Engine) -> bool:
    """Comprueba conexión, PostGIS y que las migraciones estén aplicadas."""
    try:
        with motor.connect() as conexion:
            conexion.execute(text("SELECT postgis_version()"))
            conexion.execute(text("SELECT 1 FROM eventos_salida LIMIT 1"))
        return True
    except SQLAlchemyError:
        logger.warning("base no disponible", exc_info=True)
        return False
