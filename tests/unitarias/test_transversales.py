from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from altoque.adaptadores.persistencia.geografia import distancia_postgis_metros, esta_en_caba
from altoque.adaptadores.persistencia.idempotencia import (
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.composicion.app import crear_app
from altoque.composicion.config import Configuracion
from altoque.dominio.dinero import Dinero, formatear_importe, parsear_importe
from altoque.dominio.errores import ErrorAplicacion
from altoque.dominio.geografia import Coordenada, calcular_zona_mapa, distancia_metros


def test_dinero_precision_y_moneda() -> None:
    d = Dinero.desde_str("10000.005", "ARS")
    assert d.como_dict() == {"importe": "10000.01", "moneda": "ARS"}
    assert formatear_importe(parsear_importe("250.1")) == "250.10"
    assert d.multiplicar(3).como_dict()["importe"] == "30000.03"
    with pytest.raises(ValueError):
        Dinero(Decimal("10"), "ars")


def test_zona_mapa_oculta_domicilio_exacto() -> None:
    a = calcular_zona_mapa(-34.60370, -58.38160)
    b = calcular_zona_mapa(-34.60375, -58.38165)
    assert a.celda_id == b.celda_id
    assert (a.lat, a.lon) == (b.lat, b.lon)
    assert a.tamano_metros == 1000
    assert distancia_metros(Coordenada(-34.6037, -58.3816), Coordenada(-34.6037, -58.3816)) == 0.0


def test_idempotencia_huella_y_clave() -> None:
    assert huella_contenido({"b": 2, "a": 1}) == huella_contenido({"a": 1, "b": 2})
    assert huella_contenido({"a": 1}) != huella_contenido({"a": 2})
    assert validar_clave_idempotencia(" clave-1 ") == "clave-1"
    with pytest.raises(ErrorAplicacion):
        validar_clave_idempotencia("")


def test_router_pruebas_solo_en_prueba() -> None:
    cfg_prueba = Configuracion(
        entorno="prueba",
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/nada",
        cursor_secret="x" * 32,
    )
    cliente_prueba = TestClient(crear_app(cfg_prueba))
    fijo = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    r = cliente_prueba.post("/__test/clock", json={"fijar_en": fijo.isoformat()})
    assert r.status_code == 200
    r2 = cliente_prueba.post("/__test/clock", json={"avanzar_segundos": 3600})
    assert datetime.fromisoformat(r2.json()["ahora"]) == fijo + timedelta(hours=1)

    cfg_prod = Configuracion(
        entorno="produccion",
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/nada",
        cursor_secret="x" * 32,
        auth_url="https://auth.ejemplo.test",
        origenes_permitidos="https://app.ejemplo.test",
        public_api_url="https://api.ejemplo.test",
        storage_backend="s3",
        s3_endpoint="https://s3.ejemplo.test",
        s3_access_key="ak-test",
        s3_secret_key="sk-test",
    )
    assert TestClient(crear_app(cfg_prod)).get("/__test/clock").status_code == 404


@pytest.mark.integracion
def test_postgis_perimetro_caba_y_distancia(motor) -> None:
    with motor.connect() as cx:
        # Obelisco (CABA)
        assert esta_en_caba(cx, -34.6037, -58.3816) is True
        # La Plata (fuera de CABA)
        assert esta_en_caba(cx, -34.9205, -57.9536) is False
        # Distancia Obelisco -> Plaza de Mayo ≈ 1 km
        dist = distancia_postgis_metros(cx, -34.6037, -58.3816, -34.6083, -58.3712)
        assert 900 < dist < 1300
