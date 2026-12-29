"""Rutas de identidad y condiciones vigentes bajo /api/v1 (F01, ADR-004)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, select

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.persistencia.cuentas import RepositorioCuentasSql
from altoque.adaptadores.persistencia.idempotencia import validar_clave_idempotencia
from altoque.adaptadores.persistencia.tablas import makers
from altoque.aplicacion.identidad import (
    Actor,
    SesionExterna,
    calcular_admin_expires_at,
)
from altoque.aplicacion.puertos import Reloj
from altoque.dominio.acciones import ACCIONES_POR_CAPACIDAD_ADMIN, CREAR_PERFIL_MAKER
from altoque.dominio.identidad import CuentaLocal, Rol


class VinculoPerfilInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    condiciones_version_id: uuid.UUID


def _acciones_perfil(cuenta: CuentaLocal) -> list[str]:
    acciones: set[str] = set()
    if Rol.CLIENTE in cuenta.roles and Rol.MAKER not in cuenta.roles:
        acciones.add(CREAR_PERFIL_MAKER)
    if Rol.ADMINISTRADOR in cuenta.roles:
        for cap in cuenta.capacidades_admin:
            acciones.update(ACCIONES_POR_CAPACIDAD_ADMIN.get(cap, ()))
    return sorted(acciones)


def _serializar_perfil(
    cuenta: CuentaLocal,
    sesion: SesionExterna,
    *,
    maker_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    salida: dict[str, Any] = {
        "usuario_id": str(cuenta.usuario_id),
        "roles": sorted(r.value for r in cuenta.roles),
        "acciones_permitidas": _acciones_perfil(cuenta),
        "correo_verificado": sesion.correo_verificado,
        "expires_at": sesion.expira_en.isoformat(),
    }
    if maker_id is not None:
        salida["maker_id"] = str(maker_id)
    if Rol.ADMINISTRADOR in cuenta.roles:
        salida["admin_expires_at"] = calcular_admin_expires_at(sesion).isoformat()
    return salida


def crear_router_identidad(
    *,
    deps: DependenciasIdentidad,
    cuentas: RepositorioCuentasSql,
    reloj: Reloj,
    motor: Engine | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/condiciones/vigentes")
    def condiciones_vigentes() -> dict[str, list[dict[str, Any]]]:
        items = [
            {
                "id": str(c.id),
                "documento_tipo": c.documento_tipo,
                "documento_version": c.documento_version,
                "documento_hash": c.documento_hash,
                "referencia_documento": c.referencia_documento,
                "provisional": c.provisional,
                "vigente_desde": c.vigente_desde.isoformat(),
            }
            for c in cuentas.listar_condiciones_vigentes(reloj)
        ]
        return {"items": items}

    @router.get("/identidad/perfil")
    def get_perfil(actor: Annotated[Actor, Depends(deps.actor)]) -> dict[str, Any]:
        cuentas.sincronizar_email(actor.sesion, reloj)
        maker_id: uuid.UUID | None = None
        if motor is not None:
            with motor.connect() as cx:
                mk_id = cx.execute(
                    select(makers.c.id).where(makers.c.usuario_id == actor.cuenta.usuario_id)
                ).scalar_one_or_none()
                if mk_id is not None:
                    maker_id = uuid.UUID(str(mk_id))
        return _serializar_perfil(actor.cuenta, actor.sesion, maker_id=maker_id)

    @router.post("/identidad/perfil")
    def post_perfil(
        datos: VinculoPerfilInput,
        request: Request,
        response: Response,
        sesion: Annotated[SesionExterna, Depends(deps.sesion)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        resultado = cuentas.vincular_perfil_cliente(
            sesion=sesion,
            condiciones_version_id=datos.condiciones_version_id,
            clave_operacion=clave,
            reloj=reloj,
            correlacion_id=request.state.request_id,
        )
        response.status_code = 201 if resultado.creado else 200
        return _serializar_perfil(resultado.cuenta, sesion)

    return router
