import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, text

from altoque.adaptadores.persistencia.tablas import (
    archivos,
    capacidades_impresora,
    condiciones_versiones,
    impresoras,
    materiales,
    membresias_maker,
    periodos_membresia,
    puntos_encuentro,
    trabajos,
    ubicaciones,
)
from altoque.aplicacion.identidad import Credencial, SesionExterna, SesionResuelta
from altoque.composicion.app import crear_app
from altoque.composicion.config import Configuracion

pytestmark = pytest.mark.integracion


class ResolverFalso:
    def __init__(self, sesiones: dict[str, SesionExterna]) -> None:
        self._sesiones = sesiones

    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        token = getattr(credencial, "token", getattr(credencial, "valor", ""))
        s = self._sesiones.get(token)
        return SesionResuelta(s) if s else None


def _crear_escenario_pedido(motor, url_pruebas: str):
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    mat_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="v-ped",
                documento_hash="f" * 64,
                referencia_documento="Demo",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
            )
        )
        cx.execute(insert(materiales).values(id=mat_id, codigo="PLA", nombre="PLA", activo=True))
        for aid in ("cli", "m1", "otro"):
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
        "t-otro": SesionExterna("otro", "otro@p.test", True, ahora, ahora + timedelta(days=7)),
    }
    app = crear_app(
        Configuracion(entorno="prueba", database_url=url_pruebas, cursor_secret="s" * 32),
        resolver_sesion=ResolverFalso(sesiones),
    )
    app.state.reloj.fijar(ahora)
    c = TestClient(app)

    uids: dict[str, uuid.UUID] = {}
    for aid in ("cli", "m1", "otro"):
        r = c.post(
            "/api/v1/identidad/perfil",
            json={"condiciones_version_id": str(cid)},
            headers={"Authorization": f"Bearer t-{aid}", "Idempotency-Key": f"a-{aid}"},
        )
        assert r.status_code == 201
        uids[aid] = uuid.UUID(r.json()["usuario_id"])

    mk = c.post(
        "/api/v1/makers/me",
        json={"nombre_publico": "Maker Pedidos"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "mk-m1"},
    ).json()
    mk_id = uuid.UUID(mk["id"])
    ub_m1 = uuid.uuid4()
    ub_cli = uuid.uuid4()
    ub_pe = uuid.uuid4()
    pe_id = uuid.uuid4()
    mem_id = uuid.uuid4()
    imp_id = uuid.uuid4()
    ev_id = uuid.uuid4()
    with motor.begin() as cx:
        for ub_id, prop in ((ub_m1, uids["m1"]), (ub_cli, uids["cli"]), (ub_pe, uids["m1"])):
            cx.execute(
                insert(ubicaciones).values(
                    id=ub_id,
                    propietario_id=prop,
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
            text(
                "UPDATE makers SET ubicacion_id=:ub, estado='habilitado', disponible=TRUE "
                "WHERE id=:mk"
            ),
            {"ub": ub_m1, "mk": mk_id},
        )
        cx.execute(
            insert(impresoras).values(
                id=imp_id,
                maker_id=mk_id,
                nombre="Bambu A1",
                tecnologia="FDM",
                dimension_x_mm=Decimal("256"),
                dimension_y_mm=Decimal("256"),
                dimension_z_mm=Decimal("256"),
                estado="activa",
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(capacidades_impresora).values(
                id=uuid.uuid4(),
                impresora_id=imp_id,
                material_id=mat_id,
                color="blanco",
                disponible=True,
            )
        )
        cx.execute(
            insert(membresias_maker).values(
                id=mem_id,
                maker_id=mk_id,
                habilitado_inicial_en=ahora,
                es_fundador=False,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(periodos_membresia).values(
                id=uuid.uuid4(),
                membresia_id=mem_id,
                origen="prueba_general",
                clave_origen="pr-m1",
                inicio_en=ahora - timedelta(days=1),
                fin_en=ahora + timedelta(days=30),
                modo="simulado",
                entorno_aplicacion="prueba",
                estado="vigente",
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(puntos_encuentro).values(
                id=pe_id,
                ubicacion_id=ub_pe,
                creado_por=uids["m1"],
                etiqueta="Estación Obelisco",
                indicaciones="Salida Corrientes",
                activo=True,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(archivos).values(
                id=ev_id,
                propietario_id=uids["m1"],
                finalidad="evidencia",
                nombre_original="foto.png",
                mime_declarado="image/png",
                mime_detectado="image/png",
                tamano_bytes=2048,
                checksum="a" * 64,
                proveedor_almacenamiento="local",
                storage_key="ev/foto.png",
                version_objeto="v1",
                estado="habilitado",
                creado_en=ahora,
            )
        )

    # Crear y publicar un producto para obtener un pedido confirmado rápido.
    p = c.post(
        "/api/v1/makers/me/productos",
        json={
            "titulo": "Pieza demo",
            "descripcion": "Para E2E",
            "material": "PLA",
            "color": "Blanco",
            "dimensiones_mm": [40, 40, 40],
            "precio_unitario": "1000.00",
            "moneda": "ARS",
            "cantidad_minima": 1,
            "plazo": {"cantidad": 2, "unidad": "dias_corridos"},
            "condiciones": "Entrega en CABA",
            "archivo_ids": [],
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "p-new"},
    ).json()
    c.post(
        f"/api/v1/makers/me/productos/{p['id']}/publicacion",
        json={"version_esperada": 1, "accion": "publicar"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "p-pub"},
    )
    ped = c.post(
        f"/api/v1/productos/{p['id']}/pedidos",
        json={"version_esperada": 1, "cantidad": 1, "acepta_condiciones": True},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "ped-1"},
    ).json()
    return app, c, uids, ped["id"], ped["conversacion_id"], str(pe_id), str(ev_id), ahora, sesiones


def test_ciclo_completo_chat_revision_entrega_y_membresia_vencida(motor, url_pruebas: str) -> None:
    app, c, _, ped_id, conv_id, pe_id, ev_id, ahora, sesiones = _crear_escenario_pedido(
        motor, url_pruebas
    )

    # Cola e historial separados por rol
    assert (
        len(
            c.get("/api/v1/makers/me/cola", headers={"Authorization": "Bearer t-m1"}).json()[
                "items"
            ]
        )
        == 1
    )
    assert (
        len(
            c.get("/api/v1/pedidos?rol=cliente", headers={"Authorization": "Bearer t-cli"}).json()[
                "items"
            ]
        )
        == 1
    )
    assert (
        len(
            c.get("/api/v1/pedidos?rol=maker", headers={"Authorization": "Bearer t-m1"}).json()[
                "items"
            ]
        )
        == 1
    )
    # Tercero sin permiso -> 404/resource_unavailable
    assert (
        c.get(f"/api/v1/pedidos/{ped_id}", headers={"Authorization": "Bearer t-otro"}).status_code
        == 404
    )

    # C-06 / CP-X-05: vence la membresía del maker pero el pedido ya confirmado sigue operando
    with motor.begin() as cx:
        cx.execute(
            text("UPDATE periodos_membresia SET fin_en=:f"),
            {"f": ahora - timedelta(hours=1)},
        )
    r_prod = c.post(
        f"/api/v1/pedidos/{ped_id}/transiciones",
        json={"version_esperada": 1, "estado_destino": "en_produccion"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "tr-prod"},
    )
    assert r_prod.status_code == 200
    assert r_prod.json()["estado"] == "en_produccion"

    det_hist = c.get(f"/api/v1/pedidos/{ped_id}", headers={"Authorization": "Bearer t-m1"}).json()
    assert len(det_hist["historial"]) >= 1
    assert det_hist["historial"][-1]["estado_nuevo"] == "en_produccion"

    # Chat activo: envío e idempotencia
    r_msg = c.post(
        f"/api/v1/conversaciones/{conv_id}/mensajes",
        json={"texto": "Hola, ya arranqué la impresión."},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "msg-1"},
    )
    assert r_msg.status_code == 201
    r_msg_dup = c.post(
        f"/api/v1/conversaciones/{conv_id}/mensajes",
        json={"texto": "Hola, ya arranqué la impresión."},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "msg-1"},
    )
    assert r_msg_dup.status_code == 201
    assert r_msg_dup.json()["id"] == r_msg.json()["id"]

    convs_activas = c.get(
        "/api/v1/conversaciones?rol=cliente", headers={"Authorization": "Bearer t-cli"}
    )
    assert convs_activas.status_code == 200
    assert convs_activas.json()["items"][0]["estado"] == "abierta"

    # Subir evidencias y presentar revisión -> programa recordatorios 24h y 48h
    r_ev = c.post(
        f"/api/v1/pedidos/{ped_id}/evidencias",
        json={"version_esperada": 2, "archivo_ids": [ev_id], "observacion": "Vista frontal"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "ev-1"},
    )
    assert r_ev.status_code == 201
    rev_id = r_ev.json()["id"]
    r_pres = c.post(
        f"/api/v1/revisiones/{rev_id}/presentar",
        json={"version_esperada": 1},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "pres-1"},
    )
    assert r_pres.status_code == 200
    with motor.begin() as cx:
        cant_trab = cx.execute(
            select(func.count())
            .select_from(trabajos)
            .where(trabajos.c.tipo.in_(["revision.recordatorio_24h", "revision.recordatorio_48h"]))
        ).scalar_one()
        assert cant_trab == 2

    # Seguimiento soporte antes de 72h -> 409
    r_seg_antes = c.post(
        f"/api/v1/revisiones/{rev_id}/seguimiento-soporte",
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "seg-1"},
    )
    assert r_seg_antes.status_code == 409

    # Avanzar reloj 73h + renovar sesiones en el resolver falso
    futuro = ahora + timedelta(hours=73)
    app.state.reloj.fijar(futuro)
    for k, aid in (("t-cli", "cli"), ("t-m1", "m1")):
        sesiones[k] = SesionExterna(aid, f"{aid}@p.test", True, futuro, futuro + timedelta(days=7))

    r_seg_1 = c.post(
        f"/api/v1/revisiones/{rev_id}/seguimiento-soporte",
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "seg-2"},
    )
    assert r_seg_1.status_code == 201
    r_seg_2 = c.post(
        f"/api/v1/revisiones/{rev_id}/seguimiento-soporte",
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "seg-3"},
    )
    assert r_seg_2.status_code == 200
    assert r_seg_2.json()["id"] == r_seg_1.json()["id"]

    # El cliente aprueba expresamente la revisión (el silencio nunca aprobó)
    r_ap = c.post(
        f"/api/v1/revisiones/{rev_id}/decisiones",
        json={"version_esperada": 1, "decision": "aprobada"},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "dec-1"},
    )
    assert r_ap.status_code == 200
    assert r_ap.json()["estado"] == "aprobada"

    # Entrega: propuesta -> acuerdo -> 2 reprogramaciones permitidas -> 3ra bloqueada (PD-08)
    r_ped = c.get(f"/api/v1/pedidos/{ped_id}", headers={"Authorization": "Bearer t-cli"}).json()
    ver_p = r_ped["version"]
    r_ent = c.post(
        f"/api/v1/pedidos/{ped_id}/entrega",
        json={
            "version_esperada": ver_p,
            "punto_encuentro_id": pe_id,
            "inicio": (futuro + timedelta(days=1)).isoformat(),
            "zona_horaria": "America/Argentina/Buenos_Aires",
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "ent-0"},
    )
    assert r_ent.status_code == 201
    ent_id = r_ent.json()["id"]
    ver_e = r_ent.json()["version"]
    r_ac = c.post(
        f"/api/v1/entregas/{ent_id}/acuerdo",
        json={"version_esperada": ver_e, "acepta": True},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "ac-0"},
    )
    assert r_ac.status_code == 200
    ver_e = r_ac.json()["version"]

    for i in (1, 2):
        ver_p = c.get(
            f"/api/v1/pedidos/{ped_id}", headers={"Authorization": "Bearer t-cli"}
        ).json()["version"]
        rp = c.post(
            f"/api/v1/pedidos/{ped_id}/entrega",
            json={
                "version_esperada": ver_p,
                "punto_encuentro_id": pe_id,
                "inicio": (futuro + timedelta(days=1 + i)).isoformat(),
                "zona_horaria": "America/Argentina/Buenos_Aires",
                "observacion": f"Reprogramación {i}",
            },
            headers={"Authorization": "Bearer t-m1", "Idempotency-Key": f"ent-{i}"},
        )
        assert rp.status_code == 201
        ver_e = rp.json()["version"]
        ra = c.post(
            f"/api/v1/entregas/{ent_id}/acuerdo",
            json={"version_esperada": ver_e, "acepta": True},
            headers={"Authorization": "Bearer t-cli", "Idempotency-Key": f"ac-{i}"},
        )
        assert ra.status_code == 200
        ver_e = ra.json()["version"]

    # 3ra reprogramación -> 409 PD-08
    ver_p = c.get(f"/api/v1/pedidos/{ped_id}", headers={"Authorization": "Bearer t-cli"}).json()[
        "version"
    ]
    rp3 = c.post(
        f"/api/v1/pedidos/{ped_id}/entrega",
        json={
            "version_esperada": ver_p,
            "punto_encuentro_id": pe_id,
            "inicio": (futuro + timedelta(days=5)).isoformat(),
            "zona_horaria": "America/Argentina/Buenos_Aires",
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "ent-3"},
    )
    assert rp3.status_code == 409

    # Confirmar recepción completa el pedido y pasa el chat a solo lectura (CP-X-04)
    r_fin = c.post(
        f"/api/v1/entregas/{ent_id}/completar",
        json={
            "version_esperada": ver_e,
            "revision_id": rev_id,
            "acuerdo_version": ver_e,
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "fin-1"},
    )
    assert r_fin.status_code == 200
    assert r_fin.json()["estado"] == "completada"

    r_chat_cerrado = c.post(
        f"/api/v1/conversaciones/{conv_id}/mensajes",
        json={"texto": "Mensaje tardío"},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "msg-late"},
    )
    assert r_chat_cerrado.status_code == 409
    assert r_chat_cerrado.json()["code"] == "chat_read_only"

    convs_cerradas = c.get(
        "/api/v1/conversaciones?rol=cliente", headers={"Authorization": "Bearer t-cli"}
    )
    assert convs_cerradas.status_code == 200
    assert convs_cerradas.json()["items"][0]["estado"] == "solo_lectura"
