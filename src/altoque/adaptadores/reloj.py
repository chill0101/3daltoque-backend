from datetime import UTC, datetime, timedelta


class RelojSistema:
    def ahora(self) -> datetime:
        return datetime.now(UTC)


class RelojAjustable:
    """Reloj controlable exclusivamente para entornos `local` y `prueba` (C-12)."""

    def __init__(self, inicial: datetime | None = None) -> None:
        self._fijo: datetime | None = inicial
        self._desplazamiento = timedelta(0)

    def ahora(self) -> datetime:
        if self._fijo is not None:
            return self._fijo + self._desplazamiento
        return datetime.now(UTC) + self._desplazamiento

    def fijar(self, instante: datetime) -> None:
        if instante.tzinfo is None:
            raise ValueError("El instante debe incluir zona horaria UTC.")
        self._fijo = instante.astimezone(UTC)
        self._desplazamiento = timedelta(0)

    def avanzar(self, delta: timedelta) -> None:
        self._desplazamiento += delta

    def reiniciar(self) -> None:
        self._fijo = None
        self._desplazamiento = timedelta(0)

