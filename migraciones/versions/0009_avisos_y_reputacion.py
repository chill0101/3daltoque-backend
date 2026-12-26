"""Tablas de notificaciones, preferencias y valoraciones (F14, F18)."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "preferencias_notificacion",
        sa.Column("usuario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), primary_key=True),
        sa.Column("tipo_aviso", sa.Text, primary_key=True),
        sa.Column("canal", sa.Text, primary_key=True),
        sa.Column("activo", sa.Boolean, nullable=False),
        _instante("actualizado_en"),
    )
    op.create_table(
        "notificaciones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("evento_salida_id", sa.Uuid, sa.ForeignKey("eventos_salida.id"), nullable=False),
        sa.Column("destinatario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("tipo_aviso", sa.Text, nullable=False),
        sa.Column("titulo", sa.Text, nullable=False),
        sa.Column("texto", sa.Text, nullable=False),
        sa.Column("recurso_tipo", sa.Text, nullable=False),
        sa.Column("recurso_id", sa.Uuid, nullable=False),
        sa.Column("visible_en_app", sa.Boolean, nullable=False, server_default="true"),
        _instante("leida_en", nullable=True),
        _instante("creado_en"),
        sa.UniqueConstraint(
            "evento_salida_id",
            "destinatario_id",
            "tipo_aviso",
            name="uq_notificaciones_evento_dest_tipo",
        ),
    )
    op.create_table(
        "envios_notificacion",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("notificacion_id", sa.Uuid, sa.ForeignKey("notificaciones.id"), nullable=False),
        sa.Column("canal", sa.Text, nullable=False),
        sa.Column("destino_ref", sa.Text, nullable=False),
        sa.Column("proveedor", sa.Text, nullable=False),
        sa.Column("plantilla_version", sa.Text, nullable=False),
        sa.Column("referencia_externa", sa.Text),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("intentos", sa.Integer, nullable=False, server_default="0"),
        _instante("proximo_intento_en", nullable=True),
        _instante("aceptado_en", nullable=True),
        _instante("entregado_en", nullable=True),
        sa.Column("ultimo_error", sa.Text),
        sa.UniqueConstraint(
            "notificacion_id", "canal", "destino_ref", name="uq_envios_notif_canal_destino"
        ),
    )
    op.create_table(
        "valoraciones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("pedido_id", sa.Uuid, sa.ForeignKey("pedidos.id"), nullable=False),
        sa.Column("autor_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("destinatario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("rol_autor", sa.Text, nullable=False),
        sa.Column(
            "configuracion_version_id",
            sa.Uuid,
            sa.ForeignKey("configuraciones_versiones.id"),
            nullable=False,
        ),
        sa.Column("puntaje_global", sa.Numeric(4, 2), nullable=False),
        sa.Column("comentario", sa.Text),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("clave_operacion", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.UniqueConstraint("pedido_id", "autor_id", name="uq_valoraciones_pedido_autor"),
        sa.UniqueConstraint("autor_id", "clave_operacion", name="uq_valoraciones_autor_clave"),
    )
    op.create_table(
        "valoracion_criterios",
        sa.Column("valoracion_id", sa.Uuid, sa.ForeignKey("valoraciones.id"), primary_key=True),
        sa.Column("criterio_codigo", sa.Text, primary_key=True),
        sa.Column("puntaje", sa.Numeric(4, 2), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("valoracion_criterios")
    op.drop_table("valoraciones")
    op.drop_table("envios_notificacion")
    op.drop_table("notificaciones")
    op.drop_table("preferencias_notificacion")
