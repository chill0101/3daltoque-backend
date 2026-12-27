"""Pruebas de paginación firmada HMAC (DC-28) y acciones_permitidas autoritativas."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, text

from altoque.adaptadores.persistencia.tablas import (
    casos_soporte,
    condiciones_versiones,
    notificaciones,
    usuarios,
)
from altoque.aplicacion.identidad import Credencial, SesionExterna, SesionResuelta
from altoque.composicion.app import crear_app
from altoque.composicion.config import Configuracion
from altoque.dominio.acciones import CATALOGO_ACCIONES

pytestmark = pytest.mark.integracion


class ResolverFalso:
    def __init__(self, sesiones: dict[str, SesionExterna]) -> None:
        self._sesiones = sesiones

    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        token = getattr(credencial, "token", getattr(credencial, "valor", ""))
        s = self._sesiones.get(token)
        return SesionResuelta(s) if s else None


def test_paginacion_cursor_ambito_y_acciones_admin(motor, url_pruebas: str) -> None:
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="v-pag",
                documento_hash="8" * 64,
                referencia_documento="Demo",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
            )
        )
        for aid in ("u1", "u2", "adm"):
            cx.execute(
                text(
                    'INSERT INTO auth_users (id, name, email, "emailVerified") '
                    "VALUES (:id, :id, :em, TRUE)"
                ),
                {"id": aid, "em": f"{aid}@pag.test"},
            )

    sesiones = {
        "t-u1": SesionExterna("u1", "u1@pag.test", True, ahora, ahora + timedelta(days=7)),
        "t-u2": SesionExterna("u2", "u2@pag.test", True, ahora, ahora + timedelta(days=7)),
        "t-adm": SesionExterna("adm", "adm@pag.test", True, ahora, ahora + timedelta(days=7)),
    }
    app = crear_app(
        Configuracion(entorno="prueba", database_url=url_pruebas, cursor_secret="p" * 32),
        resolver_sesion=ResolverFalso(sesiones),
    )
    app.state.reloj.fijar(ahora)
    c = TestClient(app)

    uids: dict[str, uuid.UUID] = {}
    for aid in ("u1", "u2", "adm"):
        r = c.post(
            "/api/v1/identidad/perfil",
            json={"condiciones_version_id": str(cid)},
            headers={"Authorization": f"Bearer t-{aid}", "Idempotency-Key": f"pag-{aid}"},
        )
        assert r.status_code == 201
        uids[aid] = uuid.UUID(r.json()["usuario_id"])

    # Sembrar 3 notificaciones para u1 y 1 caso admin
    with motor.begin() as cx:
        for i in range(3):
            ev_id = uuid.uuid4()
            cx.execute(
                text(
                    "INSERT INTO eventos_salida "
                    "(id, tipo, version_contrato, entidad_tipo, entidad_id, correlacion_id, "
                    "clave_evento, payload_minimo, ocurrido_en, estado_publicacion) "
                    "VALUES (:id, 'pedido.confirmado', 1, 'pedido', :eid, 'c', :k, '{}'::jsonb, "
                    ":t, 'completado')"
                ),
                {
                    "id": ev_id,
                    "eid": uuid.uuid4(),
                    "k": f"ev-pag-{i}",
                    "t": ahora + timedelta(seconds=i),
                },
            )
            cx.execute(
                insert(notificaciones).values(
                    id=uuid.uuid4(),
                    evento_salida_id=ev_id,
                    destinatario_id=uids["u1"],
                    tipo_aviso="pedido_confirmado",
                    titulo=f"Aviso {i}",
                    texto=f"Detalle {i}",
                    recurso_tipo="pedido",
                    recurso_id=uuid.uuid4(),
                    visible_en_app=True,
                    leida_en=None,
                    creado_en=ahora + timedelta(seconds=i),
                )
            )
        cx.execute(
            text(
                "INSERT INTO usuario_roles (usuario_id, rol, otorgado_en) "
                "VALUES (:u, 'administrador', :t)"
            ),
            {"u": uids["adm"], "t": ahora},
        )
        cx.execute(
            usuarios.update()
            .where(usuarios.c.id == uids["adm"])
            .values(capacidades_admin=["soporte", "reportes"])
        )
        cx.execute(
            insert(casos_soporte).values(
                id=uuid.uuid4(),
                reportado_por=uids["u1"],
                tipo="consulta",
                descripcion="Caso abierto",
                estado="abierto",
                version=1,
                creado_en=ahora,
            )
        )

    # Página 1 (limit=2) -> devuelve next_cursor firmado
    p1 = c.get("/api/v1/notificaciones?limit=2", headers={"Authorization": "Bearer t-u1"})
    assert p1.status_code == 200
    d1 = p1.json()
    assert len(d1["items"]) == 2
    assert d1["next_cursor"]

    # Página 2 siguiendo cursor -> 1 item y next_cursor=None
    p2 = c.get(
        "/api/v1/notificaciones",
        params={"limit": 2, "cursor": d1["next_cursor"]},
        headers={"Authorization": "Bearer t-u1"},
    )
    assert p2.status_code == 200
    d2 = p2.json()
    assert len(d2["items"]) == 1
    assert d2["next_cursor"] is None

    # Cursor alterado -> 422
    assert (
        c.get(
            "/api/v1/notificaciones",
            params={"limit": 2, "cursor": d1["next_cursor"] + "X"},
            headers={"Authorization": "Bearer t-u1"},
        ).status_code
        == 422
    )

    # Reutilizar cursor de u1 en u2 (DC-28) -> 422
    assert (
        c.get(
            "/api/v1/notificaciones",
            params={"limit": 2, "cursor": d1["next_cursor"]},
            headers={"Authorization": "Bearer t-u2"},
        ).status_code
        == 422
    )

    # Acciones permitidas reales en admin/casos y admin/reportes
    casos = c.get("/api/v1/admin/casos", headers={"Authorization": "Bearer t-adm"}).json()
    acc_caso = casos["items"][0]["acciones_permitidas"]
    assert "aprobar_reapertura" in acc_caso
    assert "bloquear_usuario" not in acc_caso
    assert set(acc_caso).issubset(CATALOGO_ACCIONES)

    rep = c.get(
        "/api/v1/admin/reportes/actividad",
        params={
            "desde": (ahora - timedelta(days=1)).isoformat(),
            "hasta": (ahora + timedelta(days=1)).isoformat(),
        },
        headers={"Authorization": "Bearer t-adm"},
    ).json()
    assert rep["acciones_permitidas"] == ["consultar_reportes"]
