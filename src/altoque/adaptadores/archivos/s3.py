"""Almacenamiento privado compatible con S3 (MinIO / R2 / AWS S3) con SigV4 (INT-03)."""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode, urlsplit

import httpx

from altoque.dominio.archivos import VIGENCIA_URL_SEGUNDOS


def _hmac_sha256(clave: bytes, mensaje: str) -> bytes:
    return hmac.new(clave, mensaje.encode("utf-8"), hashlib.sha256).digest()


def _clave_firma(secreto: str, fecha_corta: str, region: str, servicio: str = "s3") -> bytes:
    k_fecha = _hmac_sha256(f"AWS4{secreto}".encode(), fecha_corta)
    k_region = _hmac_sha256(k_fecha, region)
    k_servicio = _hmac_sha256(k_region, servicio)
    return _hmac_sha256(k_servicio, "aws4_request")


def _host_header(url_base: str) -> str:
    partes = urlsplit(url_base)
    host = partes.hostname or "127.0.0.1"
    puerto = partes.port
    if puerto is None:
        return host
    if (partes.scheme == "http" and puerto == 80) or (partes.scheme == "https" and puerto == 443):
        return host
    return f"{host}:{puerto}"


class AlmacenamientoS3:
    """Adaptador S3 path-style sin dependencias pesadas (usa stdlib + httpx)."""

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        public_endpoint: str | None = None,
        client: httpx.Client | None = None,
        timeout_segundos: float = 10.0,
    ) -> None:
        self._endpoint = endpoint.rstrip("/")
        self._public_endpoint = (public_endpoint or endpoint).rstrip("/")
        self._bucket = bucket.strip("/")
        self._access_key = access_key
        self._secret_key = secret_key
        self._region = region
        self._timeout = timeout_segundos
        self._client = client or httpx.Client(timeout=timeout_segundos)

    @property
    def proveedor(self) -> str:
        return "s3"

    def _ruta_objeto(self, storage_key: str | None) -> str:
        bucket_enc = quote(self._bucket, safe="")
        if storage_key is None:
            return f"/{bucket_enc}"
        limpio = storage_key.replace("\\", "/").lstrip("/")
        if ".." in limpio.split("/"):
            raise ValueError("storage_key inválido")
        key_enc = quote(limpio, safe="/-_.~")
        return f"/{bucket_enc}/{key_enc}"

    def _headers_sigv4(
        self, metodo: str, uri: str, payload: bytes, ahora: datetime | None = None
    ) -> dict[str, str]:
        instante = (ahora or datetime.now(UTC)).astimezone(UTC)
        amz_date = instante.strftime("%Y%m%dT%H%M%SZ")
        fecha_corta = instante.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(payload).hexdigest()
        host = _host_header(self._endpoint)

        canonical_headers = (
            f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
        )
        signed_headers = "host;x-amz-content-sha256;x-amz-date"
        canonical_request = "\n".join(
            [metodo.upper(), uri, "", canonical_headers, signed_headers, payload_hash]
        )
        scope = f"{fecha_corta}/{self._region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signing_key = _clave_firma(self._secret_key, fecha_corta, self._region)
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        auth = (
            f"AWS4-HMAC-SHA256 Credential={self._access_key}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        return {
            "Host": host,
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
            "Authorization": auth,
        }

    def autorizar_url(
        self,
        metodo: str,
        storage_key: str,
        ahora: datetime,
        segundos: int = VIGENCIA_URL_SEGUNDOS,
    ) -> tuple[str, datetime]:
        instante = ahora.astimezone(UTC)
        expira = instante + timedelta(seconds=segundos)
        amz_date = instante.strftime("%Y%m%dT%H%M%SZ")
        fecha_corta = instante.strftime("%Y%m%d")
        scope = f"{fecha_corta}/{self._region}/s3/aws4_request"
        uri = self._ruta_objeto(storage_key)
        host = _host_header(self._public_endpoint)

        # Solo firmamos `host` para permitir que el navegador envíe Content-Type en PUT.
        params = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self._access_key}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(int(segundos)),
            "X-Amz-SignedHeaders": "host",
        }
        canonical_query = urlencode(sorted(params.items()), quote_via=quote)
        canonical_headers = f"host:{host}\n"
        canonical_request = "\n".join(
            [metodo.upper(), uri, canonical_query, canonical_headers, "host", "UNSIGNED-PAYLOAD"]
        )
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signing_key = _clave_firma(self._secret_key, fecha_corta, self._region)
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        url = f"{self._public_endpoint}{uri}?{canonical_query}&X-Amz-Signature={signature}"
        return url, expira

    def guardar(self, storage_key: str, contenido: bytes) -> tuple[int, str]:
        uri = self._ruta_objeto(storage_key)
        headers = self._headers_sigv4("PUT", uri, contenido)
        resp = self._client.put(f"{self._endpoint}{uri}", content=contenido, headers=headers)
        resp.raise_for_status()
        return len(contenido), hashlib.sha256(contenido).hexdigest()

    def leer(self, storage_key: str) -> bytes | None:
        uri = self._ruta_objeto(storage_key)
        headers = self._headers_sigv4("GET", uri, b"")
        resp = self._client.get(f"{self._endpoint}{uri}", headers=headers)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.content

    def eliminar(self, storage_key: str) -> bool:
        uri = self._ruta_objeto(storage_key)
        headers = self._headers_sigv4("DELETE", uri, b"")
        resp = self._client.delete(f"{self._endpoint}{uri}", headers=headers)
        if resp.status_code == 404:
            return False
        resp.raise_for_status()
        return True

    def disponible(self) -> bool:
        uri = self._ruta_objeto(None)
        headers = self._headers_sigv4("HEAD", uri, b"")
        try:
            resp = self._client.head(f"{self._endpoint}{uri}", headers=headers, timeout=3.0)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def asegurar_bucket(self) -> None:
        uri = self._ruta_objeto(None)
        headers = self._headers_sigv4("PUT", uri, b"")
        resp = self._client.put(f"{self._endpoint}{uri}", headers=headers, timeout=5.0)
        if resp.status_code in {200, 204, 409}:
            return
        resp.raise_for_status()
