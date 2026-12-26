"""Habilita PostGIS."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")


def downgrade() -> None:
    # La extensión puede preexistir en la base (imagen o proveedor): se conserva.
    pass
