"""Repositorio SQL de cuentas, condiciones vigentes y alta transaccional Cliente (F01)."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Engine, and_, insert, select, update
from sqlalchemy.exc import IntegrityError

from altoque.adaptadores.persistencia.auditoria import registrar_auditoria
from altoque.adaptadores.persistencia.idempotencia import (
    conflicto_idempotencia,
    huella_contenido,
)
from altoque.adaptadores.persistencia.tablas import (
    aceptaciones_condiciones,
    clientes,
    condiciones_versiones,
    usuario_roles,
    usuarios,
)
from altoque.aplicacion.identidad import SesionExterna
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e
from altoque.dominio.identidad import CuentaLocal, Rol

FINALIDAD_REGISTRO = "registro_cliente"


@dataclass(frozen=True)
class CondicionVigente:
    id: uuid.UUID
    documento_tipo: str
    documento_version: str
    documento_hash: str
    referencia_documento: str
    provisional: bool
    vigente_desde: Any


@dataclass(frozen=True)
class ResultadoAltaPerfil:
    cuenta: CuentaLocal
    creado: bool


def normalizar_email(email: str) -> str:
    return email.strip().lower()


def _cargar_cuenta(
    conexion: Connection, usuario_id: uuid.UUID, estado: str, caps: Any
) -> CuentaLocal:
    filas_roles = conexion.execute(
        select(usuario_roles.c.rol).where(
            usuario_roles.c.usuario_id == usuario_id,
            usuario_roles.c.revocado_en.is_(None),
        )
    ).scalars()
    roles = frozenset(Rol(r) for r in filas_roles)
    caps_set = frozenset(str(c) for c in (caps or ()))
    return CuentaLocal(
        usuario_id=usuario_id,
        roles=roles,
        habilitada=(estado == "activa"),
        capacidades_admin=caps_set,
    )


class RepositorioCuentasSql:
    def __init__(self, motor: Engine) -> None:
        self._motor = motor

    def buscar_por_identidad(self, identidad_id: str) -> CuentaLocal | None:
        with self._motor.connect() as conexion:
            fila = conexion.execute(
                select(
                    usuarios.c.id,
                    usuarios.c.estado,
                    usuarios.c.capacidades_admin,
                ).where(usuarios.c.identidad_externa_id == identidad_id)
            ).first()
            if fila is None:
                return None
            return _cargar_cuenta(conexion, fila.id, fila.estado, fila.capacidades_admin)

    def sincronizar_email(self, sesion: SesionExterna, reloj: Reloj) -> None:
        """Sincroniza la proyección local de email con la autoridad Better Auth (ADR-004)."""
        normalizado = normalizar_email(sesion.email)
        with self._motor.begin() as conexion:
            conexion.execute(
                update(usuarios)
                .where(
                    usuarios.c.identidad_externa_id == sesion.identidad_id,
                    usuarios.c.email_normalizado != normalizado,
                )
                .values(
                    email=sesion.email.strip(),
                    email_normalizado=normalizado,
                    actualizado_en=reloj.ahora(),
                )
            )

    def listar_condiciones_vigentes(self, reloj: Reloj) -> list[CondicionVigente]:
        ahora = reloj.ahora()
        with self._motor.connect() as conexion:
            filas = conexion.execute(
                select(condiciones_versiones)
                .where(
                    condiciones_versiones.c.vigente_desde <= ahora,
                    (
                        condiciones_versiones.c.vigente_hasta.is_(None)
                        | (condiciones_versiones.c.vigente_hasta > ahora)
                    ),
                )
                .order_by(
                    condiciones_versiones.c.documento_tipo,
                    condiciones_versiones.c.vigente_desde.desc(),
                )
            ).all()
            return [
                CondicionVigente(
                    id=f.id,
                    documento_tipo=f.documento_tipo,
                    documento_version=f.documento_version,
                    documento_hash=f.documento_hash,
                    referencia_documento=f.referencia_documento,
                    provisional=bool(f.provisional),
                    vigente_desde=f.vigente_desde,
                )
                for f in filas
            ]

    def vincular_perfil_cliente(
        self,
        *,
        sesion: SesionExterna,
        condiciones_version_id: uuid.UUID,
        clave_operacion: str,
        reloj: Reloj,
        correlacion_id: str,
    ) -> ResultadoAltaPerfil:
        """Alta transaccional e idempotente del perfil Cliente (F01, ADR-004)."""
        huella = huella_contenido(
            {
                "identidad_externa_id": sesion.identidad_id,
                "condiciones_version_id": str(condiciones_version_id),
            }
        )
        ahora = reloj.ahora()

        def _resolver_existente(conexion: Connection) -> ResultadoAltaPerfil | None:
            fila = conexion.execute(
                select(
                    usuarios.c.id,
                    usuarios.c.estado,
                    usuarios.c.capacidades_admin,
                ).where(usuarios.c.identidad_externa_id == sesion.identidad_id)
            ).first()
            if fila is None:
                return None
            acept = conexion.execute(
                select(aceptaciones_condiciones.c.huella_contenido).where(
                    aceptaciones_condiciones.c.usuario_id == fila.id,
                    aceptaciones_condiciones.c.clave_operacion == clave_operacion,
                )
            ).first()
            if acept is not None and acept.huella_contenido != huella:
                raise conflicto_idempotencia()
            cuenta = _cargar_cuenta(conexion, fila.id, fila.estado, fila.capacidades_admin)
            return ResultadoAltaPerfil(cuenta=cuenta, creado=False)

        try:
            with self._motor.begin() as conexion:
                existente = _resolver_existente(conexion)
                if existente is not None:
                    return existente

                cond = conexion.execute(
                    select(condiciones_versiones).where(
                        and_(
                            condiciones_versiones.c.id == condiciones_version_id,
                            condiciones_versiones.c.vigente_desde <= ahora,
                            (
                                condiciones_versiones.c.vigente_hasta.is_(None)
                                | (condiciones_versiones.c.vigente_hasta > ahora)
                            ),
                        )
                    )
                ).first()
                if cond is None:
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED,
                        "Revisá los datos enviados.",
                        (
                            e.ErrorDeCampo(
                                "condiciones_version_id",
                                "La versión de condiciones indicada no está vigente.",
                            ),
                        ),
                    )

                usuario_id = uuid.uuid4()
                normalizado = normalizar_email(sesion.email)
                conexion.execute(
                    insert(usuarios).values(
                        id=usuario_id,
                        identidad_externa_id=sesion.identidad_id,
                        email=sesion.email.strip(),
                        email_normalizado=normalizado,
                        estado="activa",
                        preferencias_avisos={},
                        capacidades_admin=[],
                        creado_en=ahora,
                        actualizado_en=ahora,
                    )
                )
                conexion.execute(
                    insert(usuario_roles).values(
                        usuario_id=usuario_id,
                        rol=Rol.CLIENTE.value,
                        otorgado_por=None,
                        otorgado_en=ahora,
                        revocado_en=None,
                    )
                )
                conexion.execute(
                    insert(clientes).values(
                        usuario_id=usuario_id,
                        ubicacion_id=None,
                        perfil_completo=False,
                        creado_en=ahora,
                    )
                )
                conexion.execute(
                    insert(aceptaciones_condiciones).values(
                        id=uuid.uuid4(),
                        usuario_id=usuario_id,
                        documento_tipo=cond.documento_tipo,
                        documento_version=cond.documento_version,
                        documento_hash=cond.documento_hash,
                        referencia_documento=cond.referencia_documento,
                        finalidad=FINALIDAD_REGISTRO,
                        aceptada_en=ahora,
                        clave_operacion=clave_operacion,
                        huella_contenido=huella,
                    )
                )
                registrar_auditoria(
                    conexion,
                    reloj=reloj,
                    entidad_tipo="usuario",
                    entidad_id=usuario_id,
                    accion="alta_perfil_cliente",
                    resultado="ok",
                    correlacion_id=correlacion_id,
                    actor_usuario_id=usuario_id,
                    origen_proceso="api",
                )
                cuenta = CuentaLocal(
                    usuario_id=usuario_id,
                    roles=frozenset({Rol.CLIENTE}),
                    habilitada=True,
                )
                return ResultadoAltaPerfil(cuenta=cuenta, creado=True)
        except IntegrityError:
            # Peticiones simultáneas de la misma identidad: recupera el registro ganador.
            with self._motor.connect() as conexion:
                existente = _resolver_existente(conexion)
                if existente is not None:
                    return existente
            raise
