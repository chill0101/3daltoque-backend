"""Almacenamiento privado local con URLs firmadas HMAC de 300 s (F23, PD-12)."""

import hashlib
import hmac
import os
from datetime import datetime, timedelta
from pathlib import Path

from altoque.dominio.archivos import VIGENCIA_URL_SEGUNDOS


class AlmacenamientoLocal:
    def __init__(self, directorio: Path, secreto: bytes, url_base: str = "") -> None:
        self._dir = directorio
        self._dir.mkdir(parents=True, exist_ok=True)
        self._secreto = secreto
        self._url_base = url_base.rstrip("/")

    @property
    def proveedor(self) -> str:
        return "local"

    def disponible(self) -> bool:
        return self._dir.exists()

    def _ruta_objeto(self, storage_key: str) -> Path:
        # Solo aceptamos keys opacas sin separadores ni traversal.
        nombre = storage_key.replace("/", "_").replace("\\", "_").replace("..", "_")
        return self._dir / nombre

    def _firmar(self, metodo: str, storage_key: str, exp_ts: int) -> str:
        mensaje = f"{metodo}:{storage_key}:{exp_ts}".encode()
        return hmac.new(self._secreto, mensaje, hashlib.sha256).hexdigest()

    def autorizar_url(
        self, metodo: str, storage_key: str, ahora: datetime, segundos: int = VIGENCIA_URL_SEGUNDOS
    ) -> tuple[str, datetime]:
        expira = ahora + timedelta(seconds=segundos)
        exp_ts = int(expira.timestamp())
        sig = self._firmar(metodo.upper(), storage_key, exp_ts)
        base = self._url_base or "http://127.0.0.1:8000"
        return f"{base}/__storage/{storage_key}?exp={exp_ts}&sig={sig}", expira

    def verificar_firma(
        self, metodo: str, storage_key: str, exp_ts: int, sig: str, ahora: datetime
    ) -> bool:
        if int(ahora.timestamp()) > exp_ts:
            return False
        esperada = self._firmar(metodo.upper(), storage_key, exp_ts)
        return hmac.compare_digest(esperada, sig)

    def guardar(self, storage_key: str, contenido: bytes) -> tuple[int, str]:
        ruta = self._ruta_objeto(storage_key)
        ruta.write_bytes(contenido)
        return len(contenido), hashlib.sha256(contenido).hexdigest()

    def leer(self, storage_key: str) -> bytes | None:
        ruta = self._ruta_objeto(storage_key)
        if not ruta.exists():
            return None
        return ruta.read_bytes()

    def eliminar(self, storage_key: str) -> bool:
        ruta = self._ruta_objeto(storage_key)
        if ruta.exists():
            os.remove(ruta)
            return True
        return False
