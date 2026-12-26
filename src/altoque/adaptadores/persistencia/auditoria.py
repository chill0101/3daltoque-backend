"""Helper append-only de auditoría con correlación (RNF-06, PD-12)."""

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import Connection, insert

from altoque.adaptadores.persistencia.tablas import auditoria
from altoque.aplicacion.puertos import Reloj


def registrar_auditoria(
    conexion: Connection,
    *,
    reloj: Reloj,
    entidad_tipo: str,
    entidad_id: uuid.UUID,
    accion: str,
    resultado: str,
    correlacion_id: str,
    actor_usuario_id: uuid.UUID | None = None,
    origen_proceso: str | None = None,
    motivo: str | None = None,
    datos_pertinentes: Mapping[str, Any] | None = None,
) -> uuid.UUID:
    registro_id = uuid.uuid4()
    conexion.execute(
        insert(auditoria).values(
            id=registro_id,
            actor_usuario_id=actor_usuario_id,
            origen_proceso=origen_proceso,
            entidad_tipo=entidad_tipo,
            entidad_id=entidad_id,
            accion=accion,
            resultado=resultado,
            motivo=motivo,
            correlacion_id=correlacion_id,
            datos_pertinentes=dict(datos_pertinentes) if datos_pertinentes is not None else None,
            ocurrido_en=reloj.ahora(),
        )
    )
    return registro_id
