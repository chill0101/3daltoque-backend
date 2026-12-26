import uuid
from datetime import timedelta

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, inspect, select

from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.cola import Cola, Evento, registrar_evento
from altoque.adaptadores.persistencia.tablas import auditoria, eventos_salida, trabajos
from altoque.composicion.app import crear_app
from tests.conftest import config_alembic, configuracion

pytestmark = pytest.mark.integracion
TIPO = "prueba.ocurrida"
TABLAS = {"eventos_salida", "trabajos", "auditoria"}


def efecto(conexion, payload) -> None:
    """Efecto observable: una fila de auditoría por ejecución confirmada."""
    conexion.execute(
        insert(auditoria).values(
            id=uuid.uuid4(),
            origen_proceso="prueba",
            entidad_tipo="prueba",
            entidad_id=uuid.UUID(payload["id"]),
            accion="efecto",
            resultado="ok",
            correlacion_id="c",
            ocurrido_en=func.now(),
        )
    )


def evento(clave: str = "clave-1") -> Evento:
    return Evento(TIPO, "prueba", uuid.uuid4(), "corr-1", clave, {"id": str(uuid.uuid4())})


def crear_cola(motor, reloj, manejador=efecto, identidad="w1", max_intentos=3) -> Cola:
    return Cola(
        motor,
        reloj,
        {TIPO: manejador},
        identidad=identidad,
        max_intentos=max_intentos,
        reserva=timedelta(seconds=60),
        espera=timedelta(seconds=30),
    )


def contar(motor, tabla) -> int:
    with motor.connect() as conexion:
        return conexion.execute(select(func.count()).select_from(tabla)).scalar_one()


def estado(motor) -> str:
    with motor.connect() as conexion:
        return conexion.execute(select(trabajos.c.estado)).scalar_one()


def publicar(motor, reloj, item) -> bool:
    with motor.begin() as conexion:
        return registrar_evento(conexion, item, reloj)


def test_migraciones_aplican_revierten_y_reaplican(url_pruebas: str) -> None:
    config = config_alembic(url_pruebas)
    motor = crear_motor(url_pruebas)
    command.upgrade(config, "head")
    assert TABLAS <= set(inspect(motor).get_table_names())
    command.downgrade(config, "base")
    assert not TABLAS & set(inspect(motor).get_table_names())
    command.upgrade(config, "head")
    command.check(config)  # Las tablas del código coinciden con las migraciones.
    motor.dispose()


def test_ready_con_base(motor, url_pruebas: str) -> None:
    cliente = TestClient(crear_app(configuracion(url_pruebas)))
    assert cliente.get("/health/ready").status_code == 200


def test_evento_repetido_produce_un_efecto(motor, reloj) -> None:
    item = evento()
    assert publicar(motor, reloj, item) is True
    assert publicar(motor, reloj, item) is False
    cola = crear_cola(motor, reloj)
    assert cola.procesar_uno() is True
    assert cola.procesar_uno() is False
    assert contar(motor, auditoria) == 1
    assert estado(motor) == "completado"


def test_evento_revertido_no_queda_registrado(motor, reloj) -> None:
    with pytest.raises(RuntimeError), motor.begin() as conexion:
        registrar_evento(conexion, evento(), reloj)
        raise RuntimeError("falla del hecho de negocio")
    assert contar(motor, eventos_salida) == 0


def test_reserva_abandonada_se_recupera_una_vez(motor, reloj) -> None:
    publicar(motor, reloj, evento())
    caido = crear_cola(motor, reloj, identidad="caido")
    caido.publicar_pendientes()
    abandonado = caido.reservar()
    assert abandonado is not None
    relevo = crear_cola(motor, reloj, identidad="relevo")
    assert relevo.reservar() is None  # La reserva sigue vigente.
    reloj.avanzar(timedelta(seconds=61))
    assert relevo.reservar() == abandonado
    assert caido.ejecutar(abandonado) is False  # El proceso viejo ya no es dueño.
    assert relevo.ejecutar(abandonado) is True
    assert relevo.ejecutar(abandonado) is False
    assert contar(motor, auditoria) == 1


def test_fallo_revierte_el_efecto_y_agota_reintentos(motor, reloj) -> None:
    def falla(conexion, payload) -> None:
        efecto(conexion, payload)
        raise ValueError("falla inducida")

    publicar(motor, reloj, evento())
    cola = crear_cola(motor, reloj, manejador=falla, max_intentos=2)
    assert cola.procesar_uno() is True
    assert estado(motor) == "pendiente"
    assert cola.procesar_uno() is False  # Respeta la espera.
    reloj.avanzar(timedelta(seconds=31))
    assert cola.procesar_uno() is True
    assert estado(motor) == "fallido"
    assert contar(motor, auditoria) == 0


def test_dos_procesos_reservan_trabajos_distintos(motor, reloj) -> None:
    publicar(motor, reloj, evento("a"))
    publicar(motor, reloj, evento("b"))
    uno = crear_cola(motor, reloj, identidad="uno")
    dos = crear_cola(motor, reloj, identidad="dos")
    uno.publicar_pendientes()
    primero, segundo = uno.reservar(), dos.reservar()
    assert primero and segundo and primero != segundo
