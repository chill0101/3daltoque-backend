import json
import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from altoque.adaptadores.registro import FormateadorJson
from altoque.aplicacion.paginacion import CodificadorCursor, validar_limite
from altoque.composicion.app import crear_app
from altoque.composicion.config import ConfiguracionInvalida, cargar_configuracion
from altoque.dominio.errores import ErrorAplicacion
from tests.conftest import configuracion

SECRETO = "clave-super-secreta-123456"


class Capturador(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lineas: list[str] = []
        self.setFormatter(FormateadorJson("api"))

    def emit(self, record: logging.LogRecord) -> None:
        self.lineas.append(self.format(record))


class Entrada(BaseModel):
    password: str
    cantidad: int


@pytest.fixture
def cliente_y_logs():
    app = crear_app(configuracion())

    @app.get("/prueba/falla")
    def falla() -> None:
        raise RuntimeError(f"detalle interno {SECRETO}")

    @app.post("/prueba/entrada")
    def entrada(datos: Entrada) -> None:
        return None

    capturador = Capturador()
    logger = logging.getLogger("altoque")
    logger.addHandler(capturador)
    yield TestClient(app), capturador.lineas
    logger.removeHandler(capturador)


def test_variable_ausente_se_nombra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALTOQUE_ENTORNO", "local")
    monkeypatch.setenv("ALTOQUE_CURSOR_SECRET", "x" * 32)
    monkeypatch.delenv("ALTOQUE_DATABASE_URL", raising=False)
    with pytest.raises(ConfiguracionInvalida, match="ALTOQUE_DATABASE_URL"):
        cargar_configuracion()


@pytest.mark.parametrize("entorno", ["local", "prueba", "produccion"])
def test_cobros_simulados_solo_en_demo(monkeypatch: pytest.MonkeyPatch, entorno: str) -> None:
    monkeypatch.setenv("ALTOQUE_ENTORNO", entorno)
    monkeypatch.setenv("ALTOQUE_DATABASE_URL", f"postgresql://u:{SECRETO}@h/db")
    monkeypatch.setenv("ALTOQUE_CURSOR_SECRET", "x" * 32)
    monkeypatch.setenv("ALTOQUE_COBROS", "simulados")
    with pytest.raises(ConfiguracionInvalida) as error:
        cargar_configuracion()
    assert SECRETO not in str(error.value)


def test_logs_y_errores_excluyen_secretos(cliente_y_logs) -> None:
    cliente, lineas = cliente_y_logs
    respuesta = cliente.post(
        f"/prueba/entrada?token={SECRETO}",
        json={"password": SECRETO, "cantidad": SECRETO},
        headers={"Authorization": f"Bearer {SECRETO}"},
    )
    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["code"] == "validation_failed"
    assert cuerpo["field_errors"][0]["field"] == "cantidad"
    assert SECRETO not in respuesta.text
    registro = [json.loads(linea) for linea in lineas]
    assert any(r.get("request_id") == cuerpo["request_id"] for r in registro)
    assert SECRETO not in "".join(lineas)


def test_error_no_controlado(cliente_y_logs) -> None:
    cliente, lineas = cliente_y_logs
    respuesta = cliente.get("/prueba/falla")
    assert respuesta.status_code == 500
    assert set(respuesta.json()) == {"code", "message", "request_id"}
    assert respuesta.headers["X-Request-Id"] == respuesta.json()["request_id"]
    assert SECRETO not in respuesta.text
    assert any("RuntimeError" in linea for linea in lineas)
    assert SECRETO not in "".join(lineas)


def test_ruta_inexistente_usa_el_formato_comun(cliente_y_logs) -> None:
    cliente, _ = cliente_y_logs
    respuesta = cliente.get("/no-existe")
    assert respuesta.status_code == 404
    assert respuesta.json()["code"] == "resource_unavailable"


def test_request_id_del_cliente_se_valida(cliente_y_logs) -> None:
    cliente, _ = cliente_y_logs
    valido = cliente.get("/health/live", headers={"X-Request-Id": "abc-12345678"})
    invalido = cliente.get("/health/live", headers={"X-Request-Id": "con espacios !"})
    assert valido.headers["X-Request-Id"] == "abc-12345678"
    assert invalido.headers["X-Request-Id"] != "con espacios !"


def test_salud_sin_base(cliente_y_logs) -> None:
    cliente, _ = cliente_y_logs
    assert cliente.get("/health/live").status_code == 200
    assert cliente.get("/health/ready").status_code == 503


def test_cursor_ida_y_vuelta_y_alterado() -> None:
    codificador = CodificadorCursor(b"s" * 32)
    cursor = codificador.codificar(["2026-11-29", "id-1"], "u1:cliente")
    assert codificador.decodificar(cursor, "u1:cliente") == ["2026-11-29", "id-1"]
    alterado = cursor[:-4] + ("AAA=" if not cursor.endswith("AAA=") else "BBB=")
    for malo, ambito in [(alterado, "u1:cliente"), (cursor, "u1:maker"), ("ñ%%", "u1:cliente")]:
        with pytest.raises(ErrorAplicacion) as error:
            codificador.decodificar(malo, ambito)
        assert error.value.code == "validation_failed"


def test_limites_dc28() -> None:
    assert validar_limite(None) == 20
    assert validar_limite(1) == 1
    assert validar_limite(100) == 100
    for fuera in (0, 101):
        with pytest.raises(ErrorAplicacion):
            validar_limite(fuera)


def test_reloj_controlable(reloj) -> None:
    from datetime import timedelta

    antes = reloj.ahora()
    reloj.avanzar(timedelta(hours=8))
    assert reloj.ahora() - antes == timedelta(hours=8)
