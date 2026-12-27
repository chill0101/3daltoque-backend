"""Rutas de avisos (F14), reputación (F18), admin (F20), reportes (F21) y eventos (F24)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.api.paginacion_http import paginar_lista
from altoque.adaptadores.api.perfiles_rutas import _buscar_idempotente, _guardar_idempotente
from altoque.adaptadores.persistencia.auditoria import registrar_auditoria
from altoque.adaptadores.persistencia.cola import Evento, registrar_evento
from altoque.adaptadores.persistencia.idempotencia import (
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.adaptadores.persistencia.tablas import (
    casos_soporte,
    configuraciones_versiones,
    conversaciones,
    entregas,
    eventos_salida,
    historial_pedidos,
    makers,
    notificaciones,
    pagos,
    participantes_conversacion,
    pedidos,
    preferencias_notificacion,
    productos_maker,
    reembolsos,
    usuarios,
    valoracion_criterios,
    valoraciones,
)
from altoque.aplicacion.identidad import Actor, exigir_admin
from altoque.aplicacion.paginacion import CodificadorCursor
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e
from altoque.dominio.acciones import ACCIONES_POR_CAPACIDAD_ADMIN, CONSULTAR_REPORTES
from altoque.dominio.dinero import redondear_importe
from altoque.worker.manejadores import POLITICA_AVISOS

MAX_REPROGRAMACIONES_ENTREGA = 2  # PD-08


class NotificacionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leida: bool


class PreferenciaAvisoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    activo: bool


class CriterioValoracionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterio: str = Field(min_length=1)
    puntaje: int = Field(ge=1, le=5)


class ValoracionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterios_version_id: uuid.UUID
    criterios: list[CriterioValoracionInput] = Field(min_length=1)
    comentario: str | None = None


class ModeracionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    accion: str = Field(min_length=1)
    motivo: str = Field(min_length=1)


class CasoSoporteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reportado_por: uuid.UUID
    tipo: str = Field(min_length=1)
    descripcion: str = Field(min_length=1)
    pago_id: uuid.UUID | None = None
    pedido_id: uuid.UUID | None = None
    solicitud_id: uuid.UUID | None = None
    asignado_a: uuid.UUID | None = None


def _serializar_notificacion(n: Any) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "evento_id": str(n.evento_salida_id),
        "recurso_id": str(n.recurso_id),
        "tipo_aviso": n.tipo_aviso,
        "titulo": n.titulo,
        "texto": n.texto,
        "leida": n.leida_en is not None,
        "creado_en": n.creado_en.isoformat(),
        "acciones_permitidas": [],
    }


def _serializar_valoracion(cx: Connection, v: Any) -> dict[str, Any]:
    crits = cx.execute(
        select(valoracion_criterios).where(valoracion_criterios.c.valoracion_id == v.id)
    ).all()
    return {
        "id": str(v.id),
        "pedido_id": str(v.pedido_id),
        "autor_id": str(v.autor_id),
        "contraparte_id": str(v.destinatario_id),
        "puntaje_global": str(v.puntaje_global),
        "criterios": [{"criterio": c.criterio_codigo, "puntaje": float(c.puntaje)} for c in crits],
        "comentario": v.comentario,
        "estado": v.estado,
        "creado_en": v.creado_en.isoformat(),
        "acciones_permitidas": [],
    }


def _acciones_caso(actor: Actor | None) -> list[str]:
    if actor is None:
        return []
    acciones: list[str] = []
    for cap in actor.cuenta.capacidades_admin:
        for acc in ACCIONES_POR_CAPACIDAD_ADMIN.get(cap, ()):
            if (
                acc
                in {
                    "cancelar_pedido_por_inasistencia",
                    "aprobar_reapertura",
                    "rechazar_reapertura",
                    "autorizar_devolucion",
                    "bloquear_usuario",
                    "desbloquear_usuario",
                }
                and acc not in acciones
            ):
                acciones.append(acc)
    return acciones


def _serializar_caso(c: Any, actor: Actor | None = None) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "recurso_id": str(c.revision_id or c.pedido_id or c.pago_id or c.solicitud_id or c.id),
        "estado": c.estado,
        "reportado_por": str(c.reportado_por) if c.reportado_por else None,
        "pago_id": str(c.pago_id) if c.pago_id else None,
        "pedido_id": str(c.pedido_id) if c.pedido_id else None,
        "revision_id": str(c.revision_id) if c.revision_id else None,
        "solicitud_id": str(c.solicitud_id) if c.solicitud_id else None,
        "tipo": c.tipo,
        "descripcion": c.descripcion,
        "resolucion": c.resolucion,
        "version": int(c.version),
        "creado_en": c.creado_en.isoformat(),
        "acciones_permitidas": _acciones_caso(actor) if c.estado == "abierto" else [],
    }


def crear_router_operacion(
    *,
    motor: Engine,
    deps: DependenciasIdentidad,
    reloj: Reloj,
    codificador: CodificadorCursor,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    # --- F14: Notificaciones y preferencias ---

    @router.get("/notificaciones")
    def listar_notificaciones(
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            filas = cx.execute(
                select(notificaciones)
                .where(
                    notificaciones.c.destinatario_id == actor.cuenta.usuario_id,
                    notificaciones.c.visible_en_app.is_(True),
                )
                .order_by(notificaciones.c.creado_en.desc())
            ).all()
            items = [_serializar_notificacion(n) for n in filas]
            return paginar_lista(
                codificador,
                items,
                limit=limit,
                cursor=cursor,
                ambito=f"notificaciones:{actor.cuenta.usuario_id}",
            )

    @router.patch("/notificaciones/{id}")
    def marcar_notificacion_leida(
        id: uuid.UUID,
        datos: NotificacionInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        validar_clave_idempotencia(idempotency_key)
        if not datos.leida:
            raise e.ErrorAplicacion(e.VALIDATION_FAILED, "Solo se admite leida=true.")
        with motor.begin() as cx:
            n = cx.execute(
                select(notificaciones).where(
                    notificaciones.c.id == id,
                    notificaciones.c.destinatario_id == actor.cuenta.usuario_id,
                )
            ).first()
            if n is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La notificación no existe.")
            if n.leida_en is None:
                cx.execute(
                    update(notificaciones)
                    .where(notificaciones.c.id == id)
                    .values(leida_en=reloj.ahora())
                )
            n_act = cx.execute(select(notificaciones).where(notificaciones.c.id == id)).first()
            return _serializar_notificacion(n_act)

    @router.get("/notificaciones/preferencias")
    def obtener_preferencias_avisos(
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            overrides = {
                (r.tipo_aviso, r.canal): bool(r.activo)
                for r in cx.execute(
                    select(preferencias_notificacion).where(
                        preferencias_notificacion.c.usuario_id == actor.cuenta.usuario_id
                    )
                ).all()
            }
        items: list[dict[str, Any]] = []
        for tipo, canales in POLITICA_AVISOS.items():
            for canal, (por_defecto, obligatorio) in canales.items():
                activo = True if obligatorio else overrides.get((tipo, canal), por_defecto)
                items.append(
                    {
                        "tipo": tipo,
                        "canal": canal,
                        "activo": activo,
                        "activo_por_defecto": por_defecto,
                        "obligatorio": obligatorio,
                    }
                )
        return {"items": items}

    @router.put("/notificaciones/preferencias/{tipo}/{canal}")
    def actualizar_preferencia_aviso(
        tipo: str,
        canal: str,
        datos: PreferenciaAvisoInput,
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        if tipo not in POLITICA_AVISOS or canal not in {"app", "correo"}:
            raise e.ErrorAplicacion(e.VALIDATION_FAILED, "Tipo de aviso o canal inválido.")
        por_defecto, obligatorio = POLITICA_AVISOS[tipo][canal]
        if obligatorio and not datos.activo:
            raise e.ErrorAplicacion(
                e.ACTION_FORBIDDEN,
                f"El canal {canal} es obligatorio para {tipo} y no puede desactivarse.",
            )
        ahora = reloj.ahora()
        with motor.begin() as cx:
            stmt = (
                pg_insert(preferencias_notificacion)
                .values(
                    usuario_id=actor.cuenta.usuario_id,
                    tipo_aviso=tipo,
                    canal=canal,
                    activo=True if obligatorio else datos.activo,
                    actualizado_en=ahora,
                )
                .on_conflict_do_update(
                    index_elements=["usuario_id", "tipo_aviso", "canal"],
                    set_={"activo": True if obligatorio else datos.activo, "actualizado_en": ahora},
                )
            )
            cx.execute(stmt)
        return {
            "tipo": tipo,
            "canal": canal,
            "activo": True if obligatorio else datos.activo,
            "activo_por_defecto": por_defecto,
            "obligatorio": obligatorio,
        }

    # --- F18: Valoraciones y reputación ---

    @router.post("/pedidos/{id}/valoraciones")
    def crear_valoracion(
        id: uuid.UUID,
        datos: ValoracionInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "crear_valoracion", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            p = cx.execute(select(pedidos).where(pedidos.c.id == id)).first()
            if p is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pedido no existe.")
            if p.estado != "completado":
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "Solo se valoran pedidos con recepción confirmada."
                )
            mk = cx.execute(select(makers).where(makers.c.id == p.maker_id)).first()
            assert mk is not None
            if actor.cuenta.usuario_id == p.cliente_id:
                rol_autor = "cliente"
                destinatario_id = mk.usuario_id
            elif actor.cuenta.usuario_id == mk.usuario_id:
                rol_autor = "maker"
                destinatario_id = p.cliente_id
            else:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "No participás en este pedido.")
            cfg = cx.execute(
                select(configuraciones_versiones).where(
                    configuraciones_versiones.c.id == datos.criterios_version_id,
                    configuraciones_versiones.c.dominio == "valoracion",
                )
            ).first()
            if cfg is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED, "Versión de criterios de valoración inválida."
                )
            permitidos = set(cfg.valores.get("criterios", []))
            codigos = [c.criterio for c in datos.criterios]
            if len(set(codigos)) != len(codigos) or not set(codigos).issubset(permitidos):
                raise e.ErrorAplicacion(e.VALIDATION_FAILED, "Criterios de valoración inválidos.")
            dup = cx.execute(
                select(valoraciones.c.id).where(
                    valoraciones.c.pedido_id == id,
                    valoraciones.c.autor_id == actor.cuenta.usuario_id,
                )
            ).first()
            if dup is not None:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "Ya valoraste este pedido.")
            promedio = redondear_importe(
                sum(Decimal(c.puntaje) for c in datos.criterios) / Decimal(len(datos.criterios))
            )
            ahora = reloj.ahora()
            val_id = uuid.uuid4()
            cx.execute(
                insert(valoraciones).values(
                    id=val_id,
                    pedido_id=id,
                    autor_id=actor.cuenta.usuario_id,
                    destinatario_id=destinatario_id,
                    rol_autor=rol_autor,
                    configuracion_version_id=datos.criterios_version_id,
                    puntaje_global=promedio,
                    comentario=datos.comentario,
                    estado="publicado",
                    clave_operacion=clave,
                    creado_en=ahora,
                )
            )
            for c in datos.criterios:
                cx.execute(
                    insert(valoracion_criterios).values(
                        valoracion_id=val_id,
                        criterio_codigo=c.criterio,
                        puntaje=Decimal(c.puntaje),
                    )
                )
            v_act = cx.execute(select(valoraciones).where(valoraciones.c.id == val_id)).first()
            resp = _serializar_valoracion(cx, v_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "crear_valoracion", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.get("/pedidos/{id}/valoraciones")
    def listar_valoraciones_pedido(
        id: uuid.UUID,
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            p = cx.execute(select(pedidos).where(pedidos.c.id == id)).first()
            if p is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pedido no existe.")
            mk = cx.execute(select(makers).where(makers.c.id == p.maker_id)).first()
            if actor.cuenta.usuario_id != p.cliente_id and (
                mk is None or actor.cuenta.usuario_id != mk.usuario_id
            ):
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "Sin acceso al pedido.")
            filas = cx.execute(
                select(valoraciones).where(
                    valoraciones.c.pedido_id == id,
                    valoraciones.c.estado == "publicado",
                )
            ).all()
            return {"items": [_serializar_valoracion(cx, v) for v in filas], "next_cursor": None}

    @router.get("/makers/{id}/reputacion")
    def reputacion_maker(
        id: uuid.UUID,
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            mk = cx.execute(select(makers).where(makers.c.id == id)).first()
            if mk is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El maker no existe.")
            agg = cx.execute(
                select(
                    func.avg(valoraciones.c.puntaje_global),
                    func.count(valoraciones.c.id),
                ).where(
                    valoraciones.c.destinatario_id == mk.usuario_id,
                    valoraciones.c.estado == "publicado",
                )
            ).first()
            prom = round(float(agg[0]), 2) if agg and agg[0] is not None else None
            cant = int(agg[1]) if agg else 0
            filas = cx.execute(
                select(valoraciones)
                .where(
                    valoraciones.c.destinatario_id == mk.usuario_id,
                    valoraciones.c.estado == "publicado",
                )
                .order_by(valoraciones.c.creado_en.desc())
            ).all()
            pagina = paginar_lista(
                codificador,
                [_serializar_valoracion(cx, v) for v in filas],
                limit=limit,
                cursor=cursor,
                ambito=f"reputacion:{id}",
            )
            return {"promedio": prom, "cantidad": cant, **pagina}

    @router.post("/admin/valoraciones/{id}/moderacion")
    def moderar_valoracion(
        id: uuid.UUID,
        datos: ModeracionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "moderacion")
        validar_clave_idempotencia(idempotency_key)
        nuevo_estado = "oculto" if datos.accion in {"ocultar", "moderar"} else "publicado"
        with motor.begin() as cx:
            v = cx.execute(
                select(valoraciones).where(valoraciones.c.id == id).with_for_update()
            ).first()
            if v is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La valoración no existe.")
            cx.execute(
                update(valoraciones).where(valoraciones.c.id == id).values(estado=nuevo_estado)
            )
            registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="valoracion",
                entidad_id=id,
                accion=datos.accion,
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                origen_proceso="api",
                motivo=datos.motivo,
            )
            v_act = cx.execute(select(valoraciones).where(valoraciones.c.id == id)).first()
            return _serializar_valoracion(cx, v_act)

    # --- F20: Panel de administración y soporte ---

    @router.get("/admin/casos")
    def listar_casos(
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "soporte")
        with motor.connect() as cx:
            filas = cx.execute(
                select(casos_soporte).order_by(casos_soporte.c.creado_en.desc())
            ).all()
            items = [_serializar_caso(c, actor) for c in filas]
            return paginar_lista(
                codificador,
                items,
                limit=limit,
                cursor=cursor,
                ambito=f"admin_casos:{actor.cuenta.usuario_id}",
            )

    @router.post("/admin/casos")
    def crear_caso(
        datos: CasoSoporteInput,
        request: Request,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "soporte")
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(motor, actor.cuenta.usuario_id, "crear_caso", clave, huella)
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            caso_id = uuid.uuid4()
            ahora = reloj.ahora()
            cx.execute(
                insert(casos_soporte).values(
                    id=caso_id,
                    reportado_por=datos.reportado_por,
                    pedido_id=datos.pedido_id,
                    pago_id=datos.pago_id,
                    solicitud_id=datos.solicitud_id,
                    asignado_a=datos.asignado_a or actor.cuenta.usuario_id,
                    tipo=datos.tipo,
                    descripcion=datos.descripcion,
                    estado="abierto",
                    version=1,
                    creado_en=ahora,
                )
            )
            registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="caso_soporte",
                entidad_id=caso_id,
                accion="crear_caso",
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                origen_proceso="api",
                motivo=datos.descripcion,
            )
            c_act = cx.execute(select(casos_soporte).where(casos_soporte.c.id == caso_id)).first()
            resp = _serializar_caso(c_act, actor)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "crear_caso", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/admin/casos/{id}/intervenciones")
    def intervenir_caso(
        id: uuid.UUID,
        datos: ModeracionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        capacidad = (
            "moderacion"
            if datos.accion in {"bloquear_usuario", "desbloquear_usuario"}
            else "soporte"
        )
        exigir_admin(actor, reloj, capacidad)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "intervenir_caso", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            caso = cx.execute(
                select(casos_soporte).where(casos_soporte.c.id == id).with_for_update()
            ).first()
            if caso is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El caso no existe.")
            if caso.version != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El caso cambió de versión.")
            ahora = reloj.ahora()
            if datos.accion == "aprobar_reapertura":
                nuevo_estado = "reapertura_aprobada"
            elif datos.accion == "rechazar_reapertura":
                nuevo_estado = "reapertura_rechazada"
            elif datos.accion == "cancelar_pedido_por_inasistencia":
                if caso.pedido_id is None:
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED, "El caso no tiene un pedido vinculado."
                    )
                p = cx.execute(
                    select(pedidos).where(pedidos.c.id == caso.pedido_id).with_for_update()
                ).first()
                if p is None or p.estado in {"completado", "cancelado"}:
                    raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El pedido ya está cerrado.")
                cx.execute(
                    update(pedidos)
                    .where(pedidos.c.id == p.id)
                    .values(estado="cancelado", cerrado_en=ahora, version=int(p.version) + 1)
                )
                cx.execute(
                    update(entregas).where(entregas.c.pedido_id == p.id).values(estado="cancelada")
                )
                cx.execute(
                    update(conversaciones)
                    .where(conversaciones.c.pedido_id == p.id)
                    .values(estado="solo_lectura")
                )
                cx.execute(
                    update(participantes_conversacion)
                    .where(
                        participantes_conversacion.c.conversacion_id.in_(
                            select(conversaciones.c.id).where(conversaciones.c.pedido_id == p.id)
                        )
                    )
                    .values(puede_enviar=False)
                )
                cx.execute(
                    insert(historial_pedidos).values(
                        id=uuid.uuid4(),
                        pedido_id=p.id,
                        actor_id=actor.cuenta.usuario_id,
                        origen_proceso="soporte",
                        estado_anterior=p.estado,
                        estado_nuevo="cancelado",
                        motivo=datos.motivo,
                        clave_operacion=clave,
                        ocurrido_en=ahora,
                    )
                )
                registrar_evento(
                    cx,
                    Evento(
                        tipo="pedido.cancelado",
                        entidad_tipo="pedido",
                        entidad_id=p.id,
                        correlacion_id=request.state.request_id,
                        clave_evento=f"pedido-cancelado:{p.id}",
                        payload_minimo={
                            "pedido_id": str(p.id),
                            "cliente_id": str(p.cliente_id),
                            "maker_id": str(p.maker_id),
                            "origen": "soporte",
                        },
                    ),
                    reloj,
                )
                nuevo_estado = "resuelto"
            elif datos.accion == "autorizar_devolucion":
                if caso.pago_id is None:
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED, "El caso debe vincularse al pago a devolver."
                    )
                pago = cx.execute(
                    select(pagos).where(pagos.c.id == caso.pago_id).with_for_update()
                ).first()
                if pago is None:
                    raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pago no existe.")
                cx.execute(
                    insert(reembolsos).values(
                        id=uuid.uuid4(),
                        pago_id=pago.id,
                        caso_soporte_id=caso.id,
                        importe=pago.importe,
                        moneda=pago.moneda,
                        estado="autorizado",
                        motivo=datos.motivo,
                        autorizado_por=actor.cuenta.usuario_id,
                        creado_en=ahora,
                    )
                )
                nuevo_estado = "resuelto"
            elif datos.accion in {"bloquear_usuario", "desbloquear_usuario"}:
                if caso.reportado_por is None:
                    raise e.ErrorAplicacion(e.VALIDATION_FAILED, "Falta el usuario a moderar.")
                est_u = "bloqueada" if datos.accion == "bloquear_usuario" else "activa"
                cx.execute(
                    update(usuarios).where(usuarios.c.id == caso.reportado_por).values(estado=est_u)
                )
                nuevo_estado = "resuelto"
            else:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED, f"Acción administrativa no admitida: {datos.accion}"
                )

            cx.execute(
                update(casos_soporte)
                .where(casos_soporte.c.id == id)
                .values(
                    estado=nuevo_estado,
                    resolucion=datos.motivo,
                    version=int(caso.version) + 1,
                    cerrado_en=ahora,
                )
            )
            aud_id = registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="caso_soporte",
                entidad_id=id,
                accion=datos.accion,
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                origen_proceso="api",
                motivo=datos.motivo,
            )
            resp = {
                "id": str(aud_id),
                "recurso_id": str(id),
                "actor_id": str(actor.cuenta.usuario_id),
                "accion": datos.accion,
                "motivo": datos.motivo,
                "creado_en": ahora.isoformat(),
                "acciones_permitidas": [],
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "intervenir_caso", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/admin/publicaciones/{tipo}/{id}/moderacion")
    def moderar_publicacion(
        tipo: str,
        id: uuid.UUID,
        datos: ModeracionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "moderacion")
        validar_clave_idempotencia(idempotency_key)
        if tipo not in {"producto", "maker"}:
            raise e.ErrorAplicacion(e.VALIDATION_FAILED, "Tipo de publicación inválido.")
        with motor.begin() as cx:
            ahora = reloj.ahora()
            if tipo == "producto":
                nuevo_est = "pausado" if datos.accion in {"ocultar", "pausar"} else "retirado"
                res_upd = cx.execute(
                    update(productos_maker)
                    .where(productos_maker.c.id == id)
                    .values(estado=nuevo_est, actualizado_en=ahora)
                )
                if res_upd.rowcount == 0:
                    raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El producto no existe.")
            else:
                nuevo_est = (
                    "suspendido" if datos.accion in {"suspender", "ocultar"} else "habilitado"
                )
                res_upd = cx.execute(
                    update(makers).where(makers.c.id == id).values(estado=nuevo_est)
                )
                if res_upd.rowcount == 0:
                    raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El maker no existe.")
            aud_id = registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo=tipo,
                entidad_id=id,
                accion=datos.accion,
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                origen_proceso="api",
                motivo=datos.motivo,
            )
            return {
                "id": str(aud_id),
                "recurso_id": str(id),
                "actor_id": str(actor.cuenta.usuario_id),
                "accion": datos.accion,
                "motivo": datos.motivo,
                "creado_en": ahora.isoformat(),
                "acciones_permitidas": [],
            }

    # --- F21: Reportes de actividad ---

    @router.get("/admin/reportes/actividad")
    def reporte_actividad(
        desde: Annotated[datetime, Query()],
        hasta: Annotated[datetime, Query()],
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        exigir_admin(actor, reloj, "reportes")
        with motor.connect() as cx:
            cant_ped = int(
                cx.execute(
                    select(func.count())
                    .select_from(pedidos)
                    .where(pedidos.c.confirmado_en >= desde, pedidos.c.confirmado_en <= hasta)
                ).scalar_one()
            )
            cant_comp = int(
                cx.execute(
                    select(func.count())
                    .select_from(pedidos)
                    .where(
                        pedidos.c.estado == "completado",
                        pedidos.c.confirmado_en >= desde,
                        pedidos.c.confirmado_en <= hasta,
                    )
                ).scalar_one()
            )
            cant_casos = int(
                cx.execute(
                    select(func.count())
                    .select_from(casos_soporte)
                    .where(
                        casos_soporte.c.creado_en >= desde,
                        casos_soporte.c.creado_en <= hasta,
                    )
                ).scalar_one()
            )
            cant_makers = int(
                cx.execute(
                    select(func.count()).select_from(makers).where(makers.c.estado == "habilitado")
                ).scalar_one()
            )
        return {
            "desde": desde.isoformat(),
            "hasta": hasta.isoformat(),
            "indicadores": [
                {"nombre": "pedidos_confirmados", "valor": cant_ped},
                {"nombre": "pedidos_completados", "valor": cant_comp},
                {"nombre": "casos_soporte", "valor": cant_casos},
                {"nombre": "makers_habilitados", "valor": cant_makers},
            ],
            "acciones_permitidas": [CONSULTAR_REPORTES],
        }

    # --- F24: Polling incremental de eventos ---

    @router.get("/eventos")
    def listar_eventos(
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            notif_ev_ids = select(notificaciones.c.evento_salida_id).where(
                notificaciones.c.destinatario_id == actor.cuenta.usuario_id
            )
            filas = cx.execute(
                select(eventos_salida)
                .where(
                    or_(
                        eventos_salida.c.id.in_(notif_ev_ids),
                        eventos_salida.c.entidad_id == actor.cuenta.usuario_id,
                    )
                )
                .order_by(eventos_salida.c.ocurrido_en.desc())
            ).all()
            items = [
                {
                    "id": str(ev.id),
                    "tipo": ev.tipo,
                    "version": int(ev.version_contrato),
                    "recurso_id": str(ev.entidad_id),
                    "creado_en": ev.ocurrido_en.isoformat(),
                    "acciones_permitidas": [],
                }
                for ev in filas
            ]
            return paginar_lista(
                codificador,
                items,
                limit=limit,
                cursor=cursor,
                ambito=f"eventos:{actor.cuenta.usuario_id}",
            )

    return router
