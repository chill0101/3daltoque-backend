"""Rutas de pedidos, cola maker, chat, revisión y entrega (F12, F13, F15-F17, F19, F22)."""

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, func, insert, select, update

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.api.paginacion_http import paginar_lista
from altoque.adaptadores.api.perfiles_rutas import _buscar_idempotente, _guardar_idempotente
from altoque.adaptadores.persistencia.auditoria import registrar_auditoria
from altoque.adaptadores.persistencia.cola import Evento, registrar_evento
from altoque.adaptadores.persistencia.geografia import crear_ubicacion_caba, esta_en_caba
from altoque.adaptadores.persistencia.idempotencia import (
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.adaptadores.persistencia.tablas import (
    archivos,
    auditoria,
    casos_soporte,
    condiciones_pedido,
    confirmaciones_entrega,
    conversaciones,
    decisiones_revision,
    entregas,
    evidencias,
    historial_pedidos,
    makers,
    mensaje_archivos,
    mensajes,
    participantes_conversacion,
    pedidos,
    puntos_encuentro,
    revisiones_resultado,
    rondas_busqueda,
    solicitud_versiones,
    solicitudes,
    trabajos,
    ubicaciones,
)
from altoque.aplicacion.identidad import Actor, exigir_rol
from altoque.aplicacion.paginacion import CodificadorCursor
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e
from altoque.dominio.acciones import VOLVER_A_BUSCAR
from altoque.dominio.dinero import formatear_importe
from altoque.dominio.identidad import Rol

MAX_CARACTERES_MENSAJE = 4000
MAX_ADJUNTOS_MENSAJE = 5
MAX_EVIDENCIAS_REVISION = 5
MAX_REPROGRAMACIONES_ENTREGA = 2  # PD-08
HORAS_SEGUIMIENTO_SOPORTE = 72  # PD-07
MESES_HISTORIAL_PEDIDOS = 12  # PD-12

ESTADOS_TERMINALES = frozenset({"completado", "cancelado"})
TRANSICIONES_PEDIDO: dict[str, set[str]] = {
    "confirmado": {"en_produccion", "cancelado"},
    "en_produccion": {"en_revision", "cancelado"},
    "en_revision": {"aprobado_para_entrega", "en_produccion", "cancelado"},
    "aprobado_para_entrega": {"en_entrega", "completado", "cancelado"},
    "en_entrega": {"completado", "cancelado"},
    "completado": set(),
    "cancelado": set(),
}


class TransicionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    estado_destino: str = Field(min_length=1)
    observacion: str | None = Field(default=None, min_length=1)


class MensajeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texto: str | None = Field(default=None, max_length=MAX_CARACTERES_MENSAJE)
    archivo_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_ADJUNTOS_MENSAJE)


class EvidenciaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    archivo_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_EVIDENCIAS_REVISION)
    observacion: str | None = Field(default=None, min_length=1)


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)


class RevisionDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    decision: str = Field(pattern="^(aprobada|observada)$")
    motivo: str | None = Field(default=None, min_length=1)


class PuntoEncuentroInlineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    etiqueta: str = Field(min_length=1, max_length=140)
    indicaciones: str | None = Field(default=None, max_length=400)
    zona_publica: str = Field(min_length=1, max_length=120)
    latitud: float = Field(ge=-90, le=90)
    longitud: float = Field(ge=-180, le=180)


class EntregaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    punto_encuentro_id: uuid.UUID | None = None
    punto_encuentro: PuntoEncuentroInlineInput | None = None
    inicio: datetime
    fin: datetime | None = None
    zona_horaria: str = Field(min_length=1)
    observacion: str | None = Field(default=None, min_length=1)


class AcuerdoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    acepta: bool


class RecepcionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    revision_id: uuid.UUID
    acuerdo_version: int = Field(ge=1)


def _maker_de_usuario(cx: Connection, usuario_id: uuid.UUID) -> Any | None:
    return cx.execute(select(makers).where(makers.c.usuario_id == usuario_id)).first()


def _exigir_participante_pedido(
    cx: Connection, pedido_row: Any, usuario_id: uuid.UUID
) -> tuple[str, Any]:
    mk = _maker_de_usuario(cx, usuario_id)
    if pedido_row.cliente_id == usuario_id:
        return "cliente", mk
    if mk is not None and pedido_row.maker_id == mk.id:
        return "maker", mk
    raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "No tenés acceso a este pedido.")


def _serializar_caso_resumen(c: Any) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "recurso_id": str(c.revision_id or c.pedido_id or c.solicitud_id or c.id),
        "estado": c.estado,
        "reportado_por": str(c.reportado_por) if c.reportado_por else None,
        "pedido_id": str(c.pedido_id) if c.pedido_id else None,
        "revision_id": str(c.revision_id) if c.revision_id else None,
        "tipo": c.tipo,
        "descripcion": c.descripcion,
        "resolucion": c.resolucion,
        "version": int(c.version),
        "creado_en": c.creado_en.isoformat(),
        "acciones_permitidas": [],
    }


