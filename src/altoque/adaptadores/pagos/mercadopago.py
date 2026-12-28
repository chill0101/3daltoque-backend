"""Adaptadores de pagos para membresías (INT-01: Mercado Pago Checkout Pro y local)."""

import hashlib
import hmac
import uuid
from decimal import Decimal
from typing import Any

import httpx

from altoque.aplicacion.puertos import CheckoutPreparado, PagoVerificado


def _parsear_firma_mp(cabecera: str) -> tuple[str | None, str | None]:
    ts: str | None = None
    v1: str | None = None
    for parte in cabecera.split(","):
        if "=" not in parte:
            continue
        k, v = parte.split("=", 1)
        k = k.strip().lower()
        v = v.strip()
        if k == "ts":
            ts = v
        elif k == "v1":
            v1 = v
    return ts, v1


def _verificar_hmac_mp(
    cuerpo: bytes,
    secreto: bytes,
    x_signature: str | None,
    x_request_id: str | None,
    data_id: str | None,
) -> bool:
    if not x_signature:
        return False
    ts, v1 = _parsear_firma_mp(x_signature)
    if ts and v1 and data_id:
        manifest = f"id:{data_id};request-id:{x_request_id or ''};ts:{ts};"
        esperada_mp = hmac.new(secreto, manifest.encode("utf-8"), hashlib.sha256).hexdigest()
        if hmac.compare_digest(esperada_mp, v1):
            return True
    esperada_raw = hmac.new(secreto, cuerpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperada_raw, x_signature.strip())


class AdaptadorPagosLocal:
    """Adaptador sin red para entornos local, prueba y demo simulada."""

    def __init__(self, webhook_secret: bytes) -> None:
        self._webhook_secret = webhook_secret

    def crear_checkout(
        self,
        *,
        compra_id: str,
        titulo: str,
        importe: Decimal,
        moneda: str,
        canal: str,
    ) -> CheckoutPreparado:
        _ = (compra_id, titulo, importe, moneda, canal)
        ref = f"chk-{uuid.uuid4().hex[:16]}"
        return CheckoutPreparado(
            referencia_checkout=ref,
            checkout_url=f"https://www.mercadopago.com.ar/checkout/v1/redirect?pref_id={ref}",
        )

    def consultar_pago(self, recurso_id: str) -> PagoVerificado:
        return PagoVerificado(
            aprobado=True,
            estado="approved",
            referencia_negocio=recurso_id,
            importe=None,
            moneda=None,
            pago_externo_id=recurso_id,
        )

    def devolver_pago(self, recurso_id: str) -> dict[str, object]:
        return {"id": f"ref-local-{recurso_id}", "status": "approved"}

    def verificar_firma_webhook(
        self,
        cuerpo: bytes,
        x_signature: str | None,
        x_request_id: str | None = None,
        data_id: str | None = None,
    ) -> bool:
        return _verificar_hmac_mp(cuerpo, self._webhook_secret, x_signature, x_request_id, data_id)


class AdaptadorMercadoPago:
    """Adaptador HTTP real contra API REST de Mercado Pago Checkout Pro (timeout 10 s)."""

    def __init__(
        self,
        *,
        access_token: str,
        webhook_secret: bytes,
        notification_url: str | None = None,
        back_url: str | None = None,
        client: httpx.Client | None = None,
        base_url: str = "https://api.mercadopago.com",
    ) -> None:
        self._access_token = access_token
        self._webhook_secret = webhook_secret
        self._notification_url = notification_url
        self._back_url = back_url
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=10.0)

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["X-Idempotency-Key"] = idempotency_key
        return headers

    def crear_checkout(
        self,
        *,
        compra_id: str,
        titulo: str,
        importe: Decimal,
        moneda: str,
        canal: str,
    ) -> CheckoutPreparado:
        _ = canal
        payload: dict[str, Any] = {
            "external_reference": compra_id,
            "items": [
                {
                    "title": titulo,
                    "quantity": 1,
                    "unit_price": float(importe),
                    "currency_id": moneda,
                }
            ],
        }
        if self._notification_url:
            payload["notification_url"] = self._notification_url
        if self._back_url:
            payload["back_urls"] = {
                "success": self._back_url,
                "pending": self._back_url,
                "failure": self._back_url,
            }
            payload["auto_return"] = "approved"
        resp = self._client.post(
            f"{self._base_url}/checkout/preferences",
            headers=self._headers(f"chk-{compra_id}"),
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        return CheckoutPreparado(
            referencia_checkout=str(data["id"]),
            checkout_url=str(data["init_point"]),
        )

    def consultar_pago(self, recurso_id: str) -> PagoVerificado:
        resp = self._client.get(
            f"{self._base_url}/v1/payments/{recurso_id}",
            headers=self._headers(),
        )
        resp.raise_for_status()
        data = resp.json()
        estado = str(data.get("status", "unknown"))
        importe_raw = data.get("transaction_amount")
        importe = Decimal(str(importe_raw)) if importe_raw is not None else None
        moneda_raw = data.get("currency_id")
        ref_negocio = data.get("external_reference")
        return PagoVerificado(
            aprobado=estado == "approved",
            estado=estado,
            referencia_negocio=str(ref_negocio) if ref_negocio is not None else None,
            importe=importe,
            moneda=str(moneda_raw) if moneda_raw is not None else None,
            pago_externo_id=str(data.get("id", recurso_id)),
        )

    def devolver_pago(self, recurso_id: str) -> dict[str, object]:
        resp = self._client.post(
            f"{self._base_url}/v1/payments/{recurso_id}/refunds",
            headers=self._headers(f"ref-{recurso_id}"),
            json={},
        )
        resp.raise_for_status()
        return dict(resp.json())

    def verificar_firma_webhook(
        self,
        cuerpo: bytes,
        x_signature: str | None,
        x_request_id: str | None = None,
        data_id: str | None = None,
    ) -> bool:
        return _verificar_hmac_mp(cuerpo, self._webhook_secret, x_signature, x_request_id, data_id)
