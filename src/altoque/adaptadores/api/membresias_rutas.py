"""Rutas de habilitación maker (F03), membresías, abono y simulador PD-15 (F11)."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, func, insert, select, text, update

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.api.paginacion_http import paginar_lista
from altoque.adaptadores.api.perfiles_rutas import _buscar_idempotente, _guardar_idempotente
from altoque.adaptadores.pagos.mercadopago import AdaptadorPagosLocal
from altoque.adaptadores.persistencia.auditoria import registrar_auditoria
from altoque.adaptadores.persistencia.cola import Evento, registrar_evento
from altoque.adaptadores.persistencia.geografia import esta_en_caba
from altoque.adaptadores.persistencia.idempotencia import (
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.adaptadores.persistencia.tablas import (
    capacidades_impresora,
    casos_soporte,
    compras_membresia,
    configuraciones_versiones,
    cuentas_pago,
    eventos_proveedor,
    impresoras,
    intentos_pago,
    makers,
    membresias_maker,
    pagos,
    periodos_membresia,
    planes_membresia_versiones,
    reembolsos,
    ubicaciones,
)
from altoque.aplicacion.identidad import Actor, exigir_admin, exigir_rol
from altoque.aplicacion.paginacion import CodificadorCursor
from altoque.aplicacion.puertos import ProveedorPagos, Reloj
from altoque.composicion.config import Cobros, Configuracion, Entorno
from altoque.dominio import errores as e
from altoque.dominio.dinero import formatear_importe
from altoque.dominio.identidad import Rol

CODIGO_PLAN_UNICO = "maker_mensual"
DIAS_PERIODO_PAGO_DEFAULT = 30
DIAS_PRUEBA_GENERAL_DEFAULT = 30
DIAS_FUNDADOR_DEFAULT = 90
CUPO_FUNDADOR_DEFAULT = 50
DIAS_CONVOCATORIA_FUNDADOR = 60


class HabilitarInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    confirmar: bool


class CompraInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_version_id: uuid.UUID


class CheckoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    canal: str = Field(pattern="^(web|mobile)$")


class WebhookData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | int


class WebhookInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | int | None = None
    type: str | None = None
    action: str | None = None
    data: WebhookData | None = None


class MotivoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    motivo: str = Field(min_length=1)


class DevolucionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caso_id: uuid.UUID
    motivo: str = Field(min_length=1)


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    importe: str = Field(pattern=r"^[0-9]+(?:\.[0-9]{1,2})?$")
    moneda: str = Field(pattern="^[A-Z]{3}$")
    duracion_meses: int = Field(ge=1, le=1)
    prueba_dias: int | None = Field(default=None, ge=0)
    fundador_dias: int | None = Field(default=None, ge=0)
    cupo_fundador: int | None = Field(default=None, ge=0)
    vigente_desde: str
    motivo: str = Field(min_length=1)


class FundadorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configuracion_version_id: uuid.UUID
    motivo: str = Field(min_length=1)


def tiene_acceso_comercial(cx: Connection, maker_id: uuid.UUID, ahora: Any) -> bool:
    """Consulta si el maker tiene un período de membresía vigente en el reloj del servidor."""
    fila = cx.execute(
        select(periodos_membresia.c.id)
        .select_from(
            periodos_membresia.join(
                membresias_maker, periodos_membresia.c.membresia_id == membresias_maker.c.id
            )
        )
        .where(
            membresias_maker.c.maker_id == maker_id,
            periodos_membresia.c.estado == "vigente",
            periodos_membresia.c.inicio_en <= ahora,
            periodos_membresia.c.fin_en > ahora,
        )
        .limit(1)
    ).first()
    return fila is not None


def _estado_membresia(cx: Connection, membresia: Any, ahora: Any) -> dict[str, Any]:
    periodo = cx.execute(
        select(periodos_membresia)
        .where(
            periodos_membresia.c.membresia_id == membresia.id,
            periodos_membresia.c.estado == "vigente",
        )
        .order_by(periodos_membresia.c.fin_en.desc())
        .limit(1)
    ).first()
    acceso = periodo is not None and periodo.inicio_en <= ahora < periodo.fin_en
    beneficio = "fundador" if membresia.es_fundador else (periodo.origen if periodo else "ninguno")
    salida: dict[str, Any] = {
        "id": str(membresia.id),
        "maker_id": str(membresia.maker_id),
        "estado": "vigente" if acceso else "vencida",
        "beneficio": beneficio,
        "acceso_comercial": acceso,
        "acciones_permitidas": [],
    }
    if periodo is not None:
        salida["inicio"] = periodo.inicio_en.isoformat()
        salida["fin"] = periodo.fin_en.isoformat()
    return salida


def _serializar_compra(cx: Connection, compra: Any, maker_id: uuid.UUID) -> dict[str, Any]:
    periodo = cx.execute(
        select(periodos_membresia.c.id).where(periodos_membresia.c.compra_id == compra.id)
    ).first()
    salida: dict[str, Any] = {
        "id": str(compra.id),
        "version": int(compra.version),
        "estado": compra.estado,
        "maker_id": str(maker_id),
        "importe": formatear_importe(Decimal(str(compra.importe))),
        "moneda": compra.moneda,
        "modo": compra.modo,
    }
    if periodo is not None:
        salida["periodo_id"] = str(periodo.id)
    return salida


def _conceder_periodo_por_compra(
    cx: Connection,
    *,
    compra: Any,
    reloj: Reloj,
    correlacion_id: str,
) -> uuid.UUID:
    """Concede como máximo un período de 30 días por compra pagada (C-05, PD-10)."""
    existente = cx.execute(
        select(periodos_membresia.c.id).where(
            periodos_membresia.c.clave_origen == f"compra:{compra.id}"
        )
    ).first()
    if existente is not None:
        return uuid.UUID(str(existente.id))

    ahora = reloj.ahora()
    cond = compra.condiciones_aceptadas or {}
    dias = int(cond.get("duracion_dias", DIAS_PERIODO_PAGO_DEFAULT))
    periodo_id = uuid.uuid4()
    cx.execute(
        insert(periodos_membresia).values(
            id=periodo_id,
            membresia_id=compra.membresia_id,
            origen="abono_pago",
            clave_origen=f"compra:{compra.id}",
            compra_id=compra.id,
            configuracion_version_id=None,
            inicio_en=ahora,
            fin_en=ahora + timedelta(days=dias),
            modo=compra.modo,
            entorno_aplicacion=compra.entorno_aplicacion,
            estado="vigente",
            creado_en=ahora,
        )
    )
    cx.execute(
        update(compras_membresia)
        .where(compras_membresia.c.id == compra.id)
        .values(estado="pagada", version=compra.version + 1)
    )
    registrar_evento(
        cx,
        Evento(
            tipo="membresia.periodo_concedido",
            entidad_tipo="periodo_membresia",
            entidad_id=periodo_id,
            correlacion_id=correlacion_id,
            clave_evento=f"periodo-compra:{compra.id}",
            payload_minimo={"compra_id": str(compra.id), "periodo_id": str(periodo_id)},
        ),
        reloj,
    )
    return periodo_id


def _plan_vigente(cx: Connection) -> Any:
    return cx.execute(
        select(planes_membresia_versiones)
        .where(planes_membresia_versiones.c.codigo_plan == CODIGO_PLAN_UNICO)
        .order_by(planes_membresia_versiones.c.numero.desc())
        .limit(1)
    ).first()


def _cuenta_pago_activa(cx: Connection) -> Any:
    return cx.execute(
        select(cuentas_pago).where(cuentas_pago.c.estado == "activa").limit(1)
    ).first()


def _modo_cobro(config: Configuracion) -> str:
    if config.cobros is Cobros.SIMULADOS:
        return "simulado"
    if config.cobros is Cobros.REALES:
        return "real"
    return "simulado" if config.entorno in {Entorno.LOCAL, Entorno.PRUEBA} else "sandbox"


def crear_router_membresias(
    *,
    motor: Engine,
    deps: DependenciasIdentidad,
    reloj: Reloj,
    config: Configuracion,
    codificador: CodificadorCursor,
    proveedor_pagos: ProveedorPagos | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    webhook_secret = config.cursor_secret.get_secret_value().encode("utf-8")
    pagos_srv: ProveedorPagos = proveedor_pagos or AdaptadorPagosLocal(webhook_secret)

    @router.post("/makers/me/habilitacion")
    def habilitar_maker(
        datos: HabilitarInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        if not datos.confirmar:
            raise e.ErrorAplicacion(
                e.VALIDATION_FAILED,
                "Confirmá la habilitación para continuar.",
                (e.ErrorDeCampo("confirmar", "Debe ser true."),),
            )
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "habilitar_maker", clave, huella
        )
        if previo is not None:
            return previo[1]

        # DC-12: exige correo verificado antes de habilitar al maker.
        if not actor.sesion.correo_verificado:
            raise e.ErrorAplicacion(
                e.ACTION_FORBIDDEN, "Verificá tu correo antes de habilitar tu perfil maker."
            )

        with motor.begin() as cx:
            maker = cx.execute(
                select(makers)
                .where(makers.c.usuario_id == actor.cuenta.usuario_id)
                .with_for_update()
            ).first()
            if maker is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil maker no existe.")
            if maker.version != datos.version_esperada and maker.estado == "pendiente":
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "El perfil cambió. Actualizá e intentá de nuevo."
                )
            if maker.ubicacion_id is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "Cargá una ubicación dentro de CABA antes de habilitar.",
                    (e.ErrorDeCampo("ubicacion_id", "Requerida dentro de CABA."),),
                )
            ub = cx.execute(
                select(ubicaciones).where(ubicaciones.c.id == maker.ubicacion_id)
            ).first()
            if (
                ub is None
                or ub.latitud is None
                or ub.longitud is None
                or not esta_en_caba(cx, float(ub.latitud), float(ub.longitud))
            ):
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "El piloto opera exclusivamente dentro de CABA.",
                    (e.ErrorDeCampo("ubicacion_id", "La ubicación está fuera de CABA."),),
                )
            cap = cx.execute(
                select(capacidades_impresora.c.id)
                .select_from(
                    impresoras.join(
                        capacidades_impresora,
                        impresoras.c.id == capacidades_impresora.c.impresora_id,
                    )
                )
                .where(
                    impresoras.c.maker_id == maker.id,
                    impresoras.c.estado == "activa",
                    capacidades_impresora.c.disponible.is_(True),
                )
                .limit(1)
            ).first()
            if cap is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "Registrá al menos una impresora con material disponible.",
                    (e.ErrorDeCampo("capacidades", "Faltan capacidades productivas."),),
                )

            ahora = reloj.ahora()
            membresia = cx.execute(
                select(membresias_maker).where(membresias_maker.c.maker_id == maker.id)
            ).first()
            if membresia is None:
                mem_id = uuid.uuid4()
                cx.execute(
                    insert(membresias_maker).values(
                        id=mem_id,
                        maker_id=maker.id,
                        habilitado_inicial_en=ahora,
                        es_fundador=False,
                        fundador_configuracion_id=None,
                        fundador_asignado_por=None,
                        fundador_asignado_en=None,
                        creado_en=ahora,
                    )
                )
                plan = _plan_vigente(cx)
                dias_prueba = (
                    int(plan.condiciones.get("prueba_dias", DIAS_PRUEBA_GENERAL_DEFAULT))
                    if plan is not None
                    else DIAS_PRUEBA_GENERAL_DEFAULT
                )
                cx.execute(
                    insert(periodos_membresia).values(
                        id=uuid.uuid4(),
                        membresia_id=mem_id,
                        origen="prueba_general",
                        clave_origen=f"prueba_inicial:{maker.id}",
                        compra_id=None,
                        configuracion_version_id=plan.configuracion_version_id if plan else None,
                        inicio_en=ahora,
                        fin_en=ahora + timedelta(days=dias_prueba),
                        modo=_modo_cobro(config),
                        entorno_aplicacion=config.entorno.value,
                        estado="vigente",
                        creado_en=ahora,
                    )
                )
                cx.execute(
                    update(makers)
                    .where(makers.c.id == maker.id)
                    .values(estado="habilitado", disponible=True, version=maker.version + 1)
                )
                membresia = cx.execute(
                    select(membresias_maker).where(membresias_maker.c.id == mem_id)
                ).first()
                registrar_auditoria(
                    cx,
                    reloj=reloj,
                    entidad_tipo="membresia_maker",
                    entidad_id=mem_id,
                    accion="habilitar_maker",
                    resultado="ok",
                    correlacion_id=request.state.request_id,
                    actor_usuario_id=actor.cuenta.usuario_id,
                    origen_proceso="api",
                )

            resp = _estado_membresia(cx, membresia, ahora)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "habilitar_maker", clave, huella, 200, resp, reloj
            )
            return resp

    @router.get("/planes/membresia")
    def get_plan_membresia() -> dict[str, Any]:
        with motor.connect() as cx:
            plan = _plan_vigente(cx)
            if plan is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "No hay plan publicado.")
            cond = plan.condiciones or {}
            return {
                "id": str(plan.id),
                "importe": formatear_importe(Decimal(str(plan.importe))),
                "moneda": plan.moneda,
                "duracion_meses": int(plan.periodo_cantidad),
                "prueba_dias": int(cond.get("prueba_dias", DIAS_PRUEBA_GENERAL_DEFAULT)),
                "fundador_dias": int(cond.get("fundador_dias", DIAS_FUNDADOR_DEFAULT)),
                "version": int(plan.numero),
                "acciones_permitidas": [],
            }

    @router.get("/makers/me/membresia")
    def get_mi_membresia(actor: Annotated[Actor, Depends(deps.actor)]) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        with motor.connect() as cx:
            maker = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if maker is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil maker no existe.")
            membresia = cx.execute(
                select(membresias_maker).where(membresias_maker.c.maker_id == maker.id)
            ).first()
            if membresia is None:
                raise e.ErrorAplicacion(
                    e.RESOURCE_UNAVAILABLE, "Completá la habilitación para activar tu membresía."
                )
            return _estado_membresia(cx, membresia, reloj.ahora())

    @router.get("/makers/me/membresia/compras")
    def listar_mis_compras(
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        with motor.connect() as cx:
            maker = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if maker is None:
                return {"items": [], "next_cursor": None}
            membresia = cx.execute(
                select(membresias_maker).where(membresias_maker.c.maker_id == maker.id)
            ).first()
            if membresia is None:
                return {"items": [], "next_cursor": None}
            filas = cx.execute(
                select(compras_membresia)
                .where(compras_membresia.c.membresia_id == membresia.id)
                .order_by(compras_membresia.c.creado_en.desc(), compras_membresia.c.id.desc())
            ).all()
            items = [_serializar_compra(cx, f, maker.id) for f in filas]
            return paginar_lista(
                codificador,
                items,
                limit=limit,
                cursor=cursor,
                ambito=f"compras_mem:{actor.cuenta.usuario_id}",
            )

    @router.post("/makers/me/membresia/compras")
    def crear_compra(
        datos: CompraInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(motor, actor.cuenta.usuario_id, "crear_compra", clave, huella)
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            maker = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if maker is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil maker no existe.")
            membresia = cx.execute(
                select(membresias_maker)
                .where(membresias_maker.c.maker_id == maker.id)
                .with_for_update()
            ).first()
            if membresia is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "Habilitá tu perfil maker primero.")
            ahora = reloj.ahora()
            if tiene_acceso_comercial(cx, maker.id, ahora):
                raise e.ErrorAplicacion(
                    e.REQUEST_CLOSED,
                    "Tu acceso comercial sigue vigente; la renovación se habilita al vencer.",
                )
            plan = cx.execute(
                select(planes_membresia_versiones).where(
                    planes_membresia_versiones.c.id == datos.plan_version_id
                )
            ).first()
            if plan is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "El plan indicado no existe.",
                    (e.ErrorDeCampo("plan_version_id", "Plan inválido."),),
                )
            compra_id = uuid.uuid4()
            modo = _modo_cobro(config)
            cx.execute(
                insert(compras_membresia).values(
                    id=compra_id,
                    membresia_id=membresia.id,
                    plan_version_id=plan.id,
                    importe=plan.importe,
                    moneda=plan.moneda,
                    periodo_unidad=plan.periodo_unidad,
                    periodo_cantidad=plan.periodo_cantidad,
                    condiciones_aceptadas=plan.condiciones,
                    clave_operacion=clave,
                    modo=modo,
                    entorno_aplicacion=config.entorno.value,
                    estado="pendiente",
                    version=1,
                    creado_en=ahora,
                )
            )
            compra = cx.execute(
                select(compras_membresia).where(compras_membresia.c.id == compra_id)
            ).first()
            resp = _serializar_compra(cx, compra, maker.id)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "crear_compra", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/compras-membresia/{id}/checkout")
    def preparar_checkout(
        id: uuid.UUID,
        datos: CheckoutInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(motor, actor.cuenta.usuario_id, "checkout", clave, huella)
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            compra = cx.execute(
                select(compras_membresia).where(compras_membresia.c.id == id).with_for_update()
            ).first()
            if compra is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La compra no está disponible.")
            mem = cx.execute(
                select(membresias_maker).where(membresias_maker.c.id == compra.membresia_id)
            ).first()
            assert mem is not None
            maker = cx.execute(select(makers).where(makers.c.id == mem.maker_id)).first()
            assert maker is not None
            if maker.usuario_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La compra no está disponible.")
            if compra.modo == "simulado" and config.entorno is Entorno.PRODUCCION:
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "Los cobros simulados están prohibidos en producción."
                )
            if compra.modo == "simulado" and config.cuentas_simulador_permitidas:
                claves_actor = {
                    actor.sesion.email.lower(),
                    str(actor.cuenta.usuario_id).lower(),
                }
                if not (claves_actor & config.cuentas_simulador_permitidas):
                    raise e.ErrorAplicacion(
                        e.ACTION_FORBIDDEN,
                        "Esta cuenta no está autorizada para operar el simulador (CP-027).",
                    )
            if compra.version != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La compra cambió.")
            cuenta = _cuenta_pago_activa(cx)
            if cuenta is None:
                raise e.ErrorAplicacion(
                    e.INTEGRATION_UNAVAILABLE, "No hay cuenta receptora configurada."
                )
            ahora = reloj.ahora()
            pago_row = cx.execute(select(pagos).where(pagos.c.compra_id == id)).first()
            pago_id = pago_row.id if pago_row else uuid.uuid4()
            if pago_row is None:
                cx.execute(
                    insert(pagos).values(
                        id=pago_id,
                        compra_id=id,
                        modo=compra.modo,
                        entorno_aplicacion=compra.entorno_aplicacion,
                        moneda=compra.moneda,
                        importe_debido=compra.importe,
                        estado="pendiente",
                        conciliacion_estado="pendiente",
                        creado_en=ahora,
                        actualizado_en=ahora,
                    )
                )
            prep = pagos_srv.crear_checkout(
                compra_id=str(compra.id),
                titulo="Membresía Maker 3DAltoque",
                importe=Decimal(str(compra.importe)),
                moneda=str(compra.moneda),
                canal=datos.canal,
            )
            ref_checkout = prep.referencia_checkout
            cx.execute(
                insert(intentos_pago).values(
                    id=uuid.uuid4(),
                    pago_id=pago_id,
                    cuenta_pago_id=cuenta.id,
                    proveedor=cuenta.proveedor,
                    ambiente_proveedor=cuenta.ambiente_proveedor,
                    modo=compra.modo,
                    clave_operacion=clave,
                    referencia_negocio=str(id),
                    referencia_checkout=ref_checkout,
                    importe_solicitado=compra.importe,
                    moneda=compra.moneda,
                    estado="creado",
                    ultimo_error=None,
                    creado_en=ahora,
                    actualizado_en=ahora,
                )
            )
            resp: dict[str, Any] = {
                "id": str(compra.id),
                "estado": compra.estado,
                "importe": formatear_importe(Decimal(str(compra.importe))),
                "moneda": compra.moneda,
                "modo": compra.modo,
                "referencia_checkout": ref_checkout,
                "checkout_url": prep.checkout_url,
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "checkout", clave, huella, 200, resp, reloj
            )
            return resp

    @router.get("/compras-membresia/{id}")
    def get_compra(id: uuid.UUID, actor: Annotated[Actor, Depends(deps.actor)]) -> dict[str, Any]:
        with motor.connect() as cx:
            compra = cx.execute(
                select(compras_membresia).where(compras_membresia.c.id == id)
            ).first()
            if compra is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La compra no está disponible.")
            mem = cx.execute(
                select(membresias_maker).where(membresias_maker.c.id == compra.membresia_id)
            ).first()
            assert mem is not None
            maker = cx.execute(select(makers).where(makers.c.id == mem.maker_id)).first()
            assert maker is not None
            if (
                maker.usuario_id != actor.cuenta.usuario_id
                and Rol.ADMINISTRADOR not in actor.cuenta.roles
            ):
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La compra no está disponible.")
            return _serializar_compra(cx, compra, maker.id)

    @router.post("/webhooks/mercadopago")
    async def webhook_mercadopago(
        request: Request,
        x_signature: Annotated[str | None, Header(alias="X-Signature")] = None,
        x_request_id: Annotated[str | None, Header(alias="X-Request-Id")] = None,
    ) -> dict[str, Any]:
        raw = await request.body()
        data_id: str | None = None
        try:
            crudo_json = json.loads(raw)
            if isinstance(crudo_json, dict) and isinstance(crudo_json.get("data"), dict):
                raw_id = crudo_json["data"].get("id")
                data_id = str(raw_id) if raw_id is not None else None
        except ValueError:
            pass
        if not pagos_srv.verificar_firma_webhook(raw, x_signature, x_request_id, data_id):
            raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "Firma de notificación inválida.")
        payload = WebhookInput.model_validate_json(raw)
        evento_id = str(payload.id or uuid.uuid4())
        recurso_id = str(payload.data.id) if payload.data else evento_id

        with motor.begin() as cx:
            cuenta = _cuenta_pago_activa(cx)
            if cuenta is None:
                raise e.ErrorAplicacion(
                    e.INTEGRATION_UNAVAILABLE, "No hay cuenta receptora configurada."
                )
            ya = cx.execute(
                select(eventos_proveedor.c.id).where(
                    eventos_proveedor.c.cuenta_pago_id == cuenta.id,
                    eventos_proveedor.c.evento_externo_id == evento_id,
                )
            ).first()
            if ya is not None:
                return {"recibido": True, "duplicado": True}

            ahora = reloj.ahora()
            ev_uuid = uuid.uuid4()
            cx.execute(
                insert(eventos_proveedor).values(
                    id=ev_uuid,
                    cuenta_pago_id=cuenta.id,
                    evento_externo_id=evento_id,
                    tipo_evento=payload.type or "payment",
                    recurso_externo_id=recurso_id,
                    operacion_pago_id=None,
                    estado_procesamiento="recibido",
                    payload_minimo={"id": evento_id, "type": payload.type, "recurso": recurso_id},
                    recibido_en=ahora,
                    procesado_en=None,
                    error_procesamiento=None,
                )
            )
            if config.cobros is Cobros.REALES:
                verificado = pagos_srv.consultar_pago(recurso_id)
                if not verificado.aprobado or not verificado.referencia_negocio:
                    cx.execute(
                        update(eventos_proveedor)
                        .where(eventos_proveedor.c.id == ev_uuid)
                        .values(
                            estado_procesamiento="ignorado",
                            procesado_en=ahora,
                            error_procesamiento=f"estado={verificado.estado}",
                        )
                    )
                    return {"recibido": True, "duplicado": False}
                try:
                    compra_uuid = uuid.UUID(verificado.referencia_negocio)
                except ValueError:
                    return {"recibido": True, "duplicado": False}
                compra = cx.execute(
                    select(compras_membresia)
                    .where(compras_membresia.c.id == compra_uuid)
                    .with_for_update()
                ).first()
                if compra is None:
                    return {"recibido": True, "duplicado": False}
                if (
                    verificado.importe is not None
                    and verificado.importe != Decimal(str(compra.importe))
                ) or (verificado.moneda is not None and verificado.moneda != compra.moneda):
                    cx.execute(
                        update(eventos_proveedor)
                        .where(eventos_proveedor.c.id == ev_uuid)
                        .values(
                            estado_procesamiento="error",
                            procesado_en=ahora,
                            error_procesamiento="Discrepancia de importe o moneda.",
                        )
                    )
                    return {"recibido": True, "duplicado": False}
            else:
                try:
                    compra_uuid = uuid.UUID(recurso_id)
                except ValueError:
                    return {"recibido": True, "duplicado": False}
                compra = cx.execute(
                    select(compras_membresia)
                    .where(compras_membresia.c.id == compra_uuid)
                    .with_for_update()
                ).first()
            if compra is not None:
                _conceder_periodo_por_compra(
                    cx, compra=compra, reloj=reloj, correlacion_id=request.state.request_id
                )
                cx.execute(
                    update(eventos_proveedor)
                    .where(eventos_proveedor.c.id == ev_uuid)
                    .values(estado_procesamiento="procesado", procesado_en=ahora)
                )
        return {"recibido": True, "duplicado": False}

    @router.post("/admin/compras-membresia/{id}/conciliacion")
    def conciliar_compra(
        id: uuid.UUID,
        datos: MotivoInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "soporte")
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "conciliar_compra", clave, huella
        )
        if previo is not None:
            return previo[1]
        with motor.begin() as cx:
            compra = cx.execute(
                select(compras_membresia).where(compras_membresia.c.id == id).with_for_update()
            ).first()
            if compra is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La compra no existe.")
            _conceder_periodo_por_compra(
                cx, compra=compra, reloj=reloj, correlacion_id=request.state.request_id
            )
            mem = cx.execute(
                select(membresias_maker).where(membresias_maker.c.id == compra.membresia_id)
            ).first()
            assert mem is not None
            registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="compra_membresia",
                entidad_id=id,
                accion="conciliar_compra",
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                motivo=datos.motivo,
            )
            compra_act = cx.execute(
                select(compras_membresia).where(compras_membresia.c.id == id)
            ).first()
            resp = _serializar_compra(cx, compra_act, mem.maker_id)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "conciliar_compra", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/admin/compras-membresia/{id}/devoluciones")
    def devolver_compra(
        id: uuid.UUID,
        datos: DevolucionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "soporte")
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "devolver_compra", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            compra = cx.execute(
                select(compras_membresia).where(compras_membresia.c.id == id).with_for_update()
            ).first()
            if compra is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La compra no existe.")
            pago = cx.execute(select(pagos).where(pagos.c.compra_id == id)).first()
            if pago is None:
                raise e.ErrorAplicacion(
                    e.RESOURCE_UNAVAILABLE, "La compra no tiene pago registrado."
                )
            # PD-09: exige caso autorizado vinculado al mismo pago.
            caso = cx.execute(
                select(casos_soporte).where(casos_soporte.c.id == datos.caso_id)
            ).first()
            if caso is None or caso.pago_id != pago.id or caso.estado != "autorizado_devolucion":
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN,
                    "La devolución requiere un caso autorizado vinculado al mismo pago.",
                )
            if config.cobros is Cobros.REALES:
                intento = cx.execute(
                    select(intentos_pago.c.referencia_checkout)
                    .where(intentos_pago.c.pago_id == pago.id)
                    .order_by(intentos_pago.c.creado_en.desc())
                ).first()
                if intento is not None and intento.referencia_checkout:
                    pagos_srv.devolver_pago(str(intento.referencia_checkout))
            reemb_id = uuid.uuid4()
            cx.execute(
                insert(reembolsos).values(
                    id=reemb_id,
                    pago_id=pago.id,
                    operacion_cobro_id=None,
                    operacion_resultado_id=None,
                    solicitado_por=actor.cuenta.usuario_id,
                    monto=pago.importe_debido,
                    moneda=pago.moneda,
                    motivo=datos.motivo,
                    clave_operacion=clave,
                    estado="confirmado",
                    creado_en=reloj.ahora(),
                )
            )
            # Retira de vigencia únicamente el período asociado a esta compra (PD-09).
            cx.execute(
                update(periodos_membresia)
                .where(periodos_membresia.c.compra_id == id)
                .values(estado="revocado")
            )
            cx.execute(
                update(compras_membresia)
                .where(compras_membresia.c.id == id)
                .values(estado="reembolsada", version=compra.version + 1)
            )
            registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="reembolso",
                entidad_id=reemb_id,
                accion="autorizar_devolucion",
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                motivo=datos.motivo,
                datos_pertinentes={"caso_id": str(datos.caso_id), "pago_id": str(pago.id)},
            )
            resp = {
                "id": str(reemb_id),
                "estado": "confirmado",
                "importe": formatear_importe(Decimal(str(pago.importe_debido))),
                "moneda": pago.moneda,
                "modo": compra.modo,
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "devolver_compra", clave, huella, 200, resp, reloj
            )
            return resp

    @router.patch("/admin/configuracion/membresia")
    def configurar_membresia(
        datos: PlanInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "soporte")
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "configurar_membresia", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            actual = _plan_vigente(cx)
            if actual is not None and actual.numero != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La versión del plan cambió.")
            nuevo_num = (actual.numero + 1) if actual is not None else 1
            ahora = reloj.ahora()
            cfg_id = uuid.uuid4()
            valores = {
                "importe": datos.importe,
                "moneda": datos.moneda,
                "duracion_dias": DIAS_PERIODO_PAGO_DEFAULT,
                "prueba_dias": (
                    datos.prueba_dias
                    if datos.prueba_dias is not None
                    else DIAS_PRUEBA_GENERAL_DEFAULT
                ),
                "fundador_dias": (
                    datos.fundador_dias
                    if datos.fundador_dias is not None
                    else DIAS_FUNDADOR_DEFAULT
                ),
                "cupo_fundador": (
                    datos.cupo_fundador
                    if datos.cupo_fundador is not None
                    else CUPO_FUNDADOR_DEFAULT
                ),
            }
            cx.execute(
                insert(configuraciones_versiones).values(
                    id=cfg_id,
                    dominio="membresia",
                    numero=nuevo_num,
                    valores=valores,
                    creada_por=actor.cuenta.usuario_id,
                    motivo=datos.motivo,
                    creado_en=ahora,
                )
            )
            plan_id = uuid.uuid4()
            cx.execute(
                insert(planes_membresia_versiones).values(
                    id=plan_id,
                    codigo_plan=CODIGO_PLAN_UNICO,
                    numero=nuevo_num,
                    importe=Decimal(datos.importe),
                    moneda=datos.moneda,
                    periodo_unidad="mes",
                    periodo_cantidad=datos.duracion_meses,
                    condiciones=valores,
                    configuracion_version_id=cfg_id,
                    creado_por=actor.cuenta.usuario_id,
                    creado_en=ahora,
                )
            )
            resp = {
                "id": str(plan_id),
                "importe": formatear_importe(Decimal(datos.importe)),
                "moneda": datos.moneda,
                "duracion_meses": datos.duracion_meses,
                "prueba_dias": valores["prueba_dias"],
                "fundador_dias": valores["fundador_dias"],
                "version": nuevo_num,
                "acciones_permitidas": [],
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "configurar_membresia", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/admin/makers/{id}/fundador")
    def asignar_fundador(
        id: uuid.UUID,
        datos: FundadorInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "soporte")
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "asignar_fundador", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            # Lock transaccional para garantizar cupo atómico de fundadores (PD-10).
            cx.execute(text("SELECT pg_advisory_xact_lock(hashtext('cupo_fundadores'))"))
            cfg = cx.execute(
                select(configuraciones_versiones).where(
                    configuraciones_versiones.c.id == datos.configuracion_version_id
                )
            ).first()
            if cfg is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED, "Configuración de fundadores inexistente."
                )
            cupo_max = int((cfg.valores or {}).get("cupo_fundador", CUPO_FUNDADOR_DEFAULT))
            dias_fund = int((cfg.valores or {}).get("fundador_dias", DIAS_FUNDADOR_DEFAULT))
            asignados = cx.execute(
                select(func.count())
                .select_from(membresias_maker)
                .where(membresias_maker.c.es_fundador.is_(True))
            ).scalar_one()
            mem = cx.execute(
                select(membresias_maker).where(membresias_maker.c.maker_id == id).with_for_update()
            ).first()
            if mem is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El maker no tiene membresía.")
            if mem.es_fundador:
                resp = _estado_membresia(cx, mem, reloj.ahora())
                _guardar_idempotente(
                    cx, actor.cuenta.usuario_id, "asignar_fundador", clave, huella, 200, resp, reloj
                )
                return resp
            if int(asignados) >= cupo_max:
                raise e.ErrorAplicacion(
                    e.FOUNDER_CAPACITY_EXHAUSTED, "Se agotó el cupo del programa fundador."
                )
            ahora = reloj.ahora()
            cx.execute(
                update(membresias_maker)
                .where(membresias_maker.c.id == mem.id)
                .values(
                    es_fundador=True,
                    fundador_configuracion_id=cfg.id,
                    fundador_asignado_por=actor.cuenta.usuario_id,
                    fundador_asignado_en=ahora,
                )
            )
            # Conversión: conserva inicio original y extiende hasta 90 días totales (PD-10).
            prueba = cx.execute(
                select(periodos_membresia).where(
                    periodos_membresia.c.membresia_id == mem.id,
                    periodos_membresia.c.origen == "prueba_general",
                )
            ).first()
            if prueba is not None:
                cx.execute(
                    update(periodos_membresia)
                    .where(periodos_membresia.c.id == prueba.id)
                    .values(
                        origen="prueba_fundador",
                        fin_en=prueba.inicio_en + timedelta(days=dias_fund),
                    )
                )
            registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="membresia_maker",
                entidad_id=mem.id,
                accion="asignar_fundador",
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                motivo=datos.motivo,
            )
            mem_act = cx.execute(
                select(membresias_maker).where(membresias_maker.c.id == mem.id)
            ).first()
            resp = _estado_membresia(cx, mem_act, ahora)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "asignar_fundador", clave, huella, 200, resp, reloj
            )
            return resp

    return router
