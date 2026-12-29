"""Pruebas de validación fail-fast y cabeceras de seguridad para producción."""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from altoque.composicion.app import crear_app
from altoque.composicion.config import Cobros, Configuracion, Entorno


def _cfg_prod_valida(**overrides: object) -> Configuracion:
    base: dict[str, object] = {
        "entorno": Entorno.PRODUCCION,
        "database_url": SecretStr("postgresql+psycopg://u:p@db.internal:5432/altoque"),
        "cursor_secret": SecretStr("k" * 32),
        "auth_url": "https://app.3daltoque.com",
        "auth_cookie_segura": True,
        "origenes_permitidos": "https://app.3daltoque.com",
        "public_api_url": "https://api.3daltoque.com",
        "storage_backend": "s3",
        "s3_endpoint": "https://s3.proveedor.com",
        "s3_access_key": SecretStr("access-ok"),
        "s3_secret_key": SecretStr("secret-ok"),
        "cobros": Cobros.REALES,
        "mp_access_token": SecretStr("mp-token-ok"),
        "mp_webhook_secret": SecretStr("mp-webhook-ok"),
    }
    base.update(overrides)
    return Configuracion(**base)  # type: ignore[arg-type]


def test_config_produccion_valida() -> None:
    cfg = _cfg_prod_valida()
    assert cfg.entorno is Entorno.PRODUCCION
    assert cfg.storage_backend == "s3"
    assert cfg.cobros is Cobros.REALES


@pytest.mark.parametrize(
    "campo,valor,mensaje",
    [
        ("auth_url", None, "ALTOQUE_AUTH_URL"),
        ("origenes_permitidos", "", "ALTOQUE_ORIGENES_PERMITIDOS"),
        ("storage_backend", "local", "ALTOQUE_STORAGE_BACKEND=s3"),
        ("public_api_url", "http://api.3daltoque.com", "HTTPS"),
        ("auth_cookie_segura", False, "ALTOQUE_AUTH_COOKIE_SEGURA"),
        ("cobros", Cobros.SIMULADOS, "ALTOQUE_ENTORNO=demo"),
        ("mp_access_token", None, "ALTOQUE_MP_ACCESS_TOKEN"),
        ("mp_webhook_secret", None, "ALTOQUE_MP_WEBHOOK_SECRET"),
    ],
)
def test_config_produccion_rechaza_insegura(campo: str, valor: object, mensaje: str) -> None:
    with pytest.raises(ValueError, match=mensaje):
        _cfg_prod_valida(**{campo: valor})


def test_cabeceras_seguridad_y_cors() -> None:
    cfg = Configuracion(
        entorno=Entorno.LOCAL,
        database_url=SecretStr("postgresql+psycopg://u:p@127.0.0.1:1/nada"),
        cursor_secret=SecretStr("x" * 32),
        origenes_permitidos="http://127.0.0.1:3000",
    )
    app = crear_app(cfg)
    client = TestClient(app)
    resp = client.get("/health/live", headers={"Origin": "http://127.0.0.1:3000"})
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
    assert "x-request-id" in resp.headers
