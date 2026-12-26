"""Seed idempotente de datos sintéticos para desarrollo y pruebas E2E (C-12, C-14)."""

import hashlib
import os
import uuid
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert

from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.tablas import condiciones_versiones, materiales

CONDICION_DEMO_ID = uuid.UUID("11111111-1111-4111-8111-111111111101")
TEXTO_CONDICIONES_DEMO = "Versión de demostración, sin validez legal (PD-12 pendiente)."
MATERIALES_BASE = (
    (uuid.UUID("22222222-2222-4222-8222-222222222201"), "PLA", "PLA", "Filamento estándar"),
    (uuid.UUID("22222222-2222-4222-8222-222222222202"), "PETG", "PETG", "Resistente y duradero"),
    (uuid.UUID("22222222-2222-4222-8222-222222222203"), "ABS", "ABS", "Alta resistencia térmica"),
    (uuid.UUID("22222222-2222-4222-8222-222222222204"), "TPU", "TPU", "Flexible"),
    (uuid.UUID("22222222-2222-4222-8222-222222222205"), "RESINA", "Resina", "Alta definición"),
)


def seed_condiciones(database_url: str) -> None:
    motor = crear_motor(database_url)
    doc_hash = hashlib.sha256(TEXTO_CONDICIONES_DEMO.encode("utf-8")).hexdigest()
    try:
        with motor.begin() as conexion:
            conexion.execute(
                insert(condiciones_versiones)
                .values(
                    id=CONDICION_DEMO_ID,
                    documento_tipo="terminos_de_uso",
                    documento_version="0.1-demo",
                    documento_hash=doc_hash,
                    referencia_documento=TEXTO_CONDICIONES_DEMO,
                    provisional=True,
                    vigente_desde=datetime(2026, 1, 1, tzinfo=UTC),
                    vigente_hasta=None,
                )
                .on_conflict_do_nothing(index_elements=["documento_tipo", "documento_version"])
            )
            for mat_id, codigo, nombre, desc in MATERIALES_BASE:
                conexion.execute(
                    insert(materiales)
                    .values(
                        id=mat_id,
                        codigo=codigo,
                        nombre=nombre,
                        descripcion=desc,
                        activo=True,
                    )
                    .on_conflict_do_nothing(index_elements=["codigo"])
                )
    finally:
        motor.dispose()


if __name__ == "__main__":
    url = os.environ["ALTOQUE_DATABASE_URL"]
    seed_condiciones(url)
    print("Seed completado:", CONDICION_DEMO_ID)
