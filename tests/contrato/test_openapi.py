"""Toda ruta implementada existe en el contrato publicado."""

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts

from altoque.composicion.app import crear_app
from tests.conftest import configuracion

CONTRATO = Path(__file__).parents[2] / "contrato" / "openapi.json"


def operaciones_del_contrato() -> set[tuple[str, str]]:
    documento = json.loads(CONTRATO.read_text(encoding="utf-8"))
    base = documento["servers"][0]["url"]
    operaciones = set()
    for ruta, item in documento["paths"].items():
        for metodo, operacion in item.items():
            if metodo not in {"get", "post", "put", "patch", "delete"}:
                continue
            servidores = operacion.get("servers") or item.get("servers")
            prefijo = (servidores[0]["url"] if servidores else base).rstrip("/")
            operaciones.add((metodo.upper(), prefijo + ruta))
    return operaciones


def rutas_sin_contrato(app: FastAPI) -> set[tuple[str, str]]:
    implementadas = {
        (metodo, str(contexto.path))
        for contexto in iter_route_contexts(app.routes)
        for metodo in contexto.methods or ()
        if not str(contexto.path).startswith(("/__test/", "/__storage/"))
    }
    assert implementadas, "no se detectaron rutas"
    return implementadas - operaciones_del_contrato()


def test_rutas_implementadas_en_contrato() -> None:
    assert rutas_sin_contrato(crear_app(configuracion())) == set()


def test_todas_las_operaciones_fastapi_implementadas() -> None:
    app = crear_app(configuracion())
    implementadas = {
        (metodo, str(contexto.path))
        for contexto in iter_route_contexts(app.routes)
        for metodo in contexto.methods or ()
        if not str(contexto.path).startswith(("/__test/", "/__storage/"))
    }
    esperadas = {op for op in operaciones_del_contrato() if not op[1].startswith("/api/auth/")}
    assert len(esperadas) == 85
    assert esperadas - implementadas == set()
    assert implementadas - esperadas == set()


def test_detecta_una_ruta_ausente() -> None:
    app = crear_app(configuracion())
    app.add_api_route("/api/v1/inventada", lambda: None)
    assert rutas_sin_contrato(app) == {("GET", "/api/v1/inventada")}
