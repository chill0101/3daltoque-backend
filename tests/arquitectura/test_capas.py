"""Dominio y aplicación no dependen de la infraestructura."""

import ast
from pathlib import Path

import pytest

RAIZ = Path(__file__).parents[2] / "src" / "altoque"
INFRAESTRUCTURA = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "alembic",
    "psycopg",
    "pydantic",
    "httpx",
    "uvicorn",
)
PROHIBIDOS = {
    "dominio": (
        *INFRAESTRUCTURA,
        "altoque.aplicacion",
        "altoque.adaptadores",
        "altoque.composicion",
        "altoque.worker",
    ),
    "aplicacion": (
        *INFRAESTRUCTURA,
        "altoque.adaptadores",
        "altoque.composicion",
        "altoque.worker",
    ),
}


def _imports(archivo: Path) -> list[str]:
    nombres = []
    for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.Import):
            nombres += [alias.name for alias in nodo.names]
        elif isinstance(nodo, ast.ImportFrom):
            assert nodo.level == 0, f"{archivo}: usar imports absolutos"
            nombres += [f"{nodo.module}.{alias.name}" for alias in nodo.names]
    return nombres


@pytest.mark.parametrize("capa", PROHIBIDOS)
def test_capa_sin_dependencias_prohibidas(capa: str) -> None:
    archivos = list((RAIZ / capa).rglob("*.py"))
    assert archivos
    faltas = [
        f"{archivo.name}: {nombre}"
        for archivo in archivos
        for nombre in _imports(archivo)
        if any(nombre == p or nombre.startswith(p + ".") for p in PROHIBIDOS[capa])
    ]
    assert faltas == []
