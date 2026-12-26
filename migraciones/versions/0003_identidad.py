"""Tablas de identidad, condiciones vigentes e idempotencia."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_ESTADOS_USUARIO = "'activa', 'bloqueada', 'anonimizada'"
_ROLES = "'cliente', 'maker', 'administrador'"


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "condiciones_versiones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("documento_tipo", sa.Text, nullable=False),
        sa.Column("documento_version", sa.Text, nullable=False),
        sa.Column("documento_hash", sa.Text, nullable=False),
        sa.Column("referencia_documento", sa.Text, nullable=False),
        sa.Column("provisional", sa.Boolean, nullable=False),
        _instante("vigente_desde"),
        _instante("vigente_hasta", nullable=True),
        sa.UniqueConstraint(
            "documento_tipo", "documento_version", name="uq_condiciones_versiones_tipo_version"
        ),
    )
    op.create_table(
        "usuarios",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("identidad_externa_id", sa.Text, nullable=False),
        sa.Column("email", sa.Text, nullable=False),
        sa.Column("email_normalizado", sa.Text, nullable=False),
        sa.Column("nombre", sa.Text),
        sa.Column("apellido", sa.Text),
        sa.Column("telefono", sa.Text),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("preferencias_avisos", JSONB, nullable=False),
        sa.Column("capacidades_admin", JSONB, nullable=False),
        _instante("creado_en"),
        _instante("actualizado_en"),
        sa.UniqueConstraint("email_normalizado", name="uq_usuarios_email_normalizado"),
        sa.UniqueConstraint("identidad_externa_id", name="uq_usuarios_identidad_externa_id"),
        sa.CheckConstraint(f"estado IN ({_ESTADOS_USUARIO})", name="ck_usuarios_estado"),
    )
    # FK hacia auth_users (propiedad de Better Auth) cuando la tabla técnica existe.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = current_schema() AND table_name = 'auth_users'
            ) THEN
                ALTER TABLE usuarios
                ADD CONSTRAINT fk_usuarios_auth_users
                FOREIGN KEY (identidad_externa_id) REFERENCES auth_users (id);
            END IF;
        END $$;
        """
    )
    op.create_table(
        "usuario_roles",
        sa.Column("usuario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), primary_key=True),
        sa.Column("rol", sa.Text, primary_key=True),
        sa.Column("otorgado_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        _instante("otorgado_en"),
        _instante("revocado_en", nullable=True),
        sa.CheckConstraint(f"rol IN ({_ROLES})", name="ck_usuario_roles_rol"),
    )
    op.create_table(
        "clientes",
        sa.Column("usuario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), primary_key=True),
        sa.Column("ubicacion_id", sa.Uuid),
        sa.Column("perfil_completo", sa.Boolean, nullable=False),
        _instante("creado_en"),
    )
    op.create_table(
        "aceptaciones_condiciones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("usuario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("documento_tipo", sa.Text, nullable=False),
        sa.Column("documento_version", sa.Text, nullable=False),
        sa.Column("documento_hash", sa.Text, nullable=False),
        sa.Column("referencia_documento", sa.Text, nullable=False),
        sa.Column("finalidad", sa.Text, nullable=False),
        _instante("aceptada_en"),
        sa.Column("clave_operacion", sa.Text),
        sa.Column("huella_contenido", sa.Text),
        sa.UniqueConstraint(
            "usuario_id",
            "documento_tipo",
            "documento_version",
            "finalidad",
            name="uq_aceptaciones_usuario_doc_finalidad",
        ),
        sa.UniqueConstraint(
            "usuario_id", "clave_operacion", name="uq_aceptaciones_usuario_clave_operacion"
        ),
    )
    op.create_table(
        "operaciones_idempotentes",
        sa.Column("actor_id", sa.Uuid, sa.ForeignKey("usuarios.id"), primary_key=True),
        sa.Column("operacion", sa.Text, primary_key=True),
        sa.Column("clave_operacion", sa.Text, primary_key=True),
        sa.Column("huella_contenido", sa.Text, nullable=False),
        sa.Column("estado_http", sa.Integer, nullable=False),
        sa.Column("respuesta_json", JSONB, nullable=False),
        _instante("creado_en"),
    )
    op.create_foreign_key(
        "fk_auditoria_actor_usuario", "auditoria", "usuarios", ["actor_usuario_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint("fk_auditoria_actor_usuario", "auditoria", type_="foreignkey")
    op.drop_table("operaciones_idempotentes")
    op.drop_table("aceptaciones_condiciones")
    op.drop_table("clientes")
    op.drop_table("usuario_roles")
    op.drop_table("usuarios")
    op.drop_table("condiciones_versiones")
