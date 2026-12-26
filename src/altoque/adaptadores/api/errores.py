"""Respuestas de error según el esquema `Error` del OpenAPI vigente.

DIF-05-01 sigue abierta (RFC 9457 frente a OpenAPI). El formato vive solo en este
módulo para que su cambio quede acotado.
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from altoque.dominio import errores as e

ESTADOS = {
    e.AUTHENTICATION_REQUIRED: 401,
    e.REAUTHENTICATION_REQUIRED: 401,
    e.ACTION_FORBIDDEN: 403,
    e.RESOURCE_UNAVAILABLE: 404,
    e.IDEMPOTENCY_CONFLICT: 409,
    e.VERSION_CONFLICT: 409,
    e.OFFER_EXPIRED: 409,
    e.REQUEST_CLOSED: 409,
    e.PROFILE_SETUP_REQUIRED: 409,
    e.CHAT_READ_ONLY: 409,
    e.REOPEN_REJECTED: 409,
    e.FOUNDER_CAPACITY_EXHAUSTED: 409,
    e.MEMBERSHIP_REQUIRED: 409,
    e.VALIDATION_FAILED: 422,
    e.USAGE_LIMIT_REACHED: 429,
    e.INTEGRATION_UNAVAILABLE: 503,
}

ERROR_INTERNO = "internal_error"


def respuesta_error(
    request: Request,
    estado: int,
    code: str,
    message: str,
    campos: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    cuerpo: dict[str, object] = {
        "code": code,
        "message": message,
        "request_id": request.state.request_id,
    }
    if campos:
        cuerpo["field_errors"] = campos
    return JSONResponse(cuerpo, status_code=estado, headers=headers)


def registrar_manejadores(app: FastAPI) -> None:
    @app.exception_handler(e.ErrorAplicacion)
    async def _aplicacion(request: Request, error: e.ErrorAplicacion) -> JSONResponse:
        campos = [{"field": c.field, "message": c.message} for c in error.campos]
        return respuesta_error(request, ESTADOS[error.code], error.code, error.message, campos)

    @app.exception_handler(RequestValidationError)
    async def _validacion(request: Request, error: RequestValidationError) -> JSONResponse:
        # No se devuelve el valor recibido: puede ser un secreto.
        campos = [
            {
                "field": ".".join(str(p) for p in item["loc"][1:]) or str(item["loc"][0]),
                "message": item["msg"],
            }
            for item in error.errors()
        ]
        return respuesta_error(
            request, 422, e.VALIDATION_FAILED, "Revisá los datos enviados.", campos
        )

    @app.exception_handler(HTTPException)
    async def _http(request: Request, error: HTTPException) -> JSONResponse:
        code, message = {
            400: (e.VALIDATION_FAILED, "Revisá los datos enviados."),
            401: (e.AUTHENTICATION_REQUIRED, "Iniciá sesión para continuar."),
            403: (e.ACTION_FORBIDDEN, "La acción no está permitida."),
            404: (e.RESOURCE_UNAVAILABLE, "El recurso no está disponible."),
            405: (e.ACTION_FORBIDDEN, "El método no está permitido."),
            429: (e.USAGE_LIMIT_REACHED, "Alcanzaste el límite de uso temporal."),
        }.get(error.status_code, (ERROR_INTERNO, "La solicitud no pudo procesarse."))
        headers = dict(error.headers) if error.headers else None
        return respuesta_error(request, error.status_code, code, message, headers=headers)
