"""Rutinas periódicas de mantenimiento del worker (PD-05, PD-12, INT-03)."""

from datetime import datetime, timedelta

from sqlalchemy import Connection, select, update

from altoque.adaptadores.persistencia.auditoria import registrar_auditoria
from altoque.adaptadores.persistencia.tablas import archivos, pedidos, productos_maker, solicitudes
from altoque.aplicacion.puertos import PuertoAlmacenamiento, Reloj

DIAS_EXPIRACION_BORRADOR_PRODUCTO = 90


def limpiar_archivos_huerfanos(
    cx: Connection,
    almacenamiento: PuertoAlmacenamiento,
    reloj: Reloj,
    *,
    limite: int = 50,
) -> int:
    ahora: datetime = reloj.ahora()
    filas = cx.execute(
        select(archivos)
        .where(
            archivos.c.estado == "retiro_programado",
            archivos.c.retirar_despues_de <= ahora,
            archivos.c.retirado_en.is_(None),
        )
        .limit(limite)
        .with_for_update(skip_locked=True)
    ).all()
    retirados = 0
    for fila in filas:
        almacenamiento.eliminar(fila.storage_key)
        cx.execute(
            update(archivos)
            .where(archivos.c.id == fila.id)
            .values(estado="retirado", retirado_en=ahora, version=fila.version + 1)
        )
        registrar_auditoria(
            cx,
            reloj=reloj,
            entidad_tipo="archivo",
            entidad_id=fila.id,
            accion="retirar_archivo_huerfano",
            resultado="ok",
            correlacion_id=f"limpieza-{fila.id}",
            origen_proceso="worker",
            motivo="Plazo de limpieza de archivo huérfano cumplido (PD-12).",
        )
        retirados += 1
    return retirados


def expirar_solicitudes_vencidas(
    cx: Connection,
    ahora: datetime,
    *,
    limite: int = 100,
) -> int:
    sub_con_pedido = select(pedidos.c.solicitud_id).where(pedidos.c.solicitud_id.is_not(None))
    filas = cx.execute(
        select(solicitudes.c.id)
        .where(
            solicitudes.c.estado == "enviada",
            solicitudes.c.expira_en.is_not(None),
            solicitudes.c.expira_en <= ahora,
            solicitudes.c.id.not_in(sub_con_pedido),
        )
        .limit(limite)
        .with_for_update(skip_locked=True)
    ).all()
    for fila in filas:
        cx.execute(update(solicitudes).where(solicitudes.c.id == fila.id).values(estado="vencida"))
    return len(filas)


def retirar_borradores_productos_vencidos(
    cx: Connection,
    ahora: datetime,
    *,
    dias: int = DIAS_EXPIRACION_BORRADOR_PRODUCTO,
    limite: int = 100,
) -> int:
    corte = ahora - timedelta(days=dias)
    filas = cx.execute(
        select(productos_maker.c.id)
        .where(
            productos_maker.c.estado == "borrador",
            productos_maker.c.actualizado_en <= corte,
        )
        .limit(limite)
        .with_for_update(skip_locked=True)
    ).all()
    for fila in filas:
        cx.execute(
            update(productos_maker)
            .where(productos_maker.c.id == fila.id)
            .values(estado="retirado", actualizado_en=ahora)
        )
    return len(filas)
