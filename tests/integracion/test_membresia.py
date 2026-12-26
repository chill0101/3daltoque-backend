import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text, update

from altoque.adaptadores.persistencia.tablas import (
    casos_soporte,
    condiciones_versiones,
    configuraciones_versiones,
    cuentas_pago,
    materiales,
    pagos,
    periodos_membresia,
    planes_membresia_versiones,
    ubicaciones,
    usuario_roles,
    usuarios,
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


def test_ciclo_membresia_habilitacion_fundador_webhook_y_devolucion(
    motor, url_pruebas: str
) -> None:
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    mat_id = uuid.uuid4()
    cfg_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    secreto = "w" * 32
    valores = {
        "importe": "10000.00",
        "moneda": "ARS",
        "duracion_dias": 30,
        "prueba_dias": 30,
        "fundador_dias": 90,
        "cupo_fundador": 1,
    }
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="v-mem",
                documento_hash="c" * 64,
                referencia_documento="Demo",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
            )
        )
        cx.execute(insert(materiales).values(id=mat_id, codigo="PLA", nombre="PLA", activo=True))
        cx.execute(
            insert(configuraciones_versiones).values(
                id=cfg_id,
                dominio="membresia",
                numero=1,
                valores=valores,
                motivo="init",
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
                condiciones=valores,
                configuracion_version_id=cfg_id,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(cuentas_pago).values(
                id=uuid.uuid4(),
                proveedor="mercadopago",
                ambiente_proveedor="sandbox",
                cuenta_externa_id="demo",
                credenciales_ref="env:MP",
                creado_en=ahora,
                estado="activa",
            )
        )
        for aid, em in (("m-nover", "nv@p.test"), ("m1", "m1@p.test"), ("adm", "adm@p.test")):
            cx.execute(
                text(
                    'INSERT INTO auth_users (id, name, email, "emailVerified") '
                    "VALUES (:id, :id, :em, TRUE)"
                ),
                {"id": aid, "em": em},
            )

    sesiones = {
        "t-nv": SesionExterna("m-nover", "nv@p.test", False, ahora, ahora + timedelta(days=7)),
        "t-m1": SesionExterna("m1", "m1@p.test", True, ahora, ahora + timedelta(days=7)),
        "t-adm": SesionExterna("adm", "adm@p.test", True, ahora, ahora + timedelta(days=7)),
    }
    cfg = Configuracion(entorno="prueba", database_url=url_pruebas, cursor_secret=secreto)
    app = crear_app(cfg, resolver_sesion=ResolverFalso(sesiones))
    app.state.reloj.fijar(ahora)
    c = TestClient(app)

    # Alta usuarios y maker m1
    for tok, k in (("t-nv", "a1"), ("t-m1", "a2"), ("t-adm", "a3")):
        r = c.post(
            "/api/v1/identidad/perfil",
            json={"condiciones_version_id": str(cid)},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": k},
        )
        assert r.status_code == 201
        if tok == "t-adm":
            adm_uid = uuid.UUID(r.json()["usuario_id"])
            with motor.begin() as cx:
                cx.execute(
                    insert(usuario_roles).values(
                        usuario_id=adm_uid, rol="administrador", otorgado_en=ahora
                    )
                )
                cx.execute(
                    update(usuarios)
                    .where(usuarios.c.id == adm_uid)
                    .values(capacidades_admin=["soporte"])
                )
        elif tok == "t-m1":
            m1_uid = uuid.UUID(r.json()["usuario_id"])

    # Maker sin correo verificado NO puede habilitarse (DC-12)
    c.post(
        "/api/v1/makers/me",
        json={"nombre_publico": "NV"},
        headers={"Authorization": "Bearer t-nv", "Idempotency-Key": "mk-nv"},
    )
    r_nv = c.post(
        "/api/v1/makers/me/habilitacion",
        json={"version_esperada": 1, "confirmar": True},
        headers={"Authorization": "Bearer t-nv", "Idempotency-Key": "hab-nv"},
    )
    assert r_nv.status_code == 403

    # Preparar maker m1 en CABA con impresora + capacidad
    m1 = c.post(
        "/api/v1/makers/me",
        json={"nombre_publico": "Taller 1"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "mk-1"},
    ).json()
    ub_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(ubicaciones).values(
                id=ub_id,
                propietario_id=m1_uid,
                latitud=-34.6037,
                longitud=-58.3816,
                zona_publica="Centro, CABA",
                precision_publica="celda_1km",
                origen="manual",
                confirmada_en=ahora,
                creado_en=ahora,
            )
        )
    c.patch(
        "/api/v1/makers/me",
        json={"version_esperada": 1, "ubicacion_id": str(ub_id)},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "mk-p1"},
    )
    imp_id = c.post(
        "/api/v1/makers/me/impresoras",
        json={"nombre": "P1", "tecnologia": "FDM", "dimensiones_mm": [200, 200, 200]},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "imp-1"},
    ).json()["id"]
    c.put(
        f"/api/v1/makers/me/impresoras/{imp_id}/capacidades",
        json={
            "version_esperada": 1,
            "capacidades": [{"material_id": str(mat_id), "color": "blanco", "disponible": True}],
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "cap-1"},
    )

    hab = c.post(
        "/api/v1/makers/me/habilitacion",
        json={"version_esperada": 2, "confirmar": True},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "hab-1"},
    )
    assert hab.status_code == 200
    assert hab.json()["acceso_comercial"] is True
    inicio_orig = hab.json()["inicio"]

    # Conversión a fundador extiende fin a 90 días conservando inicio original
    fund = c.post(
        f"/api/v1/admin/makers/{m1['id']}/fundador",
        json={"configuracion_version_id": str(cfg_id), "motivo": "primer fundador"},
        headers={"Authorization": "Bearer t-adm", "Idempotency-Key": "f-1"},
    )
    assert fund.status_code == 200
    assert fund.json()["beneficio"] == "fundador"
    assert fund.json()["inicio"] == inicio_orig

    # Con membresía vigente NO se puede renovar (409)
    r_vig = c.post(
        "/api/v1/makers/me/membresia/compras",
        json={"plan_version_id": str(plan_id)},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "cmp-early"},
    )
    assert r_vig.status_code == 409

    # Avanzamos reloj 91 días -> vencida -> nuevo login y ahora puede comprar abono
    app.state.reloj.avanzar(timedelta(days=91))
    futuro = app.state.reloj.ahora()
    sesiones["t-m1"] = SesionExterna("m1", "m1@p.test", True, futuro, futuro + timedelta(days=7))
    sesiones["t-adm"] = SesionExterna("adm", "adm@p.test", True, futuro, futuro + timedelta(days=7))
    cmp_res = c.post(
        "/api/v1/makers/me/membresia/compras",
        json={"plan_version_id": str(plan_id)},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "cmp-1"},
    )
    assert cmp_res.status_code == 201
    compra_id = cmp_res.json()["id"]
    chk = c.post(
        f"/api/v1/compras-membresia/{compra_id}/checkout",
        json={"version_esperada": 1, "canal": "web"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "chk-1"},
    )
    assert chk.status_code == 200

    # Webhook firmado HMAC duplicado concede exactamente un período
    body_bytes = json.dumps({"id": "evt-1", "type": "payment", "data": {"id": compra_id}}).encode()
    sig = hmac.new(secreto.encode(), body_bytes, hashlib.sha256).hexdigest()
    w1 = c.post(
        "/api/v1/webhooks/mercadopago",
        content=body_bytes,
        headers={"Content-Type": "application/json", "X-Signature": sig},
    )
    w2 = c.post(
        "/api/v1/webhooks/mercadopago",
        content=body_bytes,
        headers={"Content-Type": "application/json", "X-Signature": sig},
    )
    assert w1.status_code == 200 and w1.json()["duplicado"] is False
    assert w2.status_code == 200 and w2.json()["duplicado"] is True
    with motor.connect() as cx:
        per_count = cx.execute(
            select(periodos_membresia).where(periodos_membresia.c.compra_id == uuid.UUID(compra_id))
        ).all()
        assert len(per_count) == 1
        pago_row = cx.execute(
            select(pagos).where(pagos.c.compra_id == uuid.UUID(compra_id))
        ).first()
        assert pago_row is not None

    # Devolución total exige caso autorizado vinculado al mismo pago
    caso_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(casos_soporte).values(
                id=caso_id,
                pago_id=pago_row.id,
                tipo="devolucion_abono",
                descripcion="Solicitud revisada",
                estado="autorizado_devolucion",
                version=1,
                creado_en=app.state.reloj.ahora(),
            )
        )
    dev = c.post(
        f"/api/v1/admin/compras-membresia/{compra_id}/devoluciones",
        json={"caso_id": str(caso_id), "motivo": "reembolso aprobado"},
        headers={"Authorization": "Bearer t-adm", "Idempotency-Key": "dev-1"},
    )
    assert dev.status_code == 200
    assert dev.json()["estado"] == "confirmado"
    mem_post = c.get("/api/v1/makers/me/membresia", headers={"Authorization": "Bearer t-m1"})
    assert mem_post.json()["acceso_comercial"] is False
