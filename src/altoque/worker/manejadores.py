"""Manejadores del worker para avisos obligatorios/opcionales y recordatorios (F14)."""

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, select
from sqlalchemy.dialects.postgresql import insert

from altoque.adaptadores.correo.local import CorreoLocal
from altoque.adaptadores.persistencia.cola import Manejador
from altoque.adaptadores.persistencia.tablas import (
    envios_notificacion,
    eventos_salida,
    makers,
    notificaciones,
    preferencias_notificacion,
    revisiones_resultado,
    usuarios,
)
from altoque.adaptadores.reloj import RelojSistema
from altoque.aplicacion.puertos import PuertoAlmacenamiento
from altoque.worker.mantenimiento import limpiar_archivos_huerfanos

# Política de avisos según docs/specs/f14-notificaciones.md
POLITICA_AVISOS: dict[str, dict[str, tuple[bool, bool]]] = {
    # tipo: {canal: (activo_por_defecto, obligatorio)}
    "oferta_publicada": {"app": (True, False), "correo": (True, False)},
    "pedido_confirmado": {"app": (True, True), "correo": (True, False)},
    "pedido_cancelado_soporte": {"app": (True, True), "correo": (True, True)},
    "pedido_cancelado": {"app": (True, True), "correo": (True, False)},
    "pedido_completado": {"app": (True, True), "correo": (True, False)},
    "recordatorio_revision_24h": {"app": (True, True), "correo": (True, False)},
    "recordatorio_revision_48h": {"app": (True, True), "correo": (True, False)},
    "membresia_periodo_concedido": {"app": (True, True), "correo": (True, False)},
}


def canal_efectivo(cx: Connection, usuario_id: uuid.UUID, tipo_aviso: str, canal: str) -> bool:
    por_defecto, obligatorio = POLITICA_AVISOS.get(tipo_aviso, {}).get(canal, (True, False))
    if obligatorio:
        return True
    fila = cx.execute(
        select(preferencias_notificacion.c.activo).where(
            preferencias_notificacion.c.usuario_id == usuario_id,
            preferencias_notificacion.c.tipo_aviso == tipo_aviso,
            preferencias_notificacion.c.canal == canal,
        )
    ).first()
    return bool(fila.activo) if fila is not None else por_defecto


def _asegurar_evento(
    cx: Connection, *, clave: str, tipo: str, entidad_tipo: str, entidad_id: uuid.UUID
) -> uuid.UUID:
    ev = cx.execute(
        select(eventos_salida.c.id).where(eventos_salida.c.clave_evento == clave)
    ).first()
    if ev is not None:
        return uuid.UUID(str(ev.id))
    ev_id = uuid.uuid4()
    cx.execute(
        insert(eventos_salida)
        .values(
            id=ev_id,
            tipo=tipo,
            version_contrato=1,
            entidad_tipo=entidad_tipo,
            entidad_id=entidad_id,
            correlacion_id=clave,
            clave_evento=clave,
            payload_minimo={"entidad_id": str(entidad_id)},
            ocurrido_en=datetime.now(UTC),
            estado_publicacion="completado",
        )
        .on_conflict_do_nothing(index_elements=["clave_evento"])
    )
    return uuid.UUID(
        str(
            cx.execute(
                select(eventos_salida.c.id).where(eventos_salida.c.clave_evento == clave)
            ).scalar_one()
        )
    )


