"""Promoción auditada de un usuario existente al rol administrador (DC-19)."""

import argparse
import os
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from altoque.adaptadores.persistencia.auditoria import registrar_auditoria
from altoque.adaptadores.persistencia.base import crear_motor
from altoque.adaptadores.persistencia.tablas import usuario_roles, usuarios
from altoque.adaptadores.reloj import RelojSistema

CAPACIDADES_VALIDAS = {"soporte", "moderacion", "reportes"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Asignar rol administrador con auditoría.")
    parser.add_argument("--email", required=True, help="Correo del usuario ya registrado")
    parser.add_argument("--motivo", required=True, help="Motivo auditable de la promoción")
    parser.add_argument(
        "--capacidades",
        default="soporte,moderacion,reportes",
        help="Lista separada por coma: soporte,moderacion,reportes",
    )
    args = parser.parse_args()

    caps = sorted({c.strip().lower() for c in args.capacidades.split(",") if c.strip()})
    invalidas = set(caps) - CAPACIDADES_VALIDAS
    if invalidas or not caps:
        raise SystemExit(
            f"Capacidades inválidas: {sorted(invalidas)}. Permitidas: {sorted(CAPACIDADES_VALIDAS)}"
        )

    database_url = os.environ["ALTOQUE_DATABASE_URL"]
    email_norm = args.email.strip().lower()
    motor = crear_motor(database_url)
    reloj = RelojSistema()
    ahora = datetime.now(UTC)

    try:
        with motor.begin() as cx:
            u = cx.execute(
                select(usuarios).where(usuarios.c.email_normalizado == email_norm)
            ).first()
            if u is None:
                raise SystemExit(
                    f"No existe usuario local para '{email_norm}'. "
                    "Primero debe registrarse y completar su perfil en /registro."
                )
            cx.execute(
                insert(usuario_roles)
                .values(usuario_id=u.id, rol="administrador", otorgado_en=ahora)
                .on_conflict_do_nothing(index_elements=["usuario_id", "rol"])
            )
            cx.execute(
                update(usuarios)
                .where(usuarios.c.id == u.id)
                .values(capacidades_admin=caps, actualizado_en=ahora)
            )
            registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="usuario",
                entidad_id=u.id,
                accion="promover_administrador",
                resultado="ok",
                correlacion_id=f"cli-{uuid.uuid4().hex[:12]}",
                origen_proceso="cli",
                motivo=args.motivo.strip(),
                datos_pertinentes={"capacidades_admin": caps},
            )
    finally:
        motor.dispose()

    print(f"Usuario {email_norm} promovido a administrador con capacidades {caps}.")


if __name__ == "__main__":
    main()
