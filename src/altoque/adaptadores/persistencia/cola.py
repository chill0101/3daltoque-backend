"""Outbox y cola de trabajos.

El efecto de un manejador sobre la base y el cierre del trabajo se confirman en la
misma transacción. Un manejador con efectos externos (por ejemplo, un correo) debe
usar además la clave de idempotencia del proveedor.
"""

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, Engine, and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from altoque.adaptadores.persistencia.tablas import eventos_salida, trabajos
from altoque.aplicacion.puertos import Reloj

logger = logging.getLogger("altoque.worker")

Manejador = Callable[[Connection, Mapping[str, Any]], None]


@dataclass(frozen=True)
class Evento:
    tipo: str
    entidad_tipo: str
    entidad_id: uuid.UUID
    correlacion_id: str
    clave_evento: str
    payload_minimo: Mapping[str, Any]
    version_contrato: int = 1
    version_entidad: str | None = None


def registrar_evento(conexion: Connection, evento: Evento, reloj: Reloj) -> bool:
    """Se llama dentro de la transacción del hecho de negocio.

    Devuelve False si la clave del evento ya estaba registrada.
    """
    sentencia = (
        insert(eventos_salida)
        .values(
            id=uuid.uuid4(),
            tipo=evento.tipo,
            version_contrato=evento.version_contrato,
            entidad_tipo=evento.entidad_tipo,
            entidad_id=evento.entidad_id,
            version_entidad=evento.version_entidad,
            correlacion_id=evento.correlacion_id,
            clave_evento=evento.clave_evento,
            payload_minimo=dict(evento.payload_minimo),
            ocurrido_en=reloj.ahora(),
            estado_publicacion="pendiente",
        )
        .on_conflict_do_nothing(index_elements=["clave_evento"])
        .returning(eventos_salida.c.id)
    )
    nuevo = conexion.execute(sentencia).first() is not None
    if not nuevo:
        logger.info("evento duplicado", extra={"request_id": evento.correlacion_id})
    return nuevo


class Cola:
    def __init__(
        self,
        motor: Engine,
        reloj: Reloj,
        manejadores: Mapping[str, Manejador],
        *,
        identidad: str,
        max_intentos: int,
        reserva: timedelta,
        espera: timedelta,
    ) -> None:
        self._motor = motor
        self._reloj = reloj
        self._manejadores = manejadores
        self._identidad = identidad
        self._max_intentos = max_intentos
        self._reserva = reserva
        self._espera = espera

    def publicar_pendientes(self, lote: int = 50) -> int:
        """Convierte eventos pendientes en trabajos de los tipos con manejador."""
        if not self._manejadores:
            return 0
        with self._motor.begin() as conexion:
            filas = conexion.execute(
                select(eventos_salida)
                .where(
                    eventos_salida.c.estado_publicacion == "pendiente",
                    eventos_salida.c.tipo.in_(list(self._manejadores)),
                )
                .order_by(eventos_salida.c.ocurrido_en, eventos_salida.c.id)
                .limit(lote)
                .with_for_update(skip_locked=True)
            ).all()
            ahora = self._reloj.ahora()
            for fila in filas:
                conexion.execute(
                    insert(trabajos)
                    .values(
                        id=uuid.uuid4(),
                        evento_salida_id=fila.id,
                        tipo=fila.tipo,
                        clave_deduplicacion=fila.clave_evento,
                        payload=fila.payload_minimo,
                        estado="pendiente",
                        intentos=0,
                        proxima_ejecucion_en=ahora,
                        creado_en=ahora,
                    )
                    .on_conflict_do_nothing(index_elements=["tipo", "clave_deduplicacion"])
                )
                conexion.execute(
                    update(eventos_salida)
                    .where(eventos_salida.c.id == fila.id)
                    .values(estado_publicacion="completado")
                )
            return len(filas)

    def reservar(self) -> uuid.UUID | None:
        """Toma un trabajo disponible o uno cuya reserva venció."""
        if not self._manejadores:
            return None
        ahora = self._reloj.ahora()
        with self._motor.begin() as conexion:
            for _ in range(50):
                fila = conexion.execute(
                    select(trabajos.c.id, trabajos.c.intentos)
                    .where(
                        trabajos.c.tipo.in_(list(self._manejadores)),
                        or_(
                            and_(
                                trabajos.c.estado == "pendiente",
                                trabajos.c.proxima_ejecucion_en <= ahora,
                            ),
                            and_(
                                trabajos.c.estado == "en_proceso",
                                trabajos.c.reservado_hasta <= ahora,
                            ),
                        ),
                    )
                    .order_by(trabajos.c.proxima_ejecucion_en, trabajos.c.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                ).first()
                if fila is None:
                    return None
                if fila.intentos >= self._max_intentos:
                    # Reservas abandonadas repetidas: se cierra como fallido.
                    conexion.execute(
                        update(trabajos)
                        .where(trabajos.c.id == fila.id)
                        .values(
                            estado="fallido",
                            reservado_por=None,
                            reservado_hasta=None,
                            ultimo_error="reserva_vencida",
                        )
                    )
                    continue
                conexion.execute(
                    update(trabajos)
                    .where(trabajos.c.id == fila.id)
                    .values(
                        estado="en_proceso",
                        intentos=fila.intentos + 1,
                        reservado_por=self._identidad,
                        reservado_hasta=ahora + self._reserva,
                    )
                )
                return uuid.UUID(str(fila.id))
            return None

    def ejecutar(self, trabajo_id: uuid.UUID) -> bool:
        """Ejecuta un trabajo reservado. Devuelve True si produjo el efecto."""
        propio = and_(
            trabajos.c.id == trabajo_id,
            trabajos.c.estado == "en_proceso",
            trabajos.c.reservado_por == self._identidad,
        )
        try:
            with self._motor.begin() as conexion:
                fila = conexion.execute(select(trabajos).where(propio).with_for_update()).first()
                if fila is None:
                    return False  # Otro proceso tomó la reserva o ya terminó.
                self._manejadores[fila.tipo](conexion, fila.payload)
                conexion.execute(
                    update(trabajos)
                    .where(trabajos.c.id == trabajo_id)
                    .values(
                        estado="completado",
                        reservado_por=None,
                        reservado_hasta=None,
                        ultimo_error=None,
                    )
                )
            return True
        except Exception as error:
            logger.exception("trabajo fallido", extra={"trabajo_id": str(trabajo_id)})
            self._anotar_fallo(trabajo_id, type(error).__name__)
            return False

    def _anotar_fallo(self, trabajo_id: uuid.UUID, causa: str) -> None:
        with self._motor.begin() as conexion:
            intentos = conexion.execute(
                select(trabajos.c.intentos)
                .where(trabajos.c.id == trabajo_id, trabajos.c.reservado_por == self._identidad)
                .with_for_update()
            ).scalar_one_or_none()
            if intentos is None:
                return
            conexion.execute(
                update(trabajos)
                .where(trabajos.c.id == trabajo_id)
                .values(
                    estado="fallido" if intentos >= self._max_intentos else "pendiente",
                    proxima_ejecucion_en=self._reloj.ahora() + self._espera * intentos,
                    reservado_por=None,
                    reservado_hasta=None,
                    ultimo_error=causa,
                )
            )

    def procesar_uno(self) -> bool:
        self.publicar_pendientes()
        trabajo_id = self.reservar()
        if trabajo_id is None:
            return False
        self.ejecutar(trabajo_id)
        return True