def _registrar_aviso(
    cx: Connection,
    correo: CorreoLocal,
    *,
    evento_id: uuid.UUID,
    destinatario_id: uuid.UUID,
    tipo_aviso: str,
    titulo: str,
    texto: str,
    recurso_tipo: str,
    recurso_id: uuid.UUID,
) -> None:
    app_on = canal_efectivo(cx, destinatario_id, tipo_aviso, "app")
    correo_on = canal_efectivo(cx, destinatario_id, tipo_aviso, "correo")
    ahora = datetime.now(UTC)
    nid = uuid.uuid4()
    cx.execute(
        insert(notificaciones)
        .values(
            id=nid,
            evento_salida_id=evento_id,
            destinatario_id=destinatario_id,
            tipo_aviso=tipo_aviso,
            titulo=titulo,
            texto=texto,
            recurso_tipo=recurso_tipo,
            recurso_id=recurso_id,
            visible_en_app=app_on,
            leida_en=None,
            creado_en=ahora,
        )
        .on_conflict_do_nothing(
            index_elements=["evento_salida_id", "destinatario_id", "tipo_aviso"]
        )
    )
    notif_id = cx.execute(
        select(notificaciones.c.id).where(
            notificaciones.c.evento_salida_id == evento_id,
            notificaciones.c.destinatario_id == destinatario_id,
            notificaciones.c.tipo_aviso == tipo_aviso,
        )
    ).scalar_one()
    if not correo_on:
        return
    u = cx.execute(select(usuarios.c.email).where(usuarios.c.id == destinatario_id)).first()
    destino = str(u.email) if u else f"{destinatario_id}@altoque.local"
    env_prev = cx.execute(
        select(envios_notificacion.c.id).where(
            envios_notificacion.c.notificacion_id == notif_id,
            envios_notificacion.c.canal == "correo",
            envios_notificacion.c.destino_ref == destino,
        )
    ).first()
    if env_prev is not None:
        return
    res = correo.enviar(
        destino=destino,
        asunto=titulo,
        cuerpo=texto,
        clave_idempotencia=f"env:{notif_id}:correo",
    )
    cx.execute(
        insert(envios_notificacion)
        .values(
            id=uuid.uuid4(),
            notificacion_id=notif_id,
            canal="correo",
            destino_ref=destino,
            proveedor=res.proveedor,
            plantilla_version="1.0",
            referencia_externa=res.referencia_externa,
            estado="aceptado",
            intentos=1,
            aceptado_en=ahora,
        )
        .on_conflict_do_nothing(index_elements=["notificacion_id", "canal", "destino_ref"])
    )


