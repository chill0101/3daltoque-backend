import os

from alembic import context
from sqlalchemy import create_engine

from altoque.adaptadores.persistencia.tablas import metadata

# Tabla creada y administrada por la extensión PostGIS.
TABLAS_DE_EXTENSIONES = {"spatial_ref_sys"}


def incluir(objeto, nombre, tipo, reflejado, comparado) -> bool:
    return not (tipo == "table" and nombre in TABLAS_DE_EXTENSIONES)


url = context.config.get_main_option("sqlalchemy.url") or os.environ["ALTOQUE_DATABASE_URL"]

with create_engine(url, hide_parameters=True).connect() as conexion:
    context.configure(connection=conexion, target_metadata=metadata, include_object=incluir)
    with context.begin_transaction():
        context.run_migrations()
