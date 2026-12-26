"""Adaptador de correo local y stub Resend para avisos (INT-04)."""

import os
import uuid
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class CorreoEnviado:
    destino: str
    asunto: str
    cuerpo: str
    clave_idempotencia: str
    referencia_externa: str
    proveedor: str


class CorreoLocal:
    """Adaptador local en memoria/log para desarrollo y pruebas."""

    def __init__(self) -> None:
        self.enviados: list[CorreoEnviado] = []

    def enviar(
        self, *, destino: str, asunto: str, cuerpo: str, clave_idempotencia: str
    ) -> CorreoEnviado:
        api_key = os.environ.get("RESEND_API_KEY")
        if api_key:
            from_addr = os.environ.get("RESEND_FROM", "avisos@3daltoque.local")
            resp = httpx.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Idempotency-Key": clave_idempotencia,
                },
                json={"from": from_addr, "to": [destino], "subject": asunto, "text": cuerpo},
                timeout=10.0,
            )
            resp.raise_for_status()
            ref = str(resp.json().get("id", uuid.uuid4()))
            proveedor = "resend"
        else:
            ref = f"local-{uuid.uuid5(uuid.NAMESPACE_URL, clave_idempotencia)}"
            proveedor = "local"
        enviado = CorreoEnviado(
            destino=destino,
            asunto=asunto,
            cuerpo=cuerpo,
            clave_idempotencia=clave_idempotencia,
            referencia_externa=ref,
            proveedor=proveedor,
        )
        self.enviados.append(enviado)
        return enviado
