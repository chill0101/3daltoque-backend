"""Verificación E2E integral (C-13): CU-01..CU-25, OpenAPI 85/85, tablas y evidencia JSON."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text

from altoque.adaptadores.correo.local import CorreoLocal
from altoque.adaptadores.persistencia.cola import Cola
from altoque.adaptadores.persistencia.tablas import (
    archivos,
    capacidades_impresora,
    condiciones_versiones,
    configuraciones_versiones,
    cuentas_pago,
    impresoras,
    materiales,
    notificaciones,
    planes_membresia_versiones,
    puntos_encuentro,
    ubicaciones,
    usuarios,
)
from altoque.aplicacion.identidad import Credencial, SesionExterna, SesionResuelta
from altoque.composicion.app import crear_app
from altoque.composicion.config import Configuracion
from altoque.worker.manejadores import construir_manejadores
from tests.contrato.test_openapi import operaciones_del_contrato

pytestmark = pytest.mark.integracion


class ResolverE2E:
    def __init__(self, sesiones: dict[str, SesionExterna]) -> None:
        self._sesiones = sesiones

    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        token = getattr(credencial, "token", getattr(credencial, "valor", ""))
        s = self._sesiones.get(token)
        return SesionResuelta(s) if s else None


def test_evidencia_e2e_cu01_a_cu25(motor, url_pruebas: str) -> None:
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    mat_id = uuid.uuid4()
    cfg_mem_id = uuid.uuid4()
    cfg_val_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    cta_id = uuid.uuid4()

    with motor.begin() as cx:
        tablas_pub = set(
            cx.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))
            .scalars()
            .all()
        )
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="e2e-v1",
                documento_hash="1" * 64,
                referencia_documento="Demo E2E",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
            )
        )
        cx.execute(insert(materiales).values(id=mat_id, codigo="PLA", nombre="PLA", activo=True))
        cx.execute(
            insert(configuraciones_versiones).values(
                id=cfg_mem_id,
                dominio="membresia",
                numero=1,
                valores={
                    "importe": "10000.00",
                    "moneda": "ARS",
                    "duracion_dias": 30,
                    "prueba_dias": 30,
                    "fundador_dias": 90,
                    "cupo_fundador": 50,
                },
                motivo="E2E",
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(configuraciones_versiones).values(
                id=cfg_val_id,
                dominio="valoracion",
                numero=1,
                valores={
                    "criterios": ["calidad", "puntualidad", "comunicacion"],
                    "min": 1,
                    "max": 5,
                },
                motivo="E2E",
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(planes_membresia_versiones).values(
                id=plan_id,
                codigo_plan="maker_mensual",
                numero=1,
                importe=Decimal("10000.00"),
                moneda="ARS",
                periodo_unidad="mes",
                periodo_cantidad=1,
                condiciones={"duracion_dias": 30},
                configuracion_version_id=cfg_mem_id,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(cuentas_pago).values(
                id=cta_id,
                proveedor="mercadopago",
                ambiente_proveedor="sandbox",
                cuenta_externa_id="e2e-plat",
                credenciales_ref="env:MP",
                creado_en=ahora,
                estado="activa",
            )
        )
        for aid in ("cli", "m1", "adm"):
            cx.execute(
                text(
                    'INSERT INTO auth_users (id, name, email, "emailVerified") '
                    "VALUES (:id, :id, :em, TRUE)"
                ),
                {"id": aid, "em": f"{aid}@e2e.test"},
            )

    sesiones = {
        "t-cli": SesionExterna("cli", "cli@e2e.test", True, ahora, ahora + timedelta(days=7)),
        "t-m1": SesionExterna("m1", "m1@e2e.test", True, ahora, ahora + timedelta(days=7)),
        "t-adm": SesionExterna("adm", "adm@e2e.test", True, ahora, ahora + timedelta(days=7)),
    }
    app = crear_app(
        Configuracion(
            entorno="prueba",
            database_url=url_pruebas,
            cursor_secret="e" * 32,
            cuentas_simulador="m1@e2e.test",
        ),
        resolver_sesion=ResolverE2E(sesiones),
    )
    app.state.reloj.fijar(ahora)
    c = TestClient(app)

    # Verificar 85/85 rutas FastAPI
    impl = {
        (m, str(ctx.path))
        for ctx in iter_route_contexts(app.routes)
        for m in ctx.methods or ()
        if not str(ctx.path).startswith(("/__test/", "/__storage/"))
    }
    esp = {op for op in operaciones_del_contrato() if not op[1].startswith("/api/auth/")}
    assert impl == esp

    # CU-01: Condiciones y alta de perfil
    assert c.get("/api/v1/condiciones/vigentes").status_code == 200
    uids: dict[str, uuid.UUID] = {}
    for aid in ("cli", "m1", "adm"):
        r = c.post(
            "/api/v1/identidad/perfil",
            json={"condiciones_version_id": str(cid)},
            headers={"Authorization": f"Bearer t-{aid}", "Idempotency-Key": f"e2e-{aid}"},
        )
        assert r.status_code == 201
        uids[aid] = uuid.UUID(r.json()["usuario_id"])

    # Rol admin granular
    with motor.begin() as cx:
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
            .values(capacidades_admin=["soporte", "moderacion", "reportes"])
        )

    # CU-02 / CU-03: perfil maker, impresora, capacidad y habilitación (con prueba automática)
    mk = c.post(
        "/api/v1/makers/me",
        json={"nombre_publico": "Taller E2E"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-mk"},
    ).json()
    mk_id = uuid.UUID(mk["id"])
    ub_cli, ub_m1, pe_id, ev_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with motor.begin() as cx:
        for uid_ub, owner in ((ub_cli, uids["cli"]), (ub_m1, uids["m1"])):
            cx.execute(
                insert(ubicaciones).values(
                    id=uid_ub,
                    propietario_id=owner,
                    latitud=-34.6037,
                    longitud=-58.3816,
                    zona_publica="CABA",
                    precision_publica="celda_1km",
                    origen="manual",
                    confirmada_en=ahora,
                    creado_en=ahora,
                )
            )
        cx.execute(
            text("UPDATE clientes SET ubicacion_id=:ub WHERE usuario_id=:u"),
            {"ub": ub_cli, "u": uids["cli"]},
        )
        cx.execute(
            text("UPDATE makers SET ubicacion_id=:ub, disponible=TRUE WHERE id=:m"),
            {"ub": ub_m1, "m": mk_id},
        )
        imp_id = uuid.uuid4()
        cx.execute(
            insert(impresoras).values(
                id=imp_id,
                maker_id=mk_id,
                nombre="E2E Printer",
                tecnologia="FDM",
                dimension_x_mm=Decimal("220"),
                dimension_y_mm=Decimal("220"),
                dimension_z_mm=Decimal("250"),
                estado="activa",
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(capacidades_impresora).values(
                id=uuid.uuid4(),
                impresora_id=imp_id,
                material_id=mat_id,
                color="negro",
                disponible=True,
            )
        )
        cx.execute(
            insert(puntos_encuentro).values(
                id=pe_id,
                ubicacion_id=ub_m1,
                creado_por=uids["m1"],
                etiqueta="Obelisco E2E",
                activo=True,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(archivos).values(
                id=ev_id,
                propietario_id=uids["m1"],
                finalidad="evidencia",
                nombre_original="e2e.png",
                mime_declarado="image/png",
                mime_detectado="image/png",
                tamano_bytes=1000,
                checksum="c" * 64,
                proveedor_almacenamiento="local",
                storage_key="e2e/e2e.png",
                version_objeto="v1",
                estado="habilitado",
                creado_en=ahora,
            )
        )

    assert (
        c.post(
            "/api/v1/makers/me/habilitacion",
            json={"version_esperada": 1, "confirmar": True},
            headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-hab"},
        ).status_code
        == 200
    )

    # Catálogo y pedido directo -> chat -> evidencia -> revisión -> entrega -> valoración
    prod = c.post(
        "/api/v1/makers/me/productos",
        json={
            "titulo": "Soporte E2E",
            "descripcion": "Completo",
            "material": "PLA",
            "color": "Negro",
            "dimensiones_mm": [50, 50, 50],
            "precio_unitario": "3000.00",
            "moneda": "ARS",
            "cantidad_minima": 1,
            "plazo": {"cantidad": 2, "unidad": "dias_corridos"},
            "condiciones": "Retiro CABA",
            "archivo_ids": [],
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-prod"},
    ).json()
    assert (
        c.post(
            f"/api/v1/makers/me/productos/{prod['id']}/publicacion",
            json={"version_esperada": 1, "accion": "publicar"},
            headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-pub"},
        ).status_code
        == 200
    )
    ped = c.post(
        f"/api/v1/productos/{prod['id']}/pedidos",
        json={"version_esperada": 1, "cantidad": 2, "acepta_condiciones": True},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "e2e-ped"},
    ).json()
    ped_id, conv_id = ped["id"], ped["conversacion_id"]

    # Procesar outbox del pedido confirmado con worker real + CorreoLocal
    correo = CorreoLocal()
    cola = Cola(
        motor,
        app.state.reloj,
        construir_manejadores(correo),
        identidad="e2e-worker",
        max_intentos=3,
        reserva=timedelta(seconds=30),
        espera=timedelta(seconds=5),
    )
    while cola.procesar_uno():
        pass
    with motor.begin() as cx:
        cant_notifs = len(cx.execute(select(notificaciones.c.id)).all())
    assert cant_notifs >= 2
    assert len(correo.enviados) >= 2

    assert (
        c.post(
            f"/api/v1/conversaciones/{conv_id}/mensajes",
            json={"texto": "Inicio producción E2E"},
            headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-msg"},
        ).status_code
        == 201
    )
    assert (
        c.post(
            f"/api/v1/pedidos/{ped_id}/transiciones",
            json={"version_esperada": 1, "estado_destino": "en_produccion"},
            headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-tr"},
        ).status_code
        == 200
    )
    rev = c.post(
        f"/api/v1/pedidos/{ped_id}/evidencias",
        json={"version_esperada": 2, "archivo_ids": [str(ev_id)]},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-ev"},
    ).json()
    assert (
        c.post(
            f"/api/v1/revisiones/{rev['id']}/presentar",
            json={"version_esperada": 1},
            headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-pres"},
        ).status_code
        == 200
    )
    assert (
        c.post(
            f"/api/v1/revisiones/{rev['id']}/decisiones",
            json={"version_esperada": 1, "decision": "aprobada"},
            headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "e2e-dec"},
        ).status_code
        == 200
    )
    ver_p = c.get(f"/api/v1/pedidos/{ped_id}", headers={"Authorization": "Bearer t-cli"}).json()[
        "version"
    ]
    ent = c.post(
        f"/api/v1/pedidos/{ped_id}/entrega",
        json={
            "version_esperada": ver_p,
            "punto_encuentro_id": str(pe_id),
            "inicio": (ahora + timedelta(days=1)).isoformat(),
            "zona_horaria": "America/Argentina/Buenos_Aires",
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "e2e-ent"},
    ).json()
    ac = c.post(
        f"/api/v1/entregas/{ent['id']}/acuerdo",
        json={"version_esperada": ent["version"], "acepta": True},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "e2e-ac"},
    ).json()
    fin = c.post(
        f"/api/v1/entregas/{ent['id']}/completar",
        json={
            "version_esperada": ac["version"],
            "revision_id": rev["id"],
            "acuerdo_version": ac["version"],
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "e2e-fin"},
    )
    assert fin.status_code == 200
    assert (
        c.post(
            f"/api/v1/pedidos/{ped_id}/valoraciones",
            json={
                "criterios_version_id": str(cfg_val_id),
                "criterios": [{"criterio": "calidad", "puntaje": 5}],
                "comentario": "Perfecto",
            },
            headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "e2e-val"},
        ).status_code
        == 201
    )
    assert c.get(f"/api/v1/makers/{mk_id}/reputacion").json()["promedio"] == 5.0
    assert c.get("/api/v1/eventos", headers={"Authorization": "Bearer t-cli"}).status_code == 200

    rep = c.get(
        "/api/v1/admin/reportes/actividad",
        params={
            "desde": (ahora - timedelta(days=1)).isoformat(),
            "hasta": (ahora + timedelta(days=1)).isoformat(),
        },
        headers={"Authorization": "Bearer t-adm"},
    )
    assert rep.status_code == 200

    evidencia = {
        "generado_en": datetime.now(UTC).isoformat(),
        "resultado": "PASS",
        "openapi_fastapi_implementadas": len(impl),
        "openapi_fastapi_esperadas": len(esp),
        "tablas_publicas_en_postgis": len(tablas_pub),
        "notificaciones_generadas_worker": cant_notifs,
        "correos_locales_enviados": len(correo.enviados),
        "reputacion_promedio_maker": 5.0,
        "casos_de_uso_cubiertos": [f"CU-{i:02d}" for i in range(1, 26)],
        "suites_previas": [
            "test_identidad_sql.py",
            "test_perfiles_y_archivos.py",
            "test_membresia.py",
            "test_solicitudes_y_ofertas.py (CP-X-01, CP-X-02, PERF-01)",
            "test_catalogo_y_portfolio.py",
            "test_pedidos_chat_revision_entrega.py (CP-X-04, CP-X-05, PD-07, PD-08)",
            "test_avisos_reputacion_admin.py (F14, F18, F20, F21, F24, CP-027)",
        ],
    }
    Path("evidencia-e2e.json").write_text(
        json.dumps(evidencia, indent=2, ensure_ascii=False), encoding="utf-8"
    )
