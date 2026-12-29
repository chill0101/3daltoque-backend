"""Bootstrap idempotente de configuración base para producción (sin datos demo)."""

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

MATERIALES_BASE = (
    (uuid.UUID("22222222-2222-4222-8222-222222222201"), "PLA", "PLA", "Filamento estándar"),
    (uuid.UUID("22222222-2222-4222-8222-222222222202"), "PETG", "PETG", "Resistente y duradero"),
    (uuid.UUID("22222222-2222-4222-8222-222222222203"), "ABS", "ABS", "Alta resistencia térmica"),
    (uuid.UUID("22222222-2222-4222-8222-222222222204"), "TPU", "TPU", "Flexible"),
    (uuid.UUID("22222222-2222-4222-8222-222222222205"), "RESINA", "Resina", "Alta definición"),
)

# ID determinista usado por clientes para la configuración inicial de reputación.
CONFIG_VAL_ID = uuid.UUID("66666666-6666-4666-8666-666666666601")


def bootstrap_produccion() -> None:
    database_url = os.environ["ALTOQUE_DATABASE_URL"]
    terminos_version = os.environ.get("ALTOQUE_TERMINOS_VERSION", "1.0").strip()
    terminos_url = os.environ.get("ALTOQUE_TERMINOS_URL", "").strip()
    if not terminos_url:
        raise SystemExit("Definí ALTOQUE_TERMINOS_URL con la URL legal vigente de términos.")

    plan_importe = Decimal(os.environ.get("ALTOQUE_PLAN_IMPORTE", "10000.00"))
    plan_moneda = os.environ.get("ALTOQUE_PLAN_MONEDA", "ARS").strip().upper()
    prueba_dias = int(os.environ.get("ALTOQUE_PRUEBA_DIAS", "30"))
    fundador_dias = int(os.environ.get("ALTOQUE_FUNDADOR_DIAS", "90"))
    cupo_fundador = int(os.environ.get("ALTOQUE_CUPO_FUNDADOR", "50"))
    mp_cuenta_id = os.environ.get("ALTOQUE_MP_CUENTA_ID", "platform-prod").strip()

    ahora = datetime.now(UTC)
    doc_hash = hashlib.sha256(f"{terminos_version}:{terminos_url}".encode()).hexdigest()

    motor = crear_motor(database_url)
    try:
        with motor.begin() as cx:
            cx.execute(
                insert(condiciones_versiones)
                .values(
                    id=uuid.uuid5(uuid.NAMESPACE_URL, f"terminos:{terminos_version}"),
                    documento_tipo="terminos_de_uso",
                    documento_version=terminos_version,
                    documento_hash=doc_hash,
                    referencia_documento=terminos_url,
                    provisional=False,
                    vigente_desde=ahora,
                    vigente_hasta=None,
                )
                .on_conflict_do_nothing(index_elements=["documento_tipo", "documento_version"])
            )

            for mat_id, codigo, nombre, desc in MATERIALES_BASE:
                cx.execute(
                    insert(materiales)
                    .values(id=mat_id, codigo=codigo, nombre=nombre, descripcion=desc, activo=True)
                    .on_conflict_do_nothing(index_elements=["codigo"])
                )

            cfg_mem_id = uuid.uuid5(uuid.NAMESPACE_URL, "config:membresia:v1")
            valores_mem = {
                "importe": f"{plan_importe:.2f}",
                "moneda": plan_moneda,
                "duracion_dias": 30,
                "prueba_dias": prueba_dias,
                "fundador_dias": fundador_dias,
                "cupo_fundador": cupo_fundador,
            }
            cx.execute(
                insert(configuraciones_versiones)
                .values(
                    id=cfg_mem_id,
                    dominio="membresia",
                    numero=1,
                    valores=valores_mem,
                    creada_por=None,
                    motivo="Bootstrap inicial de producción",
                    creado_en=ahora,
                )
                .on_conflict_do_nothing(index_elements=["dominio", "numero"])
            )

            cx.execute(
                insert(planes_membresia_versiones)
                .values(
                    id=uuid.uuid5(uuid.NAMESPACE_URL, "plan:maker_mensual:v1"),
                    codigo_plan="maker_mensual",
                    numero=1,
                    importe=plan_importe,
                    moneda=plan_moneda,
                    periodo_unidad="mes",
                    periodo_cantidad=1,
                    condiciones=valores_mem,
                    configuracion_version_id=cfg_mem_id,
                    creado_por=None,
                    creado_en=ahora,
                )
                .on_conflict_do_nothing(index_elements=["codigo_plan", "numero"])
            )

            cx.execute(
                insert(cuentas_pago)
                .values(
                    id=uuid.uuid5(uuid.NAMESPACE_URL, f"cuenta_pago:mp:{mp_cuenta_id}"),
                    proveedor="mercadopago",
                    ambiente_proveedor="produccion",
                    cuenta_externa_id=mp_cuenta_id,
                    credenciales_ref="env:ALTOQUE_MP_ACCESS_TOKEN",
                    creado_en=ahora,
                    estado="activa",
                )
                .on_conflict_do_nothing(index_elements=["id"])
            )

            cx.execute(
                insert(configuraciones_versiones)
                .values(
                    id=CONFIG_VAL_ID,
                    dominio="valoracion",
                    numero=1,
                    valores={
                        "criterios": ["calidad", "puntualidad", "comunicacion"],
                        "min": 1,
                        "max": 5,
                    },
                    creada_por=None,
                    motivo="Criterios iniciales de reputación de producción",
                    creado_en=ahora,
                )
                .on_conflict_do_nothing(index_elements=["dominio", "numero"])
            )
    finally:
        motor.dispose()

    print(
        f"Bootstrap de producción completado: términos v{terminos_version}, "
        f"plan {plan_moneda} {plan_importe:.2f}, cuenta MP producción '{mp_cuenta_id}'."
    )


if __name__ == "__main__":
    bootstrap_produccion()
