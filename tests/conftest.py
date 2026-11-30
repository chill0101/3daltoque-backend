import os
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from altoque.adaptadores.persistencia.base import crear_motor
from altoque.composicion.config import Configuracion

# URL de una base descartable: las pruebas aplican y revierten migraciones en ella.
URL_PRUEBAS = os.environ.get("ALTOQUE_TEST_DATABASE_URL")


class RelojControlable:
    def __init__(self) -> None:
        self._ahora = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)

    def ahora(self) -> datetime:
        return self._ahora

    def avanzar(self, delta: timedelta) -> None:
        self._ahora += delta


def configuracion(url: str = "postgresql+psycopg://u:p@127.0.0.1:1/nada") -> Configuracion:
    return Configuracion(entorno="prueba", database_url=url, cursor_secret="x" * 32)


@pytest.fixture
def reloj() -> RelojControlable:
    return RelojControlable()


@pytest.fixture
def url_pruebas() -> str:
    if not URL_PRUEBAS:
        if os.environ.get("CI"):
            pytest.fail("CI requiere ALTOQUE_TEST_DATABASE_URL")
        pytest.skip("Falta ALTOQUE_TEST_DATABASE_URL")
    return URL_PRUEBAS


def config_alembic(url: str) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


@pytest.fixture
def motor(url_pruebas: str):
    command.upgrade(config_alembic(url_pruebas), "head")
    motor = crear_motor(url_pruebas)
    with motor.begin() as conexion:
        conexion.execute(text("TRUNCATE trabajos, eventos_salida, auditoria"))
    yield motor
    motor.dispose()
