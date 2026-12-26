"""Endpoints de control exclusivo para pruebas automatizadas por agentes (C-12).

Solo se montan cuando `ALTOQUE_ENTORNO=prueba`. Nunca existen en demo ni produccion.
"""

from datetime import datetime, timedelta

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from altoque.adaptadores.reloj import RelojAjustable


class AjusteRelojInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fijar_en: datetime | None = None
    avanzar_segundos: int | None = None
    reiniciar: bool = False


def crear_router_pruebas(reloj: RelojAjustable) -> APIRouter:
    router = APIRouter(prefix="/__test", include_in_schema=False)

    @router.get("/clock")
    def obtener_reloj() -> dict[str, str]:
        return {"ahora": reloj.ahora().isoformat()}

    @router.post("/clock")
    def ajustar_reloj(datos: AjusteRelojInput) -> dict[str, str]:
        if datos.reiniciar:
            reloj.reiniciar()
        if datos.fijar_en is not None:
            reloj.fijar(datos.fijar_en)
        if datos.avanzar_segundos is not None:
            reloj.avanzar(timedelta(seconds=datos.avanzar_segundos))
        return {"ahora": reloj.ahora().isoformat()}

    return router
