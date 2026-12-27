"""Seed idempotente de datos demo locales (2 makers CABA, portfolio, productos y puntos)."""

import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.tablas import (
    capacidades_impresora,
    clientes,
    impresoras,
    makers,
    membresias_maker,
    periodos_membresia,
    portfolio_trabajos,
    producto_versiones,
    productos_maker,
    puntos_encuentro,
    ubicaciones,
    usuario_roles,
    usuarios,
)

MAT_PLA = uuid.UUID("22222222-2222-4222-8222-222222222201")
MAT_PETG = uuid.UUID("22222222-2222-4222-8222-222222222202")
MAT_RESINA = uuid.UUID("22222222-2222-4222-8222-222222222205")

DEMO_MAKERS = (
    {
        "auth_id": "demo-maker-palermo",
        "email": "palermo.demo@3daltoque.local",
        "usuario_id": uuid.UUID("77777777-7777-4777-8777-777777777701"),
        "maker_id": uuid.UUID("77777777-7777-4777-8777-777777777801"),
        "ub_id": uuid.UUID("77777777-7777-4777-8777-777777777901"),
        "imp_id": uuid.UUID("77777777-7777-4777-8777-777777777a01"),
        "mem_id": uuid.UUID("77777777-7777-4777-8777-777777777b01"),
        "per_id": uuid.UUID("77777777-7777-4777-8777-777777777c01"),
        "pe_id": uuid.UUID("77777777-7777-4777-8777-777777777d01"),
        "port_id": uuid.UUID("77777777-7777-4777-8777-777777777e01"),
        "nombre_publico": "Taller Palermo 3D",
        "descripcion": "Prototipos rápidos y piezas funcionales en PLA y PETG.",
        "zona": "Palermo, CABA",
        "lat": -34.5889,
        "lon": -58.4305,
        "impresora": "Prusa MK4",
        "tecnologia": "FDM",
        "materiales": (MAT_PLA, MAT_PETG),
        "pe_etiqueta": "Plaza Serrano",
        "port_titulo": "Soporte articulado de monitor",
        "port_desc": "Impreso en PETG negro con relleno 35%.",
    },
    {
        "auth_id": "demo-maker-caballito",
        "email": "caballito.demo@3daltoque.local",
        "usuario_id": uuid.UUID("88888888-8888-4888-8888-888888888701"),
        "maker_id": uuid.UUID("88888888-8888-4888-8888-888888888801"),
        "ub_id": uuid.UUID("88888888-8888-4888-8888-888888888901"),
        "imp_id": uuid.UUID("88888888-8888-4888-8888-888888888a01"),
        "mem_id": uuid.UUID("88888888-8888-4888-8888-888888888b01"),
        "per_id": uuid.UUID("88888888-8888-4888-8888-888888888c01"),
        "pe_id": uuid.UUID("88888888-8888-4888-8888-888888888d01"),
        "port_id": uuid.UUID("88888888-8888-4888-8888-888888888e01"),
        "nombre_publico": "Caballito Makers Lab",
        "descripcion": "Piezas de precisión en FDM y Resina alta definición.",
        "zona": "Caballito, CABA",
        "lat": -34.6186,
        "lon": -58.4426,
        "impresora": "Bambu A1 + Elegoo Saturn",
        "tecnologia": "FDM",
        "materiales": (MAT_PLA, MAT_RESINA),
        "pe_etiqueta": "Parque Centenario",
        "port_titulo": "Miniaturas y engranajes de precisión",
        "port_desc": "Acabado liso en resina gris y PLA mate.",
    },
)

DEMO_PRODUCTOS = (
    (
        uuid.UUID("99999999-9999-4999-8999-999999999901"),
        uuid.UUID("77777777-7777-4777-8777-777777777801"),
        "Soporte de auriculares escritorio",
        "Soporte reforzado para escritorio en PLA mate negro.",
        MAT_PLA,
        "Negro",
        Decimal("6500.00"),
    ),
    (
        uuid.UUID("99999999-9999-4999-8999-999999999902"),
        uuid.UUID("77777777-7777-4777-8777-777777777801"),
        "Organizador de cables modular (x4)",
        "Pack de 4 guías modulares en PETG resistente al calor.",
        MAT_PETG,
        "Gris",
        Decimal("4800.00"),
    ),
    (
        uuid.UUID("99999999-9999-4999-8999-999999999903"),
        uuid.UUID("88888888-8888-4888-8888-888888888801"),
        "Maceta geométrica minimalista",
        "Maceta con plato drenante impresa en PLA biodegradable.",
        MAT_PLA,
        "Blanco",
        Decimal("7900.00"),
    ),
)


