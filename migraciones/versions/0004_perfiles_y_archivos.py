"""Tablas de ubicaciones, makers, impresoras, materiales, capacidades y archivos privados."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "ubicaciones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("propietario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("latitud", sa.Numeric(9, 6)),
        sa.Column("longitud", sa.Numeric(9, 6)),
        sa.Column("zona_publica", sa.Text),
        sa.Column("precision_publica", sa.Text),
        sa.Column("origen", sa.Text, nullable=False),
        sa.Column("proveedor", sa.Text),
        sa.Column("referencia_externa", sa.Text),
        _instante("confirmada_en", nullable=True),
        _instante("valida_hasta", nullable=True),
        _instante("creado_en"),
    )
    op.add_column("clientes", sa.Column("version", sa.Integer, nullable=False, server_default="1"))
    op.create_foreign_key(
        "fk_clientes_ubicacion", "clientes", "ubicaciones", ["ubicacion_id"], ["id"]
    )
    op.create_table(
        "makers",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("usuario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("ubicacion_id", sa.Uuid, sa.ForeignKey("ubicaciones.id")),
        sa.Column("nombre_publico", sa.Text, nullable=False),
        sa.Column("descripcion", sa.Text),
        sa.Column("disponible", sa.Boolean, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("horario_disponibilidad", JSONB),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        _instante("creado_en"),
        sa.UniqueConstraint("usuario_id", name="uq_makers_usuario_id"),
    )
    op.create_table(
        "impresoras",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("nombre", sa.Text, nullable=False),
        sa.Column("tecnologia", sa.Text, nullable=False),
        sa.Column("dimension_x_mm", sa.Numeric(10, 2), nullable=False),
        sa.Column("dimension_y_mm", sa.Numeric(10, 2), nullable=False),
        sa.Column("dimension_z_mm", sa.Numeric(10, 2), nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        _instante("creado_en"),
    )
    op.create_table(
        "materiales",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("codigo", sa.Text, nullable=False),
        sa.Column("nombre", sa.Text, nullable=False),
        sa.Column("descripcion", sa.Text),
        sa.Column("activo", sa.Boolean, nullable=False),
        sa.UniqueConstraint("codigo", name="uq_materiales_codigo"),
    )
    op.create_table(
        "capacidades_impresora",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("impresora_id", sa.Uuid, sa.ForeignKey("impresoras.id"), nullable=False),
        sa.Column("material_id", sa.Uuid, sa.ForeignKey("materiales.id"), nullable=False),
        sa.Column("color", sa.Text),
        sa.Column("disponible", sa.Boolean, nullable=False),
        sa.Column("observaciones", sa.Text),
        sa.UniqueConstraint(
            "impresora_id", "material_id", "color", name="uq_capacidades_impresora_mat_color"
        ),
    )
    op.create_table(
        "archivos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("propietario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("finalidad", sa.Text, nullable=False),
        sa.Column("nombre_original", sa.Text, nullable=False),
        sa.Column("mime_declarado", sa.Text, nullable=False),
        sa.Column("mime_detectado", sa.Text),
        sa.Column("tamano_bytes", sa.BigInteger),
        sa.Column("checksum", sa.Text),
        sa.Column("proveedor_almacenamiento", sa.Text, nullable=False),
        sa.Column("storage_key", sa.Text, nullable=False),
        sa.Column("version_objeto", sa.Text),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        _instante("autorizacion_expira_en", nullable=True),
        _instante("retirar_despues_de", nullable=True),
        _instante("retirado_en", nullable=True),
        _instante("creado_en"),
        sa.UniqueConstraint(
            "proveedor_almacenamiento",
            "storage_key",
            "version_objeto",
            name="uq_archivos_proveedor_key_version",
        ),
    )
    op.create_table(
        "analisis_archivos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("archivo_id", sa.Uuid, sa.ForeignKey("archivos.id"), nullable=False),
        sa.Column("analizador", sa.Text, nullable=False),
        sa.Column("version_analizador", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("unidad_declarada", sa.Text),
        sa.Column("dimension_x_mm", sa.Numeric(12, 3)),
        sa.Column("dimension_y_mm", sa.Numeric(12, 3)),
        sa.Column("dimension_z_mm", sa.Numeric(12, 3)),
        sa.Column("volumen_geometrico_mm3", sa.Numeric(18, 3)),
        sa.Column("advertencias", JSONB),
        sa.Column("motivo_error", sa.Text),
        _instante("creado_en"),
    )


def downgrade() -> None:
    op.drop_table("analisis_archivos")
    op.drop_table("archivos")
    op.drop_table("capacidades_impresora")
    op.drop_table("materiales")
    op.drop_table("impresoras")
    op.drop_table("makers")
    op.drop_constraint("fk_clientes_ubicacion", "clientes", type_="foreignkey")
    op.drop_column("clientes", "version")
    op.drop_table("ubicaciones")
