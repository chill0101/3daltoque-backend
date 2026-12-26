"""Tablas de portfolio del maker y catálogo de productos (F04, F25)."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "portfolio_trabajos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("titulo", sa.Text, nullable=False),
        sa.Column("descripcion", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("publicado_en", nullable=True),
        _instante("creado_en"),
        _instante("actualizado_en"),
    )
    op.create_table(
        "portfolio_archivos",
        sa.Column("trabajo_id", sa.Uuid, sa.ForeignKey("portfolio_trabajos.id"), primary_key=True),
        sa.Column("archivo_id", sa.Uuid, sa.ForeignKey("archivos.id"), primary_key=True),
        sa.Column("orden", sa.Integer, nullable=False),
        sa.Column("activo", sa.Boolean, nullable=False),
        _instante("creado_en"),
        _instante("retirado_en", nullable=True),
    )
    op.create_table(
        "productos_maker",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("version_actual", sa.Integer, nullable=False, server_default="1"),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("creado_en"),
        _instante("actualizado_en"),
    )
    op.create_table(
        "producto_versiones",
        sa.Column("producto_id", sa.Uuid, sa.ForeignKey("productos_maker.id"), primary_key=True),
        sa.Column("numero", sa.Integer, primary_key=True),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("titulo", sa.Text, nullable=False),
        sa.Column("descripcion", sa.Text, nullable=False),
        sa.Column("material_id", sa.Uuid, sa.ForeignKey("materiales.id")),
        sa.Column("color", sa.Text, nullable=False),
        sa.Column("dimension_x_mm", sa.Numeric(10, 2), nullable=False),
        sa.Column("dimension_y_mm", sa.Numeric(10, 2), nullable=False),
        sa.Column("dimension_z_mm", sa.Numeric(10, 2), nullable=False),
        sa.Column("precio_unitario", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("cantidad_minima", sa.Integer, nullable=False),
        sa.Column("cantidad_maxima", sa.Integer),
        sa.Column("plazo_cantidad", sa.Integer, nullable=False),
        sa.Column("plazo_unidad", sa.Text, nullable=False),
        sa.Column("condiciones", sa.Text, nullable=False),
        _instante("creado_en"),
    )
    op.create_table(
        "producto_archivos",
        sa.Column("producto_id", sa.Uuid, sa.ForeignKey("productos_maker.id"), primary_key=True),
        sa.Column("producto_version_numero", sa.Integer, primary_key=True),
        sa.Column("archivo_id", sa.Uuid, sa.ForeignKey("archivos.id"), primary_key=True),
        sa.Column("rol", sa.Text, nullable=False),
        sa.Column("orden", sa.Integer, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("producto_archivos")
    op.drop_table("producto_versiones")
    op.drop_table("productos_maker")
    op.drop_table("portfolio_archivos")
    op.drop_table("portfolio_trabajos")
