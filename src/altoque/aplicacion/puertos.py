from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol


class Reloj(Protocol):
    def ahora(self) -> datetime:
        """Instante actual con zona horaria UTC."""
        ...


class PuertoAlmacenamiento(Protocol):
    @property
    def proveedor(self) -> str: ...

    def autorizar_url(
        self, metodo: str, storage_key: str, ahora: datetime, segundos: int = 300
    ) -> tuple[str, datetime]: ...

    def guardar(self, storage_key: str, contenido: bytes) -> tuple[int, str]: ...

    def leer(self, storage_key: str) -> bytes | None: ...

    def eliminar(self, storage_key: str) -> bool: ...

    def disponible(self) -> bool: ...


@dataclass(frozen=True)
class CheckoutPreparado:
    referencia_checkout: str
    checkout_url: str


@dataclass(frozen=True)
class PagoVerificado:
    aprobado: bool
    estado: str
    referencia_negocio: str | None
    importe: Decimal | None
    moneda: str | None
    pago_externo_id: str


class ProveedorPagos(Protocol):
    def crear_checkout(
        self,
        *,
        compra_id: str,
        titulo: str,
        importe: Decimal,
        moneda: str,
        canal: str,
    ) -> CheckoutPreparado: ...

    def consultar_pago(self, recurso_id: str) -> PagoVerificado: ...

    def devolver_pago(self, recurso_id: str) -> dict[str, object]: ...

    def verificar_firma_webhook(
        self,
        cuerpo: bytes,
        x_signature: str | None,
        x_request_id: str | None = None,
        data_id: str | None = None,
    ) -> bool: ...


class ProveedorCorreo(Protocol):
    def enviar(
        self, *, destino: str, asunto: str, cuerpo: str, clave_idempotencia: str
    ) -> object: ...
