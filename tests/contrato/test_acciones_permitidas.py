"""Contrasta CATALOGO_ACCIONES contra docs-hidden-vigente/docs/diseno/acciones-permitidas.md."""

import re
from pathlib import Path

from altoque.dominio.acciones import ACCIONES_POR_CAPACIDAD_ADMIN, CATALOGO_ACCIONES

CATALOGO_DOC = (
    Path(__file__).parents[3] / "docs-hidden-vigente" / "docs" / "diseno" / "acciones-permitidas.md"
)


def test_catalogo_acciones_formato_verbo_recurso() -> None:
    patron = re.compile(r"^[a-z]+(_[a-z]+)+$")
    assert CATALOGO_ACCIONES
    for acc in CATALOGO_ACCIONES:
        assert patron.match(acc), f"Acción fuera de formato verbo_recurso: {acc}"


def test_capacidades_admin_pertenecen_al_catalogo() -> None:
    for cap, acciones in ACCIONES_POR_CAPACIDAD_ADMIN.items():
        assert cap in {"soporte", "moderacion", "reportes"}
        assert set(acciones).issubset(CATALOGO_ACCIONES)


def test_catalogo_sincronizado_con_documentacion() -> None:
    if not CATALOGO_DOC.exists():
        return
    texto = CATALOGO_DOC.read_text(encoding="utf-8")
    en_doc = set(re.findall(r"^\|\s*`([a-z_]+)`\s*\|", texto, flags=re.MULTILINE))
    assert en_doc == set(CATALOGO_ACCIONES)
