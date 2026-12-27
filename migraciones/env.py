import os

from alembic import context
from sqlalchemy import create_engine, text

from altoque.adaptadores.persistencia.tablas import metadata

# Tablas administradas fuera de Alembic (PostGIS y componente Better Auth).
TABLAS_EXTERNAS = {
    "spatial_ref_sys",
    "auth_users",
    "auth_sessions",
    "auth_accounts",
    "auth_verifications",
    "auth_login_attempts",
    "auth_dev_emails",
}

url = context.config.get_main_option("sqlalchemy.url") or os.environ["ALTOQUE_DATABASE_URL"]
motor = create_engine(url, hide_parameters=True)

with motor.connect() as cx_meta:
    tablas_publicas = set(
        cx_meta.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        .scalars()
        .all()
    )


def incluir(objeto, nombre, tipo, reflejado, comparado) -> bool:
    if tipo == "table":
        if nombre in TABLAS_EXTERNAS:
            return False
        # Ignorar tablas reflejadas de extensiones PostGIS en otros esquemas (tiger/topology).
        if reflejado and nombre not in tablas_publicas:
            return False
    if tipo == "index" and reflejado:
        tabla_idx = getattr(getattr(objeto, "table", None), "name", None)
        if tabla_idx and (tabla_idx in TABLAS_EXTERNAS or tabla_idx not in tablas_publicas):
            return False
    # FK hacia auth_users (tabla propiedad de Better Auth, fuera de metadata).
    if tipo == "foreign_key_constraint" and nombre == "fk_usuarios_auth_users":
        return False
    return True


with motor.connect() as conexion:
    context.configure(connection=conexion, target_metadata=metadata, include_object=incluir)
    with context.begin_transaction():
        context.run_migrations()
motor.dispose()
