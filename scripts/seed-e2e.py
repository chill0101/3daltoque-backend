"""Seed idempotente de datos sintéticos para desarrollo y pruebas E2E (C-12, C-14)."""

import hashlib
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert

from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.tablas import (
    condiciones_versiones,
    configuraciones_versiones,
    cuentas_pago,
    materiales,
    planes_membresia_versiones,
)

CONDICION_DEMO_ID = uuid.UUID("11111111-1111-4111-8111-111111111101")
CONFIG_MEM_DEMO_ID = uuid.UUID("33333333-3333-4333-8333-333333333301")
PLAN_DEMO_ID = uuid.UUID("44444444-4444-4444-8444-444444444401")
CUENTA_PAGO_DEMO_ID = uuid.UUID("55555555-5555-4555-8555-555555555501")
CONFIG_VAL_DEMO_ID = uuid.UUID("66666666-6666-4666-8666-666666666601")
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
            ahora = datetime(2026, 1, 1, tzinfo=UTC)
            valores_mem = {
                "importe": "10000.00",
                "moneda": "ARS",
                "duracion_dias": 30,
                "prueba_dias": 30,
                "fundador_dias": 90,
                "cupo_fundador": 50,
            }
            conexion.execute(
                insert(configuraciones_versiones)
                .values(
                    id=CONFIG_MEM_DEMO_ID,
                    dominio="membresia",
                    numero=1,
                    valores=valores_mem,
                    creada_por=None,
                    motivo="Configuración inicial PD-10 (provisional)",
                    creado_en=ahora,
                )
                .on_conflict_do_nothing(index_elements=["dominio", "numero"])
            )
            conexion.execute(
                insert(planes_membresia_versiones)
                .values(
                    id=PLAN_DEMO_ID,
                    codigo_plan="maker_mensual",
                    numero=1,
                    importe=Decimal("10000.00"),
                    moneda="ARS",
                    periodo_unidad="mes",
                    periodo_cantidad=1,
                    condiciones=valores_mem,
                    configuracion_version_id=CONFIG_MEM_DEMO_ID,
                    creado_por=None,
                    creado_en=ahora,
                )
                .on_conflict_do_nothing(index_elements=["codigo_plan", "numero"])
            )
            conexion.execute(
                insert(cuentas_pago)
                .values(
                    id=CUENTA_PAGO_DEMO_ID,
                    proveedor="mercadopago",
                    ambiente_proveedor="sandbox",
                    cuenta_externa_id="demo-platform",
                    credenciales_ref="env:MP_ACCESS_TOKEN",
                    creado_en=ahora,
                    estado="activa",
                )
                .on_conflict_do_nothing(index_elements=["id"])
            )
            conexion.execute(
                insert(configuraciones_versiones)
                .values(
                    id=CONFIG_VAL_DEMO_ID,
                    dominio="valoracion",
                    numero=1,
                    valores={
                        "criterios": ["calidad", "puntualidad", "comunicacion"],
                        "min": 1,
                        "max": 5,
                    },
                    creada_por=None,
                    motivo="Criterios iniciales de reputación (provisional)",
                    creado_en=ahora,
                )
                .on_conflict_do_nothing(index_elements=["dominio", "numero"])
            )
    finally:
        motor.dispose()


if __name__ == "__main__":
    url = os.environ["ALTOQUE_DATABASE_URL"]
    seed_condiciones(url)
    print("Seed completado:", CONDICION_DEMO_ID)
