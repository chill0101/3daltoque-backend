import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text, update

from altoque.adaptadores.correo.local import CorreoLocal
from altoque.adaptadores.persistencia.cola import Cola
from altoque.adaptadores.persistencia.tablas import (
    condiciones_versiones,
    configuraciones_versiones,
    cuentas_pago,
    membresias_maker,
    notificaciones,
    pedidos,
    planes_membresia_versiones,
    revisiones_resultado,
    trabajos,
    ubicaciones,
    usuarios,
    valoraciones,
)
from altoque.aplicacion.identidad import Credencial, SesionExterna, SesionResuelta
from altoque.composicion.app import crear_app
from altoque.composicion.config import Configuracion
from altoque.worker.manejadores import construir_manejadores

pytestmark = pytest.mark.integracion


class ResolverFalso:
    def __init__(self, sesiones: dict[str, SesionExterna]) -> None:
        self._sesiones = sesiones

    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        token = getattr(credencial, "token", getattr(credencial, "valor", ""))
        s = self._sesiones.get(token)
        return SesionResuelta(s) if s else None


def test_avisos_worker_reputacion_admin_reportes_eventos_y_cp027(motor, url_pruebas: str) -> None:
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    cfg_val_id = uuid.uuid4()
    cfg_mem_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    cta_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="v-pr8",
                documento_hash="9" * 64,
                referencia_documento="Demo",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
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
                motivo="Demo",
                creado_en=ahora,
            )
        )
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
                motivo="Demo",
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
                cuenta_externa_id="demo-plat",
                credenciales_ref="env:MP",
                creado_en=ahora,
                estado="activa",
            )
        )
        for aid in ("cli", "m1", "adm_sop", "adm_full"):
            cx.execute(
                text(
                    'INSERT INTO auth_users (id, name, email, "emailVerified") '
                    "VALUES (:id, :id, :em, TRUE)"
                ),
                {"id": aid, "em": f"{aid}@p.test"},
            )

    sesiones = {
        "t-cli": SesionExterna("cli", "cli@p.test", True, ahora, ahora + timedelta(days=7)),
        "t-m1": SesionExterna("m1", "m1@p.test", True, ahora, ahora + timedelta(days=7)),
        "t-sop": SesionExterna("adm_sop", "adm_sop@p.test", True, ahora, ahora + timedelta(days=7)),
        "t-full": SesionExterna(
            "adm_full", "adm_full@p.test", True, ahora, ahora + timedelta(days=7)
        ),
    }
    app = crear_app(
        Configuracion(
            entorno="prueba",
            database_url=url_pruebas,
            cursor_secret="s" * 32,
            cuentas_simulador="cli@p.test",
        ),
        resolver_sesion=ResolverFalso(sesiones),
    )
    app.state.reloj.fijar(ahora)
    c = TestClient(app)

    uids: dict[str, uuid.UUID] = {}
    for aid, tok in (
        ("cli", "t-cli"),
        ("m1", "t-m1"),
        ("adm_sop", "t-sop"),
        ("adm_full", "t-full"),
    ):
        r = c.post(
            "/api/v1/identidad/perfil",
            json={"condiciones_version_id": str(cid)},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": f"a-{aid}"},
        )
        assert r.status_code == 201
        uids[aid] = uuid.UUID(r.json()["usuario_id"])

    # Otorgar roles admin con capacidades granulares (PD-14)
    with motor.begin() as cx:
        for aid, caps in (
            ("adm_sop", ["soporte"]),
            ("adm_full", ["soporte", "moderacion", "reportes"]),
        ):
            cx.execute(
                text(
                    "INSERT INTO usuario_roles (usuario_id, rol, otorgado_en) "
                    "VALUES (:u, 'administrador', :t)"
                ),
                {"u": uids[aid], "t": ahora},
            )
            cx.execute(
                update(usuarios)
                .where(usuarios.c.id == uids[aid])
                .values(capacidades_admin=caps)
            )

    mk = c.post(
        "/api/v1/makers/me",
        json={"nombre_publico": "Maker PR8"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "mk-1"},
    ).json()
    mk_id = uuid.UUID(mk["id"])
    with motor.begin() as cx:
        cx.execute(
            insert(membresias_maker).values(
                id=uuid.uuid4(),
                maker_id=mk_id,
                habilitado_inicial_en=ahora,
                es_fundador=False,
                creado_en=ahora,
            )
        )

    # CP-027: m1 NO está en ALTOQUE_CUENTAS_SIMULADOR (solo cli@p.test)
    comp = c.post(
        "/api/v1/makers/me/membresia/compras",
        json={"plan_version_id": str(plan_id)},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "cp027-comp"},
    )
    assert comp.status_code == 201
    chk_den = c.post(
        f"/api/v1/compras-membresia/{comp.json()['id']}/checkout",
        json={"version_esperada": 1, "canal": "web"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "cp027-chk"},
    )
    assert chk_den.status_code == 403

    # F14: preferencias obligatorias devuelven 403; opcionales devuelven 200
    assert (
        c.put(
            "/api/v1/notificaciones/preferencias/pedido_confirmado/app",
            json={"activo": False},
            headers={"Authorization": "Bearer t-cli"},
        ).status_code
        == 403
    )
    assert (
        c.put(
            "/api/v1/notificaciones/preferencias/pedido_confirmado/correo",
            json={"activo": False},
            headers={"Authorization": "Bearer t-cli"},
        ).status_code
        == 200
    )

    # Sembrar pedido completado + revisión ya aprobada + trabajo recordatorio 24h
    ub_id = uuid.uuid4()
    sol_id = uuid.uuid4()
    of_id = uuid.uuid4()
    ped_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(ubicaciones).values(
                id=ub_id,
                propietario_id=uids["cli"],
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
            text(
                "INSERT INTO solicitudes "
                "(id, cliente_id, estado, tipo, version_actual, creado_en) "
                "VALUES (:id, :c, 'aceptada', 'personalizada', 1, :t)"
            ),
            {"id": sol_id, "c": uids["cli"], "t": ahora},
        )
        cx.execute(
            text(
                "INSERT INTO ofertas "
                "(id, solicitud_id, maker_id, estado, version_actual, creado_en) "
                "VALUES (:id, :s, :m, 'aceptada', 1, :t)"
            ),
            {"id": of_id, "s": sol_id, "m": mk_id, "t": ahora},
        )
        cx.execute(
            insert(pedidos).values(
                id=ped_id,
                solicitud_id=sol_id,
                oferta_id=of_id,
                oferta_version_numero=1,
                cliente_id=uids["cli"],
                maker_id=mk_id,
                estado="completado",
                clave_aceptacion="k-ped",
                huella_aceptacion="h" * 64,
                version=5,
                confirmado_en=ahora,
                cerrado_en=ahora,
            )
        )
        cx.execute(
            insert(revisiones_resultado).values(
                id=rev_id,
                pedido_id=ped_id,
                numero=1,
                presentada_por=uids["m1"],
                estado="aprobada",
                presentada_en=ahora - timedelta(hours=25),
                creado_en=ahora - timedelta(hours=25),
            )
        )
        cx.execute(
            insert(trabajos).values(
                id=uuid.uuid4(),
                evento_salida_id=None,
                tipo="revision.recordatorio_24h",
                clave_deduplicacion=f"rev-{rev_id}-rec-24h",
                payload={
                    "pedido_id": str(ped_id),
                    "revision_id": str(rev_id),
                    "destinatario_id": str(uids["cli"]),
                    "plazo_horas": 24,
                },
                estado="pendiente",
                intentos=0,
                proxima_ejecucion_en=ahora - timedelta(minutes=1),
                creado_en=ahora - timedelta(hours=25),
            )
        )

    # Worker: recordatorio de revisión YA APROBADA se omite (RF-07.4)
    correo = CorreoLocal()
    cola = Cola(
        motor,
        app.state.reloj,
        construir_manejadores(correo),
        identidad="test-worker",
        max_intentos=3,
        reserva=timedelta(seconds=30),
        espera=timedelta(seconds=5),
    )
    assert cola.procesar_uno() is True
    with motor.begin() as cx:
        assert cx.execute(select(notificaciones.c.id)).all() == []
    assert correo.enviados == []

    # F18: valorar pedido completado -> consultar reputación -> moderación oculta la valoración
    r_val = c.post(
        f"/api/v1/pedidos/{ped_id}/valoraciones",
        json={
            "criterios_version_id": str(cfg_val_id),
            "criterios": [
                {"criterio": "calidad", "puntaje": 5},
                {"criterio": "puntualidad", "puntaje": 4},
            ],
            "comentario": "Excelente terminación",
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "val-1"},
    )
    assert r_val.status_code == 201
    val_id = r_val.json()["id"]
    rep = c.get(f"/api/v1/makers/{mk_id}/reputacion").json()
    assert rep["cantidad"] == 1
    assert rep["promedio"] == 4.5

    # adm_sop NO tiene capacidad moderacion -> 403
    assert (
        c.post(
            f"/api/v1/admin/valoraciones/{val_id}/moderacion",
            json={"version_esperada": 1, "accion": "ocultar", "motivo": "Prueba"},
            headers={"Authorization": "Bearer t-sop", "Idempotency-Key": "mod-den"},
        ).status_code
        == 403
    )
    # adm_full SÍ -> 200 y reputación pasa a 0
    assert (
        c.post(
            f"/api/v1/admin/valoraciones/{val_id}/moderacion",
            json={"version_esperada": 1, "accion": "ocultar", "motivo": "Moderación"},
            headers={"Authorization": "Bearer t-full", "Idempotency-Key": "mod-ok"},
        ).status_code
        == 200
    )
    assert c.get(f"/api/v1/makers/{mk_id}/reputacion").json()["cantidad"] == 0

    # F20: crear caso e intervenir
    r_caso = c.post(
        "/api/v1/admin/casos",
        json={
            "reportado_por": str(uids["cli"]),
            "pedido_id": str(ped_id),
            "tipo": "consulta",
            "descripcion": "Caso de prueba",
        },
        headers={"Authorization": "Bearer t-sop", "Idempotency-Key": "caso-1"},
    )
    assert r_caso.status_code == 201
    caso_id = r_caso.json()["id"]
    assert (
        c.post(
            f"/api/v1/admin/casos/{caso_id}/intervenciones",
            json={"version_esperada": 1, "accion": "aprobar_reapertura", "motivo": "Revisado"},
            headers={"Authorization": "Bearer t-sop", "Idempotency-Key": "int-1"},
        ).status_code
        == 200
    )

    # F21: reporte de actividad (requiere capacidad reportes)
    desde = (ahora - timedelta(days=1)).isoformat()
    hasta = (ahora + timedelta(days=1)).isoformat()
    assert (
        c.get(
            "/api/v1/admin/reportes/actividad",
            params={"desde": desde, "hasta": hasta},
            headers={"Authorization": "Bearer t-sop"},
        ).status_code
        == 403
    )
    rep_act = c.get(
        "/api/v1/admin/reportes/actividad",
        params={"desde": desde, "hasta": hasta},
        headers={"Authorization": "Bearer t-full"},
    )
    assert rep_act.status_code == 200
    assert any(
        i["nombre"] == "pedidos_completados" and i["valor"] == 1
        for i in rep_act.json()["indicadores"]
    )

    # F24: polling de eventos
    assert c.get("/api/v1/eventos", headers={"Authorization": "Bearer t-cli"}).status_code == 200

    # DC-19: admin tras 8 horas exige reautenticación (401)
    tarde = ahora + timedelta(hours=9)
    app.state.reloj.fijar(tarde)
    sesiones["t-full"] = SesionExterna(
        "adm_full", "adm_full@p.test", True, ahora, tarde + timedelta(days=1)
    )
    assert (
        c.get("/api/v1/admin/casos", headers={"Authorization": "Bearer t-full"}).status_code == 401
    )
    with motor.begin() as cx:
        assert (
            cx.execute(
                select(valoraciones.c.estado).where(valoraciones.c.id == uuid.UUID(val_id))
            ).scalar_one()
            == "oculto"
        )
        assert (
            cx.execute(select(usuarios.c.estado).where(usuarios.c.id == uids["cli"])).scalar_one()
            == "activa"
        )
