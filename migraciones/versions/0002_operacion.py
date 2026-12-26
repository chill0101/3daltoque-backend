"""Tablas eventos_salida, trabajos y auditoria."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_ESTADOS = "'pendiente', 'en_proceso', 'completado', 'fallido'"


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "eventos_salida",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("tipo", sa.Text, nullable=False),
        sa.Column("version_contrato", sa.Integer, nullable=False),
        sa.Column("entidad_tipo", sa.Text, nullable=False),
        sa.Column("entidad_id", sa.Uuid, nullable=False),
        sa.Column("version_entidad", sa.Text),
        sa.Column("correlacion_id", sa.Text, nullable=False),
        sa.Column("clave_evento", sa.Text, nullable=False),
        sa.Column("payload_minimo", JSONB, nullable=False),
        _instante("ocurrido_en"),
        sa.Column("estado_publicacion", sa.Text, nullable=False),
        sa.UniqueConstraint("clave_evento", name="uq_eventos_salida_clave_evento"),
        sa.CheckConstraint(f"estado_publicacion IN ({_ESTADOS})", name="ck_eventos_salida_estado"),
    )
    op.create_index(
        "ix_eventos_salida_pendientes", "eventos_salida", ["estado_publicacion", "ocurrido_en"]
    )
    op.create_table(
        "trabajos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("evento_salida_id", sa.Uuid, sa.ForeignKey("eventos_salida.id")),
        sa.Column("tipo", sa.Text, nullable=False),
        sa.Column("clave_deduplicacion", sa.Text, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("intentos", sa.Integer, nullable=False),
        _instante("proxima_ejecucion_en"),
        _instante("reservado_hasta", nullable=True),
        sa.Column("reservado_por", sa.Text),
        sa.Column("ultimo_error", sa.Text),
        _instante("creado_en"),
        sa.UniqueConstraint("tipo", "clave_deduplicacion", name="uq_trabajos_tipo_clave"),
        sa.CheckConstraint(f"estado IN ({_ESTADOS})", name="ck_trabajos_estado"),
    )
    op.create_index("ix_trabajos_disponibles", "trabajos", ["estado", "proxima_ejecucion_en"])
    op.create_index("ix_trabajos_en_proceso_reserva", "trabajos", ["estado", "reservado_hasta"])
    op.create_table(
        "auditoria",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("actor_usuario_id", sa.Uuid),
        sa.Column("origen_proceso", sa.Text),
        sa.Column("entidad_tipo", sa.Text, nullable=False),
        sa.Column("entidad_id", sa.Uuid, nullable=False),
        sa.Column("accion", sa.Text, nullable=False),
        sa.Column("resultado", sa.Text, nullable=False),
        sa.Column("motivo", sa.Text),
        sa.Column("correlacion_id", sa.Text, nullable=False),
        sa.Column("datos_pertinentes", JSONB),
        _instante("ocurrido_en"),
    )


def downgrade() -> None:
    op.drop_table("auditoria")
    op.drop_table("trabajos")
    op.drop_table("eventos_salida")