def seed_demo(database_url: str) -> None:
    motor = crear_motor(database_url)
    ahora = datetime.now(UTC)
    try:
        with motor.begin() as cx:
            for d in DEMO_MAKERS:
                cx.execute(
                    text(
                        'INSERT INTO auth_users (id, name, email, "emailVerified") '
                        "VALUES (:id, :name, :email, TRUE) ON CONFLICT (id) DO NOTHING"
                    ),
                    {"id": d["auth_id"], "name": d["nombre_publico"], "email": d["email"]},
                )
                cx.execute(
                    insert(usuarios)
                    .values(
                        id=d["usuario_id"],
                        identidad_externa_id=d["auth_id"],
                        email=d["email"],
                        email_normalizado=d["email"],
                        nombre=d["nombre_publico"],
                        estado="activa",
                        preferencias_avisos={},
                        capacidades_admin=[],
                        creado_en=ahora,
                        actualizado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                for rol in ("cliente", "maker"):
                    cx.execute(
                        insert(usuario_roles)
                        .values(usuario_id=d["usuario_id"], rol=rol, otorgado_en=ahora)
                        .on_conflict_do_nothing(index_elements=["usuario_id", "rol"])
                    )
                cx.execute(
                    insert(ubicaciones)
                    .values(
                        id=d["ub_id"],
                        propietario_id=d["usuario_id"],
                        latitud=d["lat"],
                        longitud=d["lon"],
                        zona_publica=d["zona"],
                        precision_publica="celda_1km",
                        origen="manual",
                        confirmada_en=ahora,
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                cx.execute(
                    insert(clientes)
                    .values(
                        usuario_id=d["usuario_id"],
                        ubicacion_id=d["ub_id"],
                        perfil_completo=True,
                        creado_en=ahora,
                        version=1,
                    )
                    .on_conflict_do_nothing(index_elements=["usuario_id"])
                )
                cx.execute(
                    insert(makers)
                    .values(
                        id=d["maker_id"],
                        usuario_id=d["usuario_id"],
                        ubicacion_id=d["ub_id"],
                        nombre_publico=d["nombre_publico"],
                        descripcion=d["descripcion"],
                        disponible=True,
                        estado="habilitado",
                        version=1,
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                cx.execute(
                    insert(impresoras)
                    .values(
                        id=d["imp_id"],
                        maker_id=d["maker_id"],
                        nombre=d["impresora"],
                        tecnologia=d["tecnologia"],
                        dimension_x_mm=Decimal("250"),
                        dimension_y_mm=Decimal("210"),
                        dimension_z_mm=Decimal("220"),
                        estado="activa",
                        version=1,
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                for idx, mat_id in enumerate(d["materiales"]):
                    cx.execute(
                        insert(capacidades_impresora)
                        .values(
                            id=uuid.uuid5(d["imp_id"], f"mat-{idx}"),
                            impresora_id=d["imp_id"],
                            material_id=mat_id,
                            color="Negro",
                            disponible=True,
                        )
                        .on_conflict_do_nothing(index_elements=["id"])
                    )
                cx.execute(
                    insert(membresias_maker)
                    .values(
                        id=d["mem_id"],
                        maker_id=d["maker_id"],
                        habilitado_inicial_en=ahora,
                        es_fundador=True,
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                cx.execute(
                    insert(periodos_membresia)
                    .values(
                        id=d["per_id"],
                        membresia_id=d["mem_id"],
                        origen="fundador",
                        clave_origen=f"demo-fundador-{d['maker_id']}",
                        inicio_en=ahora - timedelta(days=1),
                        fin_en=ahora + timedelta(days=90),
                        modo="simulado",
                        entorno_aplicacion="local",
                        estado="vigente",
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                cx.execute(
                    insert(puntos_encuentro)
                    .values(
                        id=d["pe_id"],
                        ubicacion_id=d["ub_id"],
                        creado_por=d["usuario_id"],
                        etiqueta=d["pe_etiqueta"],
                        indicaciones="Punto público de referencia en CABA",
                        activo=True,
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                cx.execute(
                    insert(portfolio_trabajos)
                    .values(
                        id=d["port_id"],
                        maker_id=d["maker_id"],
                        titulo=d["port_titulo"],
                        descripcion=d["port_desc"],
                        version=1,
                        estado="publicado",
                        publicado_en=ahora,
                        creado_en=ahora,
                        actualizado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )

            for prod_id, mk_id, titulo, desc, mat_id, color, precio in DEMO_PRODUCTOS:
                cx.execute(
                    insert(productos_maker)
                    .values(
                        id=prod_id,
                        maker_id=mk_id,
                        version_actual=1,
                        estado="publicado",
                        creado_en=ahora,
                        actualizado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                cx.execute(
                    insert(producto_versiones)
                    .values(
                        producto_id=prod_id,
                        numero=1,
                        maker_id=mk_id,
                        titulo=titulo,
                        descripcion=desc,
                        material_id=mat_id,
                        color=color,
                        dimension_x_mm=Decimal("100"),
                        dimension_y_mm=Decimal("80"),
                        dimension_z_mm=Decimal("120"),
                        precio_unitario=precio,
                        moneda="ARS",
                        cantidad_minima=1,
                        cantidad_maxima=10,
                        plazo_cantidad=3,
                        plazo_unidad="dias_corridos",
                        condiciones="Retiro acordado en punto público de CABA. Pago directo.",
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["producto_id", "numero"])
                )
    finally:
        motor.dispose()


if __name__ == "__main__":
    url = os.environ["ALTOQUE_DATABASE_URL"]
    seed_demo(url)
    print("Seed demo local completado: 2 makers, 2 portfolio, 3 productos.")
