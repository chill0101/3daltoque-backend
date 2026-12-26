import os

from alembic import context
from sqlalchemy import create_engine

from altoque.adaptadores.persistencia.tablas import metadata

# Tablas administradas fuera de Alembic (PostGIS y componente Better Auth).
TABLAS_EXTERNAS = {
    "spatial_ref_sys",
    "auth_users",
    "auth_sessions",
    "auth_accounts",
    "auth_verifications",
}


def incluir(objeto, nombre, tipo, reflejado, comparado) -> bool:
    if tipo == "table" and nombre in TABLAS_EXTERNAS:
        return False
    # FK hacia auth_users (tabla propiedad de Better Auth, fuera de metadata).
    if tipo == "foreign_key_constraint" and nombre == "fk_usuarios_auth_users":
        return False
    return True


url = context.config.get_main_option("sqlalchemy.url") or os.environ["ALTOQUE_DATABASE_URL"]

with create_engine(url, hide_parameters=True).connect() as conexion:
    context.configure(connection=conexion, target_metadata=metadata, include_object=incluir)
    with context.begin_transaction():
        context.run_migrations()
