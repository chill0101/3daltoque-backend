"""Tablas de chat, revisión de resultado y entrega (F12, F13, F15, F16, F17, F19, F22)."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "revisiones_resultado",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("pedido_id", sa.Uuid, sa.ForeignKey("pedidos.id"), nullable=False),
        sa.Column("numero", sa.Integer, nullable=False),
        sa.Column("presentada_por", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("comentario_maker", sa.Text),
        _instante("presentada_en", nullable=True),
        _instante("creado_en"),
        sa.UniqueConstraint("pedido_id", "numero", name="uq_revisiones_pedido_numero"),
        sa.UniqueConstraint("pedido_id", "id", name="uq_revisiones_pedido_id"),
    )
    op.create_table(
        "evidencias",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("revision_id", sa.Uuid, sa.ForeignKey("revisiones_resultado.id"), nullable=False),
        sa.Column("archivo_id", sa.Uuid, sa.ForeignKey("archivos.id"), nullable=False),
        sa.Column("descripcion", sa.Text),
        sa.Column("orden", sa.Integer, nullable=False),
        sa.UniqueConstraint("revision_id", "archivo_id", name="uq_evidencias_revision_archivo"),
        sa.UniqueConstraint("revision_id", "orden", name="uq_evidencias_revision_orden"),
    )
    op.create_table(
        "decisiones_revision",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("revision_id", sa.Uuid, sa.ForeignKey("revisiones_resultado.id"), nullable=False),
        sa.Column("cliente_id", sa.Uuid, sa.ForeignKey("clientes.usuario_id"), nullable=False),
        sa.Column("decision", sa.Text, nullable=False),
        sa.Column("observacion", sa.Text),
        sa.Column("clave_operacion", sa.Text, nullable=False),
        _instante("decidida_en"),
        sa.UniqueConstraint(
            "revision_id", "cliente_id", "clave_operacion", name="uq_decisiones_revision_clave"
        ),
    )
    op.create_table(
        "puntos_encuentro",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("ubicacion_id", sa.Uuid, sa.ForeignKey("ubicaciones.id"), nullable=False),
        sa.Column("creado_por", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("etiqueta", sa.Text, nullable=False),
        sa.Column("indicaciones", sa.Text),
        sa.Column("activo", sa.Boolean, nullable=False, server_default="true"),
        _instante("creado_en"),
    )
    op.create_table(
        "entregas",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("pedido_id", sa.Uuid, sa.ForeignKey("pedidos.id"), nullable=False),
        sa.Column("revision_aprobada_id", sa.Uuid, nullable=False),
        sa.Column("punto_encuentro_id", sa.Uuid, sa.ForeignKey("puntos_encuentro.id")),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("fecha_hora_acordada", nullable=True),
        _instante("acordada_en", nullable=True),
        _instante("completada_en", nullable=True),
        sa.Column("clave_operacion_cierre", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("propuesta_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        sa.Column("aceptada_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        sa.UniqueConstraint("pedido_id", name="uq_entregas_pedido_id"),
        sa.ForeignKeyConstraint(
            ["pedido_id", "revision_aprobada_id"],
            ["revisiones_resultado.pedido_id", "revisiones_resultado.id"],
            name="fk_entregas_revision_pedido",
        ),
    )
    op.create_table(
        "confirmaciones_entrega",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("entrega_id", sa.Uuid, sa.ForeignKey("entregas.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("mecanismo", sa.Text, nullable=False),
        sa.Column("verificacion_ref", sa.Text),
        sa.Column("resultado", sa.Text, nullable=False),
        sa.Column("clave_operacion", sa.Text, nullable=False),
        _instante("confirmada_en"),
        sa.UniqueConstraint(
            "entrega_id", "actor_id", "clave_operacion", name="uq_confirmaciones_clave"
        ),
    )
    op.create_table(
        "mensajes",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("conversacion_id", sa.Uuid, sa.ForeignKey("conversaciones.id"), nullable=False),
        sa.Column("remitente_id", sa.Uuid, nullable=False),
        sa.Column("clave_cliente", sa.Text, nullable=False),
        sa.Column("texto", sa.Text),
        _instante("enviado_en"),
        sa.UniqueConstraint(
            "conversacion_id", "remitente_id", "clave_cliente", name="uq_mensajes_clave_cliente"
        ),
        sa.ForeignKeyConstraint(
            ["conversacion_id", "remitente_id"],
            [
                "participantes_conversacion.conversacion_id",
                "participantes_conversacion.usuario_id",
            ],
            name="fk_mensajes_participante",
        ),
    )
    op.create_table(
        "mensaje_archivos",
        sa.Column("mensaje_id", sa.Uuid, sa.ForeignKey("mensajes.id"), primary_key=True),
        sa.Column("archivo_id", sa.Uuid, sa.ForeignKey("archivos.id"), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("mensaje_archivos")
    op.drop_table("mensajes")
    op.drop_table("confirmaciones_entrega")
    op.drop_table("entregas")
    op.drop_table("puntos_encuentro")
    op.drop_table("decisiones_revision")
    op.drop_table("evidencias")
    op.drop_table("revisiones_resultado")
