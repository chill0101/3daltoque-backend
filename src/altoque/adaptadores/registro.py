"""Logs estructurados con lista cerrada de campos (RNF-07, RNF-11).

Solo se serializan los campos de `CAMPOS`. Cuerpos, cabeceras y secretos quedan
fuera porque ningún otro atributo llega a la salida.
"""

import json
import logging
import traceback
from datetime import UTC, datetime

CAMPOS = ("request_id", "accion", "resultado", "duracion_ms", "entorno", "cobros", "trabajo_id")


class FormateadorJson(logging.Formatter):
    def __init__(self, servicio: str) -> None:
        super().__init__()
        self._servicio = servicio

    def format(self, record: logging.LogRecord) -> str:
        datos: dict[str, object] = {
            "momento": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "nivel": record.levelname,
            "servicio": self._servicio,
            "mensaje": record.getMessage(),
        }
        datos.update({c: getattr(record, c) for c in CAMPOS if hasattr(record, c)})
        if record.exc_info and record.exc_info[0] is not None:
            # El texto de una excepción puede contener datos privados: se registra
            # el tipo y la pila, sin el mensaje.
            datos["excepcion"] = record.exc_info[0].__name__
            datos["pila"] = traceback.format_tb(record.exc_info[2])
        return json.dumps(datos, ensure_ascii=False, default=str)


def configurar_registro(servicio: str) -> logging.Logger:
    logger = logging.getLogger("altoque")
    manejador = logging.StreamHandler()
    manejador.setFormatter(FormateadorJson(servicio))
    logger.handlers[:] = [manejador]
    logger.setLevel(logging.INFO)
    return logger
