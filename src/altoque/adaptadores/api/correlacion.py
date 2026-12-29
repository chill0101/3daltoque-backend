import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

from altoque.adaptadores.api.errores import ERROR_INTERNO, respuesta_error

_ID_VALIDO = re.compile(r"[A-Za-z0-9._-]{8,64}")
logger = logging.getLogger("altoque.api")


def registrar_correlacion(app: FastAPI) -> None:
    @app.middleware("http")
    async def _correlacion(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        recibido = request.headers.get("x-request-id", "")
        request_id = recibido if _ID_VALIDO.fullmatch(recibido) else uuid.uuid4().hex
        request.state.request_id = request_id
        inicio = time.perf_counter()
        try:
            respuesta = await call_next(request)
        except Exception:
            logger.exception("error no controlado", extra={"request_id": request_id})
            respuesta = respuesta_error(
                request, 500, ERROR_INTERNO, "Ocurrió un error. Conservá el identificador."
            )
        respuesta.headers["X-Request-Id"] = request_id
        # Por ejemplo, la renovación de sesión, también en respuestas de error.
        for nombre, valor in getattr(request.state, "cabeceras_respuesta", ()):
            respuesta.headers.append(nombre, valor)
        respuesta.headers.setdefault("X-Content-Type-Options", "nosniff")
        respuesta.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        respuesta.headers.setdefault("Cache-Control", "no-store")
        # Se registra la plantilla de la ruta: la URL real puede traer datos privados.
        ruta = getattr(request.scope.get("route"), "path", "sin_ruta")
        logger.info(
            "peticion",
            extra={
                "request_id": request_id,
                "accion": f"{request.method} {ruta}",
                "resultado": respuesta.status_code,
                "duracion_ms": round((time.perf_counter() - inicio) * 1000, 1),
            },
        )
        return respuesta
