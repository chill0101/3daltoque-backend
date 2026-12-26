"""Tablas de operación según docs/modelo-datos/modelo-logico.md."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

# Provisional: el modelo lógico nombra EstadoTrabajo sin enumerar sus valores.
ESTADOS_TRABAJO = ("pendiente", "en_proceso", "completado", "fallido")
_VALORES = ", ".join(f"'{v}'" for v in ESTADOS_TRABAJO)


def _instante(nombre: str, nullable: bool = False) -> Column[object]:
    return Column(nombre, DateTime(timezone=True), nullable=nullable)


eventos_salida = Table(
    "eventos_salida",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("tipo", Text, nullable=False),
    Column("version_contrato", Integer, nullable=False),
    Column("entidad_tipo", Text, nullable=False),
    Column("entidad_id", Uuid, nullable=False),
    Column("version_entidad", Text),
    Column("correlacion_id", Text, nullable=False),
    Column("clave_evento", Text, nullable=False),
    Column("payload_minimo", JSONB, nullable=False),
    _instante("ocurrido_en"),
    Column("estado_publicacion", Text, nullable=False),
    UniqueConstraint("clave_evento", name="uq_eventos_salida_clave_evento"),
    CheckConstraint(f"estado_publicacion IN ({_VALORES})", name="ck_eventos_salida_estado"),
    Index("ix_eventos_salida_pendientes", "estado_publicacion", "ocurrido_en"),
)

trabajos = Table(
    "trabajos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("evento_salida_id", Uuid, ForeignKey("eventos_salida.id")),
    Column("tipo", Text, nullable=False),
    Column("clave_deduplicacion", Text, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("estado", Text, nullable=False),
    Column("intentos", Integer, nullable=False),
    _instante("proxima_ejecucion_en"),
    _instante("reservado_hasta", nullable=True),
    Column("reservado_por", Text),
    Column("ultimo_error", Text),
    _instante("creado_en"),
    UniqueConstraint("tipo", "clave_deduplicacion", name="uq_trabajos_tipo_clave"),
    CheckConstraint(f"estado IN ({_VALORES})", name="ck_trabajos_estado"),
    Index("ix_trabajos_disponibles", "estado", "proxima_ejecucion_en"),
    Index("ix_trabajos_en_proceso_reserva", "estado", "reservado_hasta"),
)

# La FK actor_usuario_id -> usuarios se agrega con la migración de identidad.
auditoria = Table(
    "auditoria",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("actor_usuario_id", Uuid),
    Column("origen_proceso", Text),
    Column("entidad_tipo", Text, nullable=False),
    Column("entidad_id", Uuid, nullable=False),
    Column("accion", Text, nullable=False),
    Column("resultado", Text, nullable=False),
    Column("motivo", Text),
    Column("correlacion_id", Text, nullable=False),
    Column("datos_pertinentes", JSONB),
    _instante("ocurrido_en"),
)
