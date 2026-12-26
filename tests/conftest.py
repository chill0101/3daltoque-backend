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
    motor_prev = crear_motor(url_pruebas)
    with motor_prev.begin() as conexion:
        # En pruebas aisladas del backend aseguramos la tabla mínima de Better Auth.
        conexion.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS auth_users (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    "emailVerified" BOOLEAN NOT NULL DEFAULT FALSE,
                    image TEXT,
                    "createdAt" TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    "updatedAt" TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
        )
    motor_prev.dispose()
    command.upgrade(config_alembic(url_pruebas), "head")
    motor = crear_motor(url_pruebas)
    with motor.begin() as conexion:
        conexion.execute(
            text(
                "TRUNCATE valoracion_criterios, valoraciones, envios_notificacion, "
                "notificaciones, preferencias_notificacion, "
                "mensaje_archivos, mensajes, confirmaciones_entrega, entregas, "
                "puntos_encuentro, decisiones_revision, evidencias, revisiones_resultado, "
                "producto_archivos, producto_versiones, productos_maker, "
                "portfolio_archivos, portfolio_trabajos, "
                "participantes_conversacion, conversaciones, historial_pedidos, "
                "condiciones_pedido, pedidos, propuestas_cambio_oferta, oferta_versiones, "
                "ofertas, invitaciones_maker, rondas_busqueda, estimaciones, "
                "solicitud_versiones, solicitudes, "
                "reembolsos, eventos_proveedor, operaciones_pago, intentos_pago, "
                "pagos, cuentas_pago, periodos_membresia, compras_membresia, membresias_maker, "
                "planes_membresia_versiones, casos_soporte, activaciones_configuracion, "
                "configuraciones_versiones, "
                "analisis_archivos, archivos, capacidades_impresora, "
                "impresoras, materiales, makers, ubicaciones, "
                "operaciones_idempotentes, aceptaciones_condiciones, clientes, "
                "usuario_roles, auditoria, usuarios, condiciones_versiones, "
                "trabajos, eventos_salida, auth_users CASCADE"
            )
        )
    yield motor
    motor.dispose()
