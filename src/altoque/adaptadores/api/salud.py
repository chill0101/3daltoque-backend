from collections.abc import Callable

from fastapi import APIRouter, Response


def crear_router_salud(comprobar_dependencias: Callable[[], bool]) -> APIRouter:
    router = APIRouter()

    @router.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/health/ready")
    def ready(response: Response) -> dict[str, str]:
        if not comprobar_dependencias():
            response.status_code = 503
            return {"status": "unavailable"}
        return {"status": "ok"}

    return router
