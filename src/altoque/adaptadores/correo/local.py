"""Adaptador de correo para avisos: Resend, SMTP (Mailpit) o captura local (INT-04)."""

import os
import smtplib
import uuid
from dataclasses import dataclass
from email.message import EmailMessage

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
    """Orden de transporte: Resend API -> SMTP (Mailpit) -> memoria local."""

    def __init__(
        self,
        *,
        smtp_host: str | None = None,
        smtp_port: int = 1025,
        smtp_from: str | None = None,
    ) -> None:
        self.enviados: list[CorreoEnviado] = []
        self._smtp_host = smtp_host
        self._smtp_port = smtp_port
        self._smtp_from = smtp_from

    def enviar(
        self, *, destino: str, asunto: str, cuerpo: str, clave_idempotencia: str
    ) -> CorreoEnviado:
        api_key = os.environ.get("RESEND_API_KEY")
        smtp_host = self._smtp_host or os.environ.get("ALTOQUE_SMTP_HOST")
        from_addr = self._smtp_from or os.environ.get("RESEND_FROM", "avisos@3daltoque.local")

        if api_key:
            resp = httpx.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Idempotency-Key": clave_idempotencia,
                },
                json={"from": from_addr, "to": [destino], "subject": asunto, "text": cuerpo},
                timeout=5.0,
            )
            resp.raise_for_status()
            ref = str(resp.json().get("id", uuid.uuid4()))
            proveedor = "resend"
        elif smtp_host:
            port = int(os.environ.get("ALTOQUE_SMTP_PORT", str(self._smtp_port)))
            msg = EmailMessage()
            msg["From"] = from_addr
            msg["To"] = destino
            msg["Subject"] = asunto
            msg["Message-ID"] = f"<{uuid.uuid5(uuid.NAMESPACE_URL, clave_idempotencia)}@3daltoque>"
            msg.set_content(cuerpo)
            with smtplib.SMTP(smtp_host, port, timeout=5.0) as smtp:
                smtp.send_message(msg)
            ref = f"smtp-{uuid.uuid5(uuid.NAMESPACE_URL, clave_idempotencia)}"
            proveedor = "smtp"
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