def _serializar_pedido(
    cx: Connection,
    p: Any,
    *,
    incluir_detalle: bool = False,
    actor_usuario_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    cond = cx.execute(
        select(condiciones_pedido).where(condiciones_pedido.c.pedido_id == p.id)
    ).first()
    conv = cx.execute(select(conversaciones.c.id).where(conversaciones.c.pedido_id == p.id)).first()
    casos = cx.execute(
        select(casos_soporte)
        .where(casos_soporte.c.pedido_id == p.id)
        .order_by(casos_soporte.c.creado_en.desc())
    ).all()
    cond_dict: dict[str, Any] = {}
    if cond is not None:
        cond_dict = {
            "precio_pieza": formatear_importe(Decimal(str(cond.precio_pieza))),
            "moneda": cond.moneda,
            "total": formatear_importe(Decimal(str(cond.total_cliente_acordado))),
            "fijadas_en": cond.fijadas_en.isoformat(),
        }
        if cond.producto_id is not None:
            cond_dict["producto_id"] = str(cond.producto_id)
            cond_dict["producto_version_numero"] = int(cond.producto_version_numero or 1)
            cond_dict["cantidad_catalogo"] = int(cond.cantidad_catalogo or 1)
    res: dict[str, Any] = {
        "id": str(p.id),
        "version": int(p.version),
        "estado": p.estado,
        "cliente_id": str(p.cliente_id),
        "maker_id": str(p.maker_id),
        "conversacion_id": str(conv.id) if conv else None,
        "casos_seguimiento": [_serializar_caso_resumen(c) for c in casos],
        "condiciones": cond_dict,
    }
    if incluir_detalle:
        res["revision_actual_id"] = str(p.revision_actual_id) if p.revision_actual_id else None
        res["confirmado_en"] = p.confirmado_en.isoformat()
        res["cerrado_en"] = p.cerrado_en.isoformat() if p.cerrado_en else None
        if actor_usuario_id is not None:
            res["mi_rol_en_pedido"] = "cliente" if p.cliente_id == actor_usuario_id else "maker"
        if p.revision_actual_id is not None:
            rev_row = cx.execute(
                select(revisiones_resultado).where(
                    revisiones_resultado.c.id == p.revision_actual_id
                )
            ).first()
            if rev_row is not None:
                res["revision_actual"] = _serializar_revision(cx, rev_row)
        ent_row = cx.execute(select(entregas).where(entregas.c.pedido_id == p.id)).first()
        if ent_row is not None:
            pe_etiqueta: str | None = None
            if ent_row.punto_encuentro_id is not None:
                pe_etiqueta = cx.execute(
                    select(puntos_encuentro.c.etiqueta).where(
                        puntos_encuentro.c.id == ent_row.punto_encuentro_id
                    )
                ).scalar_one_or_none()
            ent_dict = _serializar_entrega(ent_row)
            ent_dict["reprogramaciones"] = _contar_reprogramaciones(cx, ent_row.id)
            if pe_etiqueta:
                ent_dict["punto_encuentro_etiqueta"] = str(pe_etiqueta)
            res["entrega_actual"] = ent_dict
        hist_rows = cx.execute(
            select(historial_pedidos)
            .where(historial_pedidos.c.pedido_id == p.id)
            .order_by(historial_pedidos.c.ocurrido_en.asc())
        ).all()
        res["historial"] = [
            {
                "id": str(h.id),
                "estado_anterior": h.estado_anterior,
                "estado_nuevo": h.estado_nuevo,
                "motivo": h.motivo,
                "ocurrido_en": h.ocurrido_en.isoformat(),
            }
            for h in hist_rows
        ]
    return res


def _serializar_revision(cx: Connection, rev: Any) -> dict[str, Any]:
    evs = (
        cx.execute(
            select(evidencias.c.archivo_id)
            .where(evidencias.c.revision_id == rev.id)
            .order_by(evidencias.c.orden)
        )
        .scalars()
        .all()
    )
    return {
        "id": str(rev.id),
        "pedido_id": str(rev.pedido_id),
        "version": int(rev.numero),
        "estado": rev.estado,
        "archivo_ids": [str(a) for a in evs],
        "acciones_permitidas": [],
    }


def _serializar_entrega(ent: Any) -> dict[str, Any]:
    return {
        "id": str(ent.id),
        "pedido_id": str(ent.pedido_id),
        "punto_encuentro_id": str(ent.punto_encuentro_id) if ent.punto_encuentro_id else None,
        "inicio": ent.fecha_hora_acordada.isoformat() if ent.fecha_hora_acordada else None,
        "version": int(ent.version),
        "estado": ent.estado,
        "acciones_permitidas": [],
    }


def _contar_reprogramaciones(cx: Connection, entrega_id: uuid.UUID) -> int:
    return int(
        cx.execute(
            select(func.count())
            .select_from(auditoria)
            .where(
                auditoria.c.entidad_tipo == "entrega",
                auditoria.c.entidad_id == entrega_id,
                auditoria.c.accion == "reprogramar_entrega",
            )
        ).scalar_one()
    )


def _programar_recordatorios_revision(
    cx: Connection,
    *,
    pedido_id: uuid.UUID,
    revision_id: uuid.UUID,
    cliente_id: uuid.UUID,
    presentada_en: datetime,
) -> None:
    for horas in (24, 48):
        tipo = f"revision.recordatorio_{horas}h"
        clave = f"rev-{revision_id}-rec-{horas}h"
        existente = cx.execute(
            select(trabajos.c.id).where(
                trabajos.c.tipo == tipo,
                trabajos.c.clave_deduplicacion == clave,
            )
        ).first()
        if existente is not None:
            continue
        cx.execute(
            insert(trabajos).values(
                id=uuid.uuid4(),
                evento_salida_id=None,
                tipo=tipo,
                clave_deduplicacion=clave,
                payload={
                    "pedido_id": str(pedido_id),
                    "revision_id": str(revision_id),
                    "destinatario_id": str(cliente_id),
                    "plazo_horas": horas,
                    "presentada_en": presentada_en.isoformat(),
                },
                estado="pendiente",
                intentos=0,
                proxima_ejecucion_en=presentada_en + timedelta(hours=horas),
                creado_en=presentada_en,
            )
        )


def crear_router_pedidos(
    *,
    motor: Engine,
    deps: DependenciasIdentidad,
    reloj: Reloj,
    codificador: CodificadorCursor,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    # --- F12: Solicitud detalle, cola maker, pedidos y transiciones ---

    @router.get("/solicitudes/{id}")
    def obtener_solicitud(
        id: uuid.UUID,
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            sol = cx.execute(select(solicitudes).where(solicitudes.c.id == id)).first()
            if sol is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La solicitud no existe.")
            if sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "No tenés acceso a esta solicitud.")
            ver = cx.execute(
                select(solicitud_versiones).where(
                    solicitud_versiones.c.solicitud_id == sol.id,
                    solicitud_versiones.c.numero == sol.version_actual,
                )
            ).first()
            ronda = cx.execute(
                select(rondas_busqueda)
                .where(rondas_busqueda.c.solicitud_id == sol.id)
                .order_by(rondas_busqueda.c.numero.desc())
                .limit(1)
            ).first()
            acciones_sol: list[str] = []
            if sol.estado == "enviada" and ronda is not None:
                from altoque.adaptadores.persistencia.tablas import invitaciones_maker

                invs_cnt = cx.execute(
                    select(func.count())
                    .select_from(invitaciones_maker)
                    .where(invitaciones_maker.c.ronda_id == ronda.id)
                ).scalar_one()
                if int(invs_cnt) == 0:
                    acciones_sol.append(VOLVER_A_BUSCAR)
            res: dict[str, Any] = {
                "id": str(sol.id),
                "cliente_id": str(sol.cliente_id),
                "archivo_id": str(ver.archivo_stl_id) if ver and ver.archivo_stl_id else None,
                "cantidad": int(ver.cantidad) if ver else 1,
                "estado": sol.estado,
                "version": int(sol.version_actual),
                "expira_en": sol.expira_en.isoformat() if sol.expira_en else None,
                "acciones_permitidas": acciones_sol,
            }
            if ronda is not None:
                res["ultima_ronda"] = {
                    "id": str(ronda.id),
                    "numero": int(ronda.numero),
                    "estado": ronda.estado,
                }
            return res

    @router.get("/makers/me/cola")
    def cola_maker(
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        with motor.connect() as cx:
            mk = _maker_de_usuario(cx, actor.cuenta.usuario_id)
            if mk is None:
                return {"items": [], "next_cursor": None}
            filas = cx.execute(
                select(pedidos)
                .where(
                    pedidos.c.maker_id == mk.id,
                    pedidos.c.estado.notin_(list(ESTADOS_TERMINALES)),
                )
                .order_by(pedidos.c.confirmado_en.desc())
            ).all()
            items = [_serializar_pedido(cx, p) for p in filas]
            return paginar_lista(
                codificador,
                items,
                limit=limit,
                cursor=cursor,
                ambito=f"cola:{actor.cuenta.usuario_id}",
            )

    @router.get("/pedidos")
    def listar_pedidos(
        rol: Annotated[str, Query(pattern="^(cliente|maker)$")],
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        corte = reloj.ahora() - timedelta(days=30 * MESES_HISTORIAL_PEDIDOS)
        with motor.connect() as cx:
            if rol == "cliente":
                cond = pedidos.c.cliente_id == actor.cuenta.usuario_id
            else:
                exigir_rol(actor, Rol.MAKER)
                mk = _maker_de_usuario(cx, actor.cuenta.usuario_id)
                if mk is None:
                    return {"items": [], "next_cursor": None}
                cond = pedidos.c.maker_id == mk.id
            filas = cx.execute(
                select(pedidos)
                .where(cond, pedidos.c.confirmado_en >= corte)
                .order_by(pedidos.c.confirmado_en.desc())
            ).all()
            items = [_serializar_pedido(cx, p) for p in filas]
            ambito = f"pedidos:{actor.cuenta.usuario_id}:{rol}"
            return paginar_lista(codificador, items, limit=limit, cursor=cursor, ambito=ambito)

    @router.get("/pedidos/{id}")
    def obtener_pedido(
        id: uuid.UUID,
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            p = cx.execute(select(pedidos).where(pedidos.c.id == id)).first()
            if p is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pedido no existe.")
            _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            return _serializar_pedido(
                cx, p, incluir_detalle=True, actor_usuario_id=actor.cuenta.usuario_id
            )

    @router.post("/pedidos/{id}/transiciones")
    def transicionar_pedido(
        id: uuid.UUID,
        datos: TransicionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        """C-06: opera aun con membresía vencida para pedidos ya confirmados."""
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "transicion_pedido", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            p = cx.execute(select(pedidos).where(pedidos.c.id == id).with_for_update()).first()
            if p is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pedido no existe.")
            rol_actor, _ = _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            if p.version != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El pedido cambió de versión.")
            permitidos = TRANSICIONES_PEDIDO.get(p.estado, set())
            if datos.estado_destino not in permitidos:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT,
                    f"No se puede pasar de {p.estado} a {datos.estado_destino}.",
                )
            if datos.estado_destino in {"en_produccion", "en_revision"} and rol_actor != "maker":
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "Solo el maker puede iniciar producción o revisión."
                )
            if datos.estado_destino == "completado":
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "El cierre se confirma desde /entregas/{id}/completar."
                )
            ahora = reloj.ahora()
            nueva_version = int(p.version) + 1
            valores_upd: dict[str, Any] = {"estado": datos.estado_destino, "version": nueva_version}
            if datos.estado_destino == "cancelado":
                valores_upd["cerrado_en"] = ahora
                cx.execute(
                    update(conversaciones)
                    .where(conversaciones.c.pedido_id == id)
                    .values(estado="solo_lectura")
                )
                cx.execute(
                    update(participantes_conversacion)
                    .where(
                        participantes_conversacion.c.conversacion_id.in_(
                            select(conversaciones.c.id).where(conversaciones.c.pedido_id == id)
                        )
                    )
                    .values(puede_enviar=False)
                )
            cx.execute(update(pedidos).where(pedidos.c.id == id).values(**valores_upd))
            cx.execute(
                insert(historial_pedidos).values(
                    id=uuid.uuid4(),
                    pedido_id=id,
                    actor_id=actor.cuenta.usuario_id,
                    origen_proceso="api",
                    estado_anterior=p.estado,
                    estado_nuevo=datos.estado_destino,
                    motivo=datos.observacion,
                    clave_operacion=clave,
                    ocurrido_en=ahora,
                )
            )
            if datos.estado_destino == "cancelado":
                registrar_evento(
                    cx,
                    Evento(
                        tipo="pedido.cancelado",
                        entidad_tipo="pedido",
                        entidad_id=id,
                        correlacion_id=request.state.request_id,
                        clave_evento=f"pedido-cancelado:{id}",
                        payload_minimo={
                            "pedido_id": str(id),
                            "cliente_id": str(p.cliente_id),
                            "maker_id": str(p.maker_id),
                            "origen": "participante",
                        },
                    ),
                    reloj,
                )
            p_act = cx.execute(select(pedidos).where(pedidos.c.id == id)).first()
            resp = _serializar_pedido(cx, p_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "transicion_pedido", clave, huella, 200, resp, reloj
            )
            return resp

    # --- F13: Conversaciones y mensajería ---

    @router.get("/conversaciones")
    def listar_conversaciones(
        rol: Annotated[str, Query(pattern="^(cliente|maker)$")],
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            filas = cx.execute(
                select(conversaciones)
                .join(
                    participantes_conversacion,
                    participantes_conversacion.c.conversacion_id == conversaciones.c.id,
                )
                .where(
                    participantes_conversacion.c.usuario_id == actor.cuenta.usuario_id,
                    participantes_conversacion.c.tipo_participacion == rol,
                    participantes_conversacion.c.activo.is_(True),
                )
                .order_by(conversaciones.c.creado_en.desc())
            ).all()
            items: list[dict[str, Any]] = []
            for conv in filas:
                ped_estado = cx.execute(
                    select(pedidos.c.estado).where(pedidos.c.id == conv.pedido_id)
                ).scalar_one_or_none()
                estado_conv = (
                    "solo_lectura"
                    if ped_estado in {"completado", "cancelado"}
                    else str(conv.estado)
                )
                parts = (
                    cx.execute(
                        select(participantes_conversacion.c.usuario_id).where(
                            participantes_conversacion.c.conversacion_id == conv.id
                        )
                    )
                    .scalars()
                    .all()
                )
                ult = cx.execute(
                    select(func.max(mensajes.c.enviado_en)).where(
                        mensajes.c.conversacion_id == conv.id
                    )
                ).scalar_one_or_none()
                orden_dt = ult or conv.creado_en
                items.append(
                    {
                        "id": str(conv.id),
                        "pedido_id": str(conv.pedido_id),
                        "estado": estado_conv,
                        "participantes": [str(u) for u in parts],
                        "ultimo_mensaje_en": ult.isoformat() if ult else None,
                        "acciones_permitidas": [],
                        "_orden": orden_dt,
                    }
                )
            items.sort(key=lambda x: x["_orden"], reverse=True)
            for item in items:
                item.pop("_orden", None)
            ambito = f"conversaciones:{actor.cuenta.usuario_id}:{rol}"
            return paginar_lista(codificador, items, limit=limit, cursor=cursor, ambito=ambito)

    @router.get("/pedidos/{id}/conversacion")
    def obtener_conversacion_pedido(
        id: uuid.UUID,
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            p = cx.execute(select(pedidos).where(pedidos.c.id == id)).first()
            if p is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pedido no existe.")
            _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            conv = cx.execute(
                select(conversaciones).where(conversaciones.c.pedido_id == id)
            ).first()
            if conv is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La conversación no existe.")
            parts = (
                cx.execute(
                    select(participantes_conversacion.c.usuario_id).where(
                        participantes_conversacion.c.conversacion_id == conv.id
                    )
                )
                .scalars()
                .all()
            )
            ult = cx.execute(
                select(func.max(mensajes.c.enviado_en)).where(mensajes.c.conversacion_id == conv.id)
            ).scalar_one_or_none()
            estado_conv = (
                "solo_lectura" if p.estado in {"completado", "cancelado"} else str(conv.estado)
            )
            return {
                "id": str(conv.id),
                "pedido_id": str(conv.pedido_id),
                "estado": estado_conv,
                "participantes": [str(u) for u in parts],
                "ultimo_mensaje_en": ult.isoformat() if ult else None,
                "acciones_permitidas": [],
            }

    @router.get("/conversaciones/{id}/mensajes")
    def listar_mensajes(
        id: uuid.UUID,
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            part = cx.execute(
                select(participantes_conversacion).where(
                    participantes_conversacion.c.conversacion_id == id,
                    participantes_conversacion.c.usuario_id == actor.cuenta.usuario_id,
                    participantes_conversacion.c.activo.is_(True),
                )
            ).first()
            if part is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "No tenés acceso a este chat.")
            filas = cx.execute(
                select(mensajes)
                .where(mensajes.c.conversacion_id == id)
                .order_by(mensajes.c.enviado_en.asc())
            ).all()
            items: list[dict[str, Any]] = []
            for m in filas:
                adj = (
                    cx.execute(
                        select(mensaje_archivos.c.archivo_id).where(
                            mensaje_archivos.c.mensaje_id == m.id
                        )
                    )
                    .scalars()
                    .all()
                )
                items.append(
                    {
                        "id": str(m.id),
                        "conversacion_id": str(m.conversacion_id),
                        "autor_id": str(m.remitente_id),
                        "texto": m.texto,
                        "archivo_ids": [str(a) for a in adj],
                        "creado_en": m.enviado_en.isoformat(),
                        "acciones_permitidas": [],
                    }
                )
            ambito = f"mensajes:{actor.cuenta.usuario_id}:{id}"
            return paginar_lista(codificador, items, limit=limit, cursor=cursor, ambito=ambito)

    @router.post("/conversaciones/{id}/mensajes")
    def enviar_mensaje(
        id: uuid.UUID,
        datos: MensajeInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        texto = (datos.texto or "").strip() if datos.texto is not None else None
        if not texto and not datos.archivo_ids:
            raise e.ErrorAplicacion(
                e.VALIDATION_FAILED, "El mensaje debe incluir texto o al menos un adjunto."
            )
        if len(set(datos.archivo_ids)) != len(datos.archivo_ids):
            raise e.ErrorAplicacion(e.VALIDATION_FAILED, "No repitas adjuntos en el mensaje.")
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "enviar_mensaje", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            conv = cx.execute(
                select(conversaciones).where(conversaciones.c.id == id).with_for_update()
            ).first()
            if conv is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La conversación no existe.")
            part = cx.execute(
                select(participantes_conversacion).where(
                    participantes_conversacion.c.conversacion_id == id,
                    participantes_conversacion.c.usuario_id == actor.cuenta.usuario_id,
                    participantes_conversacion.c.activo.is_(True),
                )
            ).first()
            if part is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "No tenés acceso a este chat.")
            p = cx.execute(select(pedidos).where(pedidos.c.id == conv.pedido_id)).first()
            if (
                conv.estado == "solo_lectura"
                or not part.puede_enviar
                or (p is not None and p.estado in ESTADOS_TERMINALES)
            ):
                raise e.ErrorAplicacion(
                    e.CHAT_READ_ONLY, "La conversación está en modo solo lectura."
                )
            for aid in datos.archivo_ids:
                a = cx.execute(
                    select(archivos.c.id).where(
                        archivos.c.id == aid,
                        archivos.c.propietario_id == actor.cuenta.usuario_id,
                        archivos.c.estado == "habilitado",
                    )
                ).first()
                if a is None:
                    raise e.ErrorAplicacion(e.VALIDATION_FAILED, "Adjunto inválido o inaccesible.")
            ahora = reloj.ahora()
            msg_id = uuid.uuid4()
            cx.execute(
                insert(mensajes).values(
                    id=msg_id,
                    conversacion_id=id,
                    remitente_id=actor.cuenta.usuario_id,
                    clave_cliente=clave,
                    texto=texto or None,
                    enviado_en=ahora,
                )
            )
            for aid in datos.archivo_ids:
                cx.execute(insert(mensaje_archivos).values(mensaje_id=msg_id, archivo_id=aid))
            resp = {
                "id": str(msg_id),
                "conversacion_id": str(id),
                "autor_id": str(actor.cuenta.usuario_id),
                "texto": texto or None,
                "archivo_ids": [str(a) for a in datos.archivo_ids],
                "creado_en": ahora.isoformat(),
                "acciones_permitidas": [],
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "enviar_mensaje", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    # --- F15 / F22: Evidencias, presentación, decisión y seguimiento 72h ---

    @router.post("/pedidos/{id}/evidencias")
    def subir_evidencias(
        id: uuid.UUID,
        datos: EvidenciaInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        if len(set(datos.archivo_ids)) != len(datos.archivo_ids):
            raise e.ErrorAplicacion(e.VALIDATION_FAILED, "No repitas imágenes de evidencia.")
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "subir_evidencias", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            p = cx.execute(select(pedidos).where(pedidos.c.id == id).with_for_update()).first()
            if p is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pedido no existe.")
            rol_actor, _ = _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            if rol_actor != "maker":
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "Solo el maker puede presentar evidencias."
                )
            if p.estado in ESTADOS_TERMINALES:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El pedido ya está cerrado.")
            if p.version != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El pedido cambió de versión.")
            for aid in datos.archivo_ids:
                a = cx.execute(
                    select(archivos.c.id).where(
                        archivos.c.id == aid,
                        archivos.c.propietario_id == actor.cuenta.usuario_id,
                        archivos.c.estado == "habilitado",
                    )
                ).first()
                if a is None:
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED, "Evidencia inválida o no habilitada."
                    )
            max_num = cx.execute(
                select(func.coalesce(func.max(revisiones_resultado.c.numero), 0)).where(
                    revisiones_resultado.c.pedido_id == id
                )
            ).scalar_one()
            ahora = reloj.ahora()
            rev_id = uuid.uuid4()
            cx.execute(
                insert(revisiones_resultado).values(
                    id=rev_id,
                    pedido_id=id,
                    numero=int(max_num) + 1,
                    presentada_por=actor.cuenta.usuario_id,
                    estado="borrador",
                    comentario_maker=datos.observacion,
                    presentada_en=None,
                    creado_en=ahora,
                )
            )
            for idx, aid in enumerate(datos.archivo_ids):
                cx.execute(
                    insert(evidencias).values(
                        id=uuid.uuid4(),
                        revision_id=rev_id,
                        archivo_id=aid,
                        descripcion=datos.observacion,
                        orden=idx,
                    )
                )
            rev = cx.execute(
                select(revisiones_resultado).where(revisiones_resultado.c.id == rev_id)
            ).first()
            resp = _serializar_revision(cx, rev)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "subir_evidencias", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/revisiones/{id}/presentar")
    def presentar_revision(
        id: uuid.UUID,
        datos: VersionInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "presentar_revision", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            rev_ref = cx.execute(
                select(revisiones_resultado.c.pedido_id).where(revisiones_resultado.c.id == id)
            ).first()
            if rev_ref is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La revisión no existe.")
            p = cx.execute(
                select(pedidos).where(pedidos.c.id == rev_ref.pedido_id).with_for_update()
            ).first()
            assert p is not None
            rol_actor, _ = _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            if rol_actor != "maker":
                raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "Solo el maker presenta la revisión.")
            rev = cx.execute(
                select(revisiones_resultado)
                .where(revisiones_resultado.c.id == id)
                .with_for_update()
            ).first()
            assert rev is not None
            if rev.numero != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La revisión cambió de versión.")
            if rev.estado != "borrador":
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La revisión ya fue presentada.")
            ahora = reloj.ahora()
            # Reemplazar cualquier revisión anterior aún pendiente.
            cx.execute(
                update(revisiones_resultado)
                .where(
                    revisiones_resultado.c.pedido_id == p.id,
                    revisiones_resultado.c.estado == "presentada",
                    revisiones_resultado.c.id != id,
                )
                .values(estado="reemplazada")
            )
            cx.execute(
                update(revisiones_resultado)
                .where(revisiones_resultado.c.id == id)
                .values(estado="presentada", presentada_en=ahora)
            )
            cx.execute(
                update(pedidos)
                .where(pedidos.c.id == p.id)
                .values(
                    estado="en_revision",
                    revision_actual_id=id,
                    version=int(p.version) + 1,
                )
            )
            _programar_recordatorios_revision(
                cx,
                pedido_id=p.id,
                revision_id=id,
                cliente_id=p.cliente_id,
                presentada_en=ahora,
            )
            rev_act = cx.execute(
                select(revisiones_resultado).where(revisiones_resultado.c.id == id)
            ).first()
            resp = _serializar_revision(cx, rev_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "presentar_revision", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/revisiones/{id}/decisiones")
    def decidir_revision(
        id: uuid.UUID,
        datos: RevisionDecisionInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        if datos.decision == "observada" and not datos.motivo:
            raise e.ErrorAplicacion(
                e.VALIDATION_FAILED, "Indicá un motivo cuando observás la revisión."
            )
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "decidir_revision", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            rev_ref = cx.execute(
                select(revisiones_resultado.c.pedido_id).where(revisiones_resultado.c.id == id)
            ).first()
            if rev_ref is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La revisión no existe.")
            p = cx.execute(
                select(pedidos).where(pedidos.c.id == rev_ref.pedido_id).with_for_update()
            ).first()
            assert p is not None
            rol_actor, _ = _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            if rol_actor != "cliente":
                raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "Solo el cliente decide la revisión.")
            rev = cx.execute(
                select(revisiones_resultado)
                .where(revisiones_resultado.c.id == id)
                .with_for_update()
            ).first()
            assert rev is not None
            if rev.numero != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La revisión cambió de versión.")
            if rev.estado != "presentada":
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La revisión no está pendiente.")
            ahora = reloj.ahora()
            cx.execute(
                insert(decisiones_revision).values(
                    id=uuid.uuid4(),
                    revision_id=id,
                    cliente_id=actor.cuenta.usuario_id,
                    decision=datos.decision,
                    observacion=datos.motivo,
                    clave_operacion=clave,
                    decidida_en=ahora,
                )
            )
            nuevo_estado_ped = (
                "aprobado_para_entrega" if datos.decision == "aprobada" else "en_produccion"
            )
            cx.execute(
                update(revisiones_resultado)
                .where(revisiones_resultado.c.id == id)
                .values(estado=datos.decision)
            )
            cx.execute(
                update(pedidos)
                .where(pedidos.c.id == p.id)
                .values(estado=nuevo_estado_ped, version=int(p.version) + 1)
            )
            cx.execute(
                insert(historial_pedidos).values(
                    id=uuid.uuid4(),
                    pedido_id=p.id,
                    actor_id=actor.cuenta.usuario_id,
                    origen_proceso="api",
                    estado_anterior=p.estado,
                    estado_nuevo=nuevo_estado_ped,
                    motivo=datos.motivo,
                    clave_operacion=clave,
                    ocurrido_en=ahora,
                )
            )
            rev_act = cx.execute(
                select(revisiones_resultado).where(revisiones_resultado.c.id == id)
            ).first()
            resp = _serializar_revision(cx, rev_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "decidir_revision", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/revisiones/{id}/seguimiento-soporte")
    def seguimiento_soporte_revision(
        id: uuid.UUID,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        """PD-07: seguimiento a >=72h desde presentación; 201 primera vez, 200 repetición."""
        validar_clave_idempotencia(idempotency_key)
        with motor.begin() as cx:
            rev_ref = cx.execute(
                select(revisiones_resultado.c.pedido_id).where(revisiones_resultado.c.id == id)
            ).first()
            if rev_ref is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La revisión no existe.")
            p = cx.execute(
                select(pedidos).where(pedidos.c.id == rev_ref.pedido_id).with_for_update()
            ).first()
            assert p is not None
            _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            rev = cx.execute(
                select(revisiones_resultado).where(revisiones_resultado.c.id == id)
            ).first()
            assert rev is not None
            existente = cx.execute(
                select(casos_soporte)
                .where(
                    casos_soporte.c.revision_id == id,
                    casos_soporte.c.tipo == "seguimiento_revision",
                )
                .order_by(casos_soporte.c.creado_en.desc())
            ).first()
            if existente is not None:
                if existente.estado == "reapertura_rechazada":
                    raise e.ErrorAplicacion(
                        e.REOPEN_REJECTED, "La reapertura fue rechazada por soporte."
                    )
                response.status_code = 200
                return _serializar_caso_resumen(existente)
            if rev.estado != "presentada" or rev.presentada_en is None:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La revisión no está pendiente.")
            ahora = reloj.ahora()
            if ahora < rev.presentada_en + timedelta(hours=HORAS_SEGUIMIENTO_SOPORTE):
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT,
                    f"El seguimiento requiere {HORAS_SEGUIMIENTO_SOPORTE} horas sin respuesta.",
                )
            caso_id = uuid.uuid4()
            cx.execute(
                insert(casos_soporte).values(
                    id=caso_id,
                    reportado_por=actor.cuenta.usuario_id,
                    pedido_id=p.id,
                    revision_id=id,
                    tipo="seguimiento_revision",
                    descripcion="Seguimiento por falta de respuesta tras 72 horas.",
                    estado="abierto",
                    version=1,
                    creado_en=ahora,
                )
            )
            caso = cx.execute(select(casos_soporte).where(casos_soporte.c.id == caso_id)).first()
            response.status_code = 201
            return _serializar_caso_resumen(caso)

    # --- F16 / F17: Entrega, acuerdo y confirmación de recepción ---

    @router.post("/pedidos/{id}/entrega")
    def proponer_entrega(
        id: uuid.UUID,
        datos: EntregaInput,
        request: Request,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "proponer_entrega", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            p = cx.execute(select(pedidos).where(pedidos.c.id == id).with_for_update()).first()
            if p is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El pedido no existe.")
            _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            if p.estado not in {"aprobado_para_entrega", "en_entrega"}:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "Se requiere revisión aprobada antes de coordinar entrega."
                )
            if p.version != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El pedido cambió de versión.")
            if datos.punto_encuentro_id is not None:
                pe_id = datos.punto_encuentro_id
                pe = cx.execute(
                    select(puntos_encuentro).where(puntos_encuentro.c.id == pe_id)
                ).first()
                if pe is None:
                    raise e.ErrorAplicacion(e.VALIDATION_FAILED, "Punto de encuentro inexistente.")
                ub = cx.execute(
                    select(ubicaciones).where(ubicaciones.c.id == pe.ubicacion_id)
                ).first()
                if (
                    ub is None
                    or ub.latitud is None
                    or ub.longitud is None
                    or not esta_en_caba(cx, float(ub.latitud), float(ub.longitud))
                ):
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED, "El punto de encuentro debe estar en CABA."
                    )
            elif datos.punto_encuentro is not None:
                ub_id = crear_ubicacion_caba(
                    cx,
                    propietario_id=actor.cuenta.usuario_id,
                    zona_publica=datos.punto_encuentro.zona_publica,
                    latitud=datos.punto_encuentro.latitud,
                    longitud=datos.punto_encuentro.longitud,
                    reloj=reloj,
                )
                pe_id = uuid.uuid4()
                cx.execute(
                    insert(puntos_encuentro).values(
                        id=pe_id,
                        ubicacion_id=ub_id,
                        creado_por=actor.cuenta.usuario_id,
                        etiqueta=datos.punto_encuentro.etiqueta.strip(),
                        indicaciones=datos.punto_encuentro.indicaciones,
                        activo=True,
                        creado_en=reloj.ahora(),
                    )
                )
            else:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "Indicá el lugar de encuentro dentro de CABA.",
                    (e.ErrorDeCampo("punto_encuentro", "Punto de encuentro requerido."),),
                )
            rev_ok = cx.execute(
                select(revisiones_resultado)
                .where(
                    revisiones_resultado.c.pedido_id == id,
                    revisiones_resultado.c.estado == "aprobada",
                )
                .order_by(revisiones_resultado.c.numero.desc())
                .limit(1)
            ).first()
            if rev_ok is None:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "No hay revisión aprobada.")
            ent = cx.execute(
                select(entregas).where(entregas.c.pedido_id == id).with_for_update()
            ).first()
            if ent is None:
                ent_id = uuid.uuid4()
                cx.execute(
                    insert(entregas).values(
                        id=ent_id,
                        pedido_id=id,
                        revision_aprobada_id=rev_ok.id,
                        punto_encuentro_id=pe_id,
                        estado="propuesta",
                        fecha_hora_acordada=datos.inicio,
                        version=1,
                        propuesta_por=actor.cuenta.usuario_id,
                        aceptada_por=None,
                    )
                )
                cx.execute(
                    update(pedidos)
                    .where(pedidos.c.id == id)
                    .values(estado="en_entrega", version=int(p.version) + 1)
                )
            else:
                if ent.estado == "completada":
                    raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La entrega ya se completó.")
                if (
                    ent.estado == "acordada"
                    and _contar_reprogramaciones(cx, ent.id) >= MAX_REPROGRAMACIONES_ENTREGA
                ):
                    raise e.ErrorAplicacion(
                        e.VERSION_CONFLICT,
                        "Se agotó el máximo de 2 reprogramaciones acordadas (PD-08).",
                    )
                ent_id = ent.id
                if ent.estado == "acordada":
                    registrar_auditoria(
                        cx,
                        reloj=reloj,
                        entidad_tipo="entrega",
                        entidad_id=ent_id,
                        accion="reprogramar_entrega",
                        resultado="ok",
                        correlacion_id=request.state.request_id,
                        actor_usuario_id=actor.cuenta.usuario_id,
                        origen_proceso="api",
                        motivo=datos.observacion,
                    )
                cx.execute(
                    update(entregas)
                    .where(entregas.c.id == ent_id)
                    .values(
                        punto_encuentro_id=pe_id,
                        fecha_hora_acordada=datos.inicio,
                        estado="propuesta",
                        version=int(ent.version) + 1,
                        propuesta_por=actor.cuenta.usuario_id,
                        aceptada_por=None,
                    )
                )
                cx.execute(
                    update(pedidos).where(pedidos.c.id == id).values(version=int(p.version) + 1)
                )
            ent_act = cx.execute(select(entregas).where(entregas.c.id == ent_id)).first()
            resp = _serializar_entrega(ent_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "proponer_entrega", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/entregas/{id}/acuerdo")
    def acordar_entrega(
        id: uuid.UUID,
        datos: AcuerdoInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        if not datos.acepta:
            raise e.ErrorAplicacion(e.VALIDATION_FAILED, "El acuerdo debe confirmar acepta=true.")
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "acordar_entrega", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            ref = cx.execute(select(entregas.c.pedido_id).where(entregas.c.id == id)).first()
            if ref is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La entrega no existe.")
            p = cx.execute(
                select(pedidos).where(pedidos.c.id == ref.pedido_id).with_for_update()
            ).first()
            assert p is not None
            _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            ent = cx.execute(select(entregas).where(entregas.c.id == id).with_for_update()).first()
            assert ent is not None
            if ent.version != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La entrega cambió de versión.")
            if ent.estado != "propuesta":
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "La entrega no tiene propuesta abierta."
                )
            if ent.propuesta_por == actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "La contraparte debe aceptar la propuesta."
                )
            ahora = reloj.ahora()
            cx.execute(
                update(entregas)
                .where(entregas.c.id == id)
                .values(
                    estado="acordada",
                    acordada_en=ahora,
                    aceptada_por=actor.cuenta.usuario_id,
                    version=int(ent.version) + 1,
                )
            )
            ent_act = cx.execute(select(entregas).where(entregas.c.id == id)).first()
            resp = _serializar_entrega(ent_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "acordar_entrega", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/entregas/{id}/completar")
    def completar_entrega(
        id: uuid.UUID,
        datos: RecepcionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "completar_entrega", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            ref = cx.execute(select(entregas.c.pedido_id).where(entregas.c.id == id)).first()
            if ref is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La entrega no existe.")
            p = cx.execute(
                select(pedidos).where(pedidos.c.id == ref.pedido_id).with_for_update()
            ).first()
            assert p is not None
            rol_actor, _ = _exigir_participante_pedido(cx, p, actor.cuenta.usuario_id)
            if rol_actor != "cliente":
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "Solo el cliente confirma la recepción."
                )
            ent = cx.execute(select(entregas).where(entregas.c.id == id).with_for_update()).first()
            assert ent is not None
            if ent.version != datos.version_esperada or ent.version != datos.acuerdo_version:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El acuerdo de entrega cambió.")
            if ent.estado != "acordada":
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La entrega no está acordada.")
            if ent.revision_aprobada_id != datos.revision_id:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "La revisión no coincide con la entrega."
                )
            ahora = reloj.ahora()
            cx.execute(
                insert(confirmaciones_entrega).values(
                    id=uuid.uuid4(),
                    entrega_id=id,
                    actor_id=actor.cuenta.usuario_id,
                    mecanismo="confirmacion_cliente",
                    verificacion_ref=None,
                    resultado="recibido",
                    clave_operacion=clave,
                    confirmada_en=ahora,
                )
            )
            cx.execute(
                update(entregas)
                .where(entregas.c.id == id)
                .values(
                    estado="completada",
                    completada_en=ahora,
                    clave_operacion_cierre=clave,
                    version=int(ent.version) + 1,
                )
            )
            cx.execute(
                update(pedidos)
                .where(pedidos.c.id == p.id)
                .values(estado="completado", cerrado_en=ahora, version=int(p.version) + 1)
            )
            cx.execute(
                insert(historial_pedidos).values(
                    id=uuid.uuid4(),
                    pedido_id=p.id,
                    actor_id=actor.cuenta.usuario_id,
                    origen_proceso="api",
                    estado_anterior=p.estado,
                    estado_nuevo="completado",
                    motivo="Recepción confirmada por cliente",
                    clave_operacion=clave,
                    ocurrido_en=ahora,
                )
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
            registrar_evento(
                cx,
                Evento(
                    tipo="pedido.completado",
                    entidad_tipo="pedido",
                    entidad_id=p.id,
                    correlacion_id=request.state.request_id,
                    clave_evento=f"pedido-completado:{p.id}",
                    payload_minimo={
                        "pedido_id": str(p.id),
                        "cliente_id": str(p.cliente_id),
                        "maker_id": str(p.maker_id),
                    },
                ),
                reloj,
            )
            ent_act = cx.execute(select(entregas).where(entregas.c.id == id)).first()
            resp = _serializar_entrega(ent_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "completar_entrega", clave, huella, 200, resp, reloj
            )
            return resp

    return router
