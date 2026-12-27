"""Asegurar índice parcial/compuesto de reserva en trabajos."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_trabajos_en_proceso_reserva "
            "ON trabajos (estado, reservado_hasta)"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS ix_trabajos_en_proceso_reserva"))