def construir_manejadores(
    correo: CorreoLocal | None = None,
    almacenamiento: PuertoAlmacenamiento | None = None,
) -> dict[str, Manejador]:
    cliente_correo = correo or CorreoLocal()

    def _usuario_maker(cx: Connection, maker_id_str: str | None) -> uuid.UUID | None:
        if not maker_id_str:
            return None
        row = cx.execute(
            select(makers.c.usuario_id).where(makers.c.id == uuid.UUID(maker_id_str))
        ).first()
        return uuid.UUID(str(row.usuario_id)) if row else None

    def manejar_pedido_confirmado(cx: Connection, payload: Mapping[str, Any]) -> None:
        ped_id = uuid.UUID(str(payload["pedido_id"]))
        ev_id = _asegurar_evento(
            cx,
            clave=f"pedido-confirmado:{ped_id}",
            tipo="pedido.confirmado",
            entidad_tipo="pedido",
            entidad_id=ped_id,
        )
        cli = uuid.UUID(str(payload["cliente_id"]))
        mk_u = (
            uuid.UUID(str(payload["maker_usuario_id"]))
            if payload.get("maker_usuario_id")
            else _usuario_maker(cx, payload.get("maker_id"))
        )
        for dest in [d for d in (cli, mk_u) if d is not None]:
            _registrar_aviso(
                cx,
                cliente_correo,
                evento_id=ev_id,
                destinatario_id=dest,
                tipo_aviso="pedido_confirmado",
                titulo="Pedido confirmado",
                texto=f"Se confirmó el pedido {str(ped_id)[:8]}.",
                recurso_tipo="pedido",
                recurso_id=ped_id,
            )

    def manejar_pedido_cancelado(cx: Connection, payload: Mapping[str, Any]) -> None:
        ped_id = uuid.UUID(str(payload["pedido_id"]))
        origen = str(payload.get("origen", "participante"))
        tipo_aviso = "pedido_cancelado_soporte" if origen == "soporte" else "pedido_cancelado"
        ev_id = _asegurar_evento(
            cx,
            clave=f"pedido-cancelado:{ped_id}",
            tipo="pedido.cancelado",
            entidad_tipo="pedido",
            entidad_id=ped_id,
        )
        cli = uuid.UUID(str(payload["cliente_id"]))
        mk_u = _usuario_maker(cx, payload.get("maker_id"))
        for dest in [d for d in (cli, mk_u) if d is not None]:
            _registrar_aviso(
                cx,
                cliente_correo,
                evento_id=ev_id,
                destinatario_id=dest,
                tipo_aviso=tipo_aviso,
                titulo="Pedido cancelado",
                texto=f"El pedido {str(ped_id)[:8]} fue cancelado ({origen}).",
                recurso_tipo="pedido",
                recurso_id=ped_id,
            )

    def manejar_pedido_completado(cx: Connection, payload: Mapping[str, Any]) -> None:
        ped_id = uuid.UUID(str(payload["pedido_id"]))
        ev_id = _asegurar_evento(
            cx,
            clave=f"pedido-completado:{ped_id}",
            tipo="pedido.completado",
            entidad_tipo="pedido",
            entidad_id=ped_id,
        )
        cli = uuid.UUID(str(payload["cliente_id"]))
        mk_u = _usuario_maker(cx, payload.get("maker_id"))
        for dest in [d for d in (cli, mk_u) if d is not None]:
            _registrar_aviso(
                cx,
                cliente_correo,
                evento_id=ev_id,
                destinatario_id=dest,
                tipo_aviso="pedido_completado",
                titulo="Pedido completado",
                texto=f"Ya podés valorar el pedido {str(ped_id)[:8]}.",
                recurso_tipo="pedido",
                recurso_id=ped_id,
            )

    def manejar_oferta_publicada(cx: Connection, payload: Mapping[str, Any]) -> None:
        of_id = uuid.UUID(str(payload["oferta_id"]))
        if not payload.get("cliente_id"):
            return
        cli = uuid.UUID(str(payload["cliente_id"]))
        ev_id = _asegurar_evento(
            cx,
            clave=f"oferta-publicada:{of_id}:{payload.get('version', 1)}",
            tipo="oferta.publicada",
            entidad_tipo="oferta",
            entidad_id=of_id,
        )
        _registrar_aviso(
            cx,
            cliente_correo,
            evento_id=ev_id,
            destinatario_id=cli,
            tipo_aviso="oferta_publicada",
            titulo="Nueva oferta recibida",
            texto="Tenés una oferta disponible para revisar.",
            recurso_tipo="oferta",
            recurso_id=of_id,
        )

    def manejar_membresia(cx: Connection, payload: Mapping[str, Any]) -> None:
        per_id = uuid.UUID(str(payload.get("periodo_id", payload.get("membresia_id"))))
        mk_u = _usuario_maker(cx, payload.get("maker_id"))
        if mk_u is None:
            return
        ev_id = _asegurar_evento(
            cx,
            clave=f"membresia-periodo:{per_id}",
            tipo="membresia.periodo_concedido",
            entidad_tipo="membresia",
            entidad_id=per_id,
        )
        _registrar_aviso(
            cx,
            cliente_correo,
            evento_id=ev_id,
            destinatario_id=mk_u,
            tipo_aviso="membresia_periodo_concedido",
            titulo="Membresía actualizada",
            texto="Se registró un nuevo período de membresía.",
            recurso_tipo="membresia",
            recurso_id=per_id,
        )

    def _crear_recordatorio(horas: int) -> Manejador:
        def _manejar(cx: Connection, payload: Mapping[str, Any]) -> None:
            rev_id = uuid.UUID(str(payload["revision_id"]))
            # RF-07.4: comprobar estado actual antes de emitir aviso/correo; jamás aprobar.
            rev = cx.execute(
                select(revisiones_resultado.c.estado).where(revisiones_resultado.c.id == rev_id)
            ).first()
            if rev is None or rev.estado != "presentada":
                return
            ped_id = uuid.UUID(str(payload["pedido_id"]))
            cli = uuid.UUID(str(payload["destinatario_id"]))
            tipo_aviso = f"recordatorio_revision_{horas}h"
            ev_id = _asegurar_evento(
                cx,
                clave=f"rev-{rev_id}-rec-{horas}h",
                tipo=f"revision.recordatorio_{horas}h",
                entidad_tipo="revision",
                entidad_id=rev_id,
            )
            _registrar_aviso(
                cx,
                cliente_correo,
                evento_id=ev_id,
                destinatario_id=cli,
                tipo_aviso=tipo_aviso,
                titulo=f"Recordatorio de revisión ({horas} h)",
                texto=(
                    f"Tenés una revisión pendiente en el pedido {str(ped_id)[:8]}. "
                    "La falta de respuesta no aprueba automáticamente."
                ),
                recurso_tipo="pedido",
                recurso_id=ped_id,
            )

        return _manejar

    manejadores: dict[str, Manejador] = {
        "pedido.confirmado": manejar_pedido_confirmado,
        "pedido.cancelado": manejar_pedido_cancelado,
        "pedido.completado": manejar_pedido_completado,
        "oferta.publicada": manejar_oferta_publicada,
        "membresia.periodo_concedido": manejar_membresia,
        "revision.recordatorio_24h": _crear_recordatorio(24),
        "revision.recordatorio_48h": _crear_recordatorio(48),
    }
    if almacenamiento is not None:

        def manejar_limpiar_huerfanos(cx: Connection, _payload: Mapping[str, Any]) -> None:
            limpiar_archivos_huerfanos(cx, almacenamiento, RelojSistema())

        manejadores["archivos.limpiar_huerfanos"] = manejar_limpiar_huerfanos
    return manejadores
