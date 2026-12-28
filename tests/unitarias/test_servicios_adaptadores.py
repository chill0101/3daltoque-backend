"""Pruebas unitarias e integración para adaptadores S3, Mercado Pago, SMTP y mantenimiento."""

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import httpx
from sqlalchemy import Engine, insert, select

from altoque.adaptadores.archivos.local import AlmacenamientoLocal
from altoque.adaptadores.archivos.s3 import AlmacenamientoS3
from altoque.adaptadores.correo.local import CorreoLocal
from altoque.adaptadores.pagos.mercadopago import AdaptadorMercadoPago
from altoque.adaptadores.persistencia.tablas import (
    archivos,
    clientes,
    materiales,
    productos_maker,
    solicitudes,
    ubicaciones,
    usuarios,
)
from altoque.adaptadores.reloj import RelojAjustable
from altoque.worker.mantenimiento import (
    expirar_solicitudes_vencidas,
    limpiar_archivos_huerfanos,
    retirar_borradores_productos_vencidos,
)


def test_almacenamiento_s3_sigv4_y_operaciones() -> None:
    almacen: dict[str, bytes] = {}
    bucket_creado = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal bucket_creado
        assert req.headers["Authorization"].startswith("AWS4-HMAC-SHA256 ")
        assert "x-amz-date" in req.headers
        assert "x-amz-content-sha256" in req.headers
        if req.method == "PUT" and req.url.path == "/altoque-privado":
            bucket_creado = True
            return httpx.Response(200)
        if req.method == "HEAD" and req.url.path == "/altoque-privado":
            return httpx.Response(200 if bucket_creado else 404)
        if req.method == "PUT":
            almacen[req.url.path] = req.content
            return httpx.Response(200)
        if req.method == "GET":
            data = almacen.get(req.url.path)
            return httpx.Response(200, content=data) if data is not None else httpx.Response(404)
        if req.method == "DELETE":
            if req.url.path in almacen:
                del almacen[req.url.path]
                return httpx.Response(204)
            return httpx.Response(404)
        return httpx.Response(400)

    s3 = AlmacenamientoS3(
        endpoint="http://127.0.0.1:9000",
        public_endpoint="http://127.0.0.1:9000",
        bucket="altoque-privado",
        access_key="demo-key",
        secret_key="demo-secret",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert s3.proveedor == "s3"
    assert s3.disponible() is False
    s3.asegurar_bucket()
    assert s3.disponible() is True

    url, expira = s3.autorizar_url("PUT", "abc123", datetime(2026, 12, 28, 12, 0, tzinfo=UTC), 300)
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in url
    assert "X-Amz-SignedHeaders=host" in url
    assert "X-Amz-Expires=300" in url
    assert "X-Amz-Signature=" in url
    assert expira == datetime(2026, 12, 28, 12, 5, tzinfo=UTC)

    contenido = b"datos-stl-de-prueba"
    tamano, sha = s3.guardar("abc123", contenido)
    assert tamano == len(contenido)
    assert sha == hashlib.sha256(contenido).hexdigest()
    assert s3.leer("abc123") == contenido
    assert s3.eliminar("abc123") is True
    assert s3.leer("abc123") is None
    assert s3.eliminar("abc123") is False


def test_adaptador_mercadopago_checkout_webhook_pago_y_devolucion() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Bearer mp-test-token"
        if req.method == "POST" and req.url.path == "/checkout/preferences":
            return httpx.Response(
                201,
                json={"id": "pref-123", "init_point": "https://mp.test/checkout/pref-123"},
            )
        if req.method == "GET" and req.url.path == "/v1/payments/pay-999":
            return httpx.Response(
                200,
                json={
                    "id": "pay-999",
                    "status": "approved",
                    "external_reference": "compra-1",
                    "transaction_amount": 15000.5,
                    "currency_id": "ARS",
                },
            )
        if req.method == "POST" and req.url.path == "/v1/payments/pay-999/refunds":
            return httpx.Response(201, json={"id": "ref-777", "status": "approved"})
        return httpx.Response(404)

    secreto = b"webhook-secret-demo"
    mp = AdaptadorMercadoPago(
        access_token="mp-test-token",
        webhook_secret=secreto,
        notification_url="https://api.test/webhooks/mercadopago",
        back_url="https://web.test/maker/membresia",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    chk = mp.crear_checkout(
        compra_id="compra-1",
        titulo="Membresía Maker",
        importe=Decimal("15000.50"),
        moneda="ARS",
        canal="web",
    )
    assert chk.referencia_checkout == "pref-123"
    assert chk.checkout_url == "https://mp.test/checkout/pref-123"

    pago = mp.consultar_pago("pay-999")
    assert pago.aprobado is True
    assert pago.referencia_negocio == "compra-1"
    assert pago.importe == Decimal("15000.5")
    assert pago.moneda == "ARS"

    reemb = mp.devolver_pago("pay-999")
    assert reemb["status"] == "approved"

    manifest = "id:pay-999;request-id:req-abc;ts:1700000000;"
    v1 = hmac.new(secreto, manifest.encode("utf-8"), hashlib.sha256).hexdigest()
    assert mp.verificar_firma_webhook(b"{}", f"ts=1700000000,v1={v1}", "req-abc", "pay-999") is True
    assert mp.verificar_firma_webhook(b"{}", "ts=1700000000,v1=bad", "req-abc", "pay-999") is False


def test_correo_local_modo_smtp(monkeypatch: object) -> None:
    _ = monkeypatch
    correo = CorreoLocal(smtp_host="127.0.0.1", smtp_port=1025, smtp_from="noreply@3daltoque.local")
    with patch("altoque.adaptadores.correo.local.smtplib.SMTP") as mock_smtp:
        inst = MagicMock()
        mock_smtp.return_value.__enter__.return_value = inst
        enviado = correo.enviar(
            destino="dest@3daltoque.local",
            asunto="Prueba SMTP",
            cuerpo="Contenido de aviso",
            clave_idempotencia="clave-smtp-1",
        )
    assert enviado.proveedor == "smtp"
    assert enviado.referencia_externa.startswith("smtp-")
    inst.send_message.assert_called_once()


def test_mantenimiento_worker_limpia_archivos_solicitudes_y_borradores(
    motor: Engine, tmp_path: object
) -> None:
    from pathlib import Path

    ahora = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    reloj = RelojAjustable(ahora)
    almacenamiento = AlmacenamientoLocal(Path(str(tmp_path)), b"s" * 32, "http://127.0.0.1:18000")
    key = f"huerfano-{uuid.uuid4().hex}"
    almacenamiento.guardar(key, b"bytes-viejos")

    uid = uuid.uuid4()
    ub_id = uuid.uuid4()
    mat_id = uuid.uuid4()
    arch_id = uuid.uuid4()
    sol_id = uuid.uuid4()
    prod_id = uuid.uuid4()

    with motor.begin() as cx:
        from sqlalchemy import text

        auth_id = f"auth-{uid.hex[:8]}"
        email = f"maint-{uid.hex[:8]}@test.local"
        cx.execute(
            text(
                'INSERT INTO auth_users (id, name, email, "emailVerified") '
                "VALUES (:id, :name, :email, TRUE)"
            ),
            {"id": auth_id, "name": "Maint", "email": email},
        )
        cx.execute(
            insert(usuarios).values(
                id=uid,
                identidad_externa_id=auth_id,
                email=email,
                email_normalizado=email,
                nombre="Maint",
                telefono=None,
                estado="activa",
                preferencias_avisos={},
                capacidades_admin=[],
                creado_en=ahora,
                actualizado_en=ahora,
            )
        )
        cx.execute(
            insert(clientes).values(
                usuario_id=uid,
                ubicacion_id=None,
                perfil_completo=False,
                version=1,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(ubicaciones).values(
                id=ub_id,
                propietario_id=uid,
                latitud=-34.58,
                longitud=-58.42,
                zona_publica="Palermo, CABA",
                precision_publica="celda_1km",
                origen="manual",
                confirmada_en=ahora,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(materiales).values(
                id=mat_id,
                codigo=f"M-{mat_id.hex[:6]}",
                nombre="PLA Test",
                activo=True,
            )
        )
        cx.execute(
            insert(archivos).values(
                id=arch_id,
                propietario_id=uid,
                finalidad="solicitud",
                nombre_original="viejo.stl",
                mime_declarado="model/stl",
                mime_detectado="model/stl",
                tamano_bytes=12,
                checksum="a" * 64,
                proveedor_almacenamiento="local",
                storage_key=key,
                version_objeto="v1",
                estado="retiro_programado",
                version=1,
                autorizacion_expira_en=ahora - timedelta(days=10),
                retirar_despues_de=ahora - timedelta(minutes=1),
                retirado_en=None,
                creado_en=ahora - timedelta(days=10),
            )
        )
        cx.execute(
            insert(solicitudes).values(
                id=sol_id,
                cliente_id=uid,
                tipo="personalizada",
                estado="enviada",
                version_actual=1,
                expira_en=ahora - timedelta(minutes=5),
                creado_en=ahora - timedelta(days=8),
            )
        )
        from altoque.adaptadores.persistencia.tablas import makers

        mk_id = uuid.uuid4()
        cx.execute(
            insert(makers).values(
                id=mk_id,
                usuario_id=uid,
                ubicacion_id=ub_id,
                nombre_publico="Taller Maint",
                descripcion=None,
                disponible=False,
                estado="pendiente",
                horario_disponibilidad=None,
                version=1,
                creado_en=ahora - timedelta(days=100),
            )
        )
        cx.execute(
            insert(productos_maker).values(
                id=prod_id,
                maker_id=mk_id,
                estado="borrador",
                version_actual=1,
                creado_en=ahora - timedelta(days=100),
                actualizado_en=ahora - timedelta(days=95),
            )
        )

        assert limpiar_archivos_huerfanos(cx, almacenamiento, reloj) >= 1
        assert expirar_solicitudes_vencidas(cx, ahora) >= 1
        assert retirar_borradores_productos_vencidos(cx, ahora) >= 1

        arch_row = cx.execute(select(archivos).where(archivos.c.id == arch_id)).first()
        sol_row = cx.execute(select(solicitudes).where(solicitudes.c.id == sol_id)).first()
        prod_row = cx.execute(
            select(productos_maker).where(productos_maker.c.id == prod_id)
        ).first()
        assert arch_row is not None and arch_row.estado == "retirado"
        assert almacenamiento.leer(key) is None
        assert sol_row is not None and sol_row.estado == "vencida"
        assert prod_row is not None and prod_row.estado == "retirado"
