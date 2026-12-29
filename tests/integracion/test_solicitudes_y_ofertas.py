import concurrent.futures
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, text

from altoque.adaptadores.persistencia.tablas import (
    analisis_archivos,
    archivos,
    capacidades_impresora,
    condiciones_versiones,
    impresoras,
    makers,
    materiales,
    membresias_maker,
    pedidos,
    periodos_membresia,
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


def test_flujo_solicitud_matching_ofertas_contraoferta_y_aceptacion_atomica(
    motor, url_pruebas: str
) -> None:
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    mat_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="v-sol",
                documento_hash="d" * 64,
                referencia_documento="Demo",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
            )
        )
        cx.execute(insert(materiales).values(id=mat_id, codigo="PLA", nombre="PLA", activo=True))
        for aid in ("cli", "m1", "m2"):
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
        "t-m2": SesionExterna("m2", "m2@p.test", True, ahora, ahora + timedelta(days=7)),
    }
    app = crear_app(
        Configuracion(entorno="prueba", database_url=url_pruebas, cursor_secret="s" * 32),
        resolver_sesion=ResolverFalso(sesiones),
    )
    app.state.reloj.fijar(ahora)
    c = TestClient(app)

    uids: dict[str, uuid.UUID] = {}
    for aid in ("cli", "m1", "m2"):
        r = c.post(
            "/api/v1/identidad/perfil",
            json={"condiciones_version_id": str(cid)},
            headers={"Authorization": f"Bearer t-{aid}", "Idempotency-Key": f"a-{aid}"},
        )
        uids[aid] = uuid.UUID(r.json()["usuario_id"])

    # Crear 2 makers habilitados en CABA con PLA y membresía vigente
    mk_ids: dict[str, uuid.UUID] = {}
    for idx, aid in enumerate(("m1", "m2")):
        mk = c.post(
            "/api/v1/makers/me",
            json={"nombre_publico": f"Maker {aid}"},
            headers={"Authorization": f"Bearer t-{aid}", "Idempotency-Key": f"mk-{aid}"},
        ).json()
        mk_ids[aid] = uuid.UUID(mk["id"])
        ub_id = uuid.uuid4()
        mem_id = uuid.uuid4()
        imp_id = uuid.uuid4()
        with motor.begin() as cx:
            cx.execute(
                insert(ubicaciones).values(
                    id=ub_id,
                    propietario_id=uids[aid],
                    latitud=-34.6037 + idx * 0.005,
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
                    "UPDATE makers SET ubicacion_id=:ub, estado='habilitado', "
                    "disponible=TRUE WHERE id=:mk"
                ),
                {"ub": ub_id, "mk": mk_ids[aid]},
            )
            cx.execute(
                insert(impresoras).values(
                    id=imp_id,
                    maker_id=mk_ids[aid],
                    nombre="P1",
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
                insert(membresias_maker).values(
                    id=mem_id,
                    maker_id=mk_ids[aid],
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
                    clave_origen=f"pr-{aid}",
                    inicio_en=ahora,
                    fin_en=ahora + timedelta(days=30),
                    modo="simulado",
                    entorno_aplicacion="prueba",
                    estado="vigente",
                    creado_en=ahora,
                )
            )

    # Ubicación cliente en CABA y archivo STL analizado (8000 mm3 = 8 cm3)
    ub_cli = uuid.uuid4()
    arch_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(ubicaciones).values(
                id=ub_cli,
                propietario_id=uids["cli"],
                latitud=-34.6037,
                longitud=-58.3816,
                zona_publica="CABA",
                origen="manual",
                confirmada_en=ahora,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(archivos).values(
                id=arch_id,
                propietario_id=uids["cli"],
                finalidad="solicitud",
                nombre_original="cubo.stl",
                mime_declarado="model/stl",
                mime_detectado="model/stl",
                tamano_bytes=684,
                checksum="e" * 64,
                proveedor_almacenamiento="local",
                storage_key="k-cubo",
                version_objeto="v1",
                estado="habilitado",
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(analisis_archivos).values(
                id=uuid.uuid4(),
                archivo_id=arch_id,
                analizador="altoque-stl",
                version_analizador="1.0",
                estado="completado",
                unidad_declarada="mm",
                dimension_x_mm=Decimal("20"),
                dimension_y_mm=Decimal("20"),
                dimension_z_mm=Decimal("20"),
                volumen_geometrico_mm3=Decimal("8000"),
                advertencias=[],
                creado_en=ahora,
            )
        )

    # F05: Crear solicitud + F06: Estimación PD-03 + F05: Enviar (invita a m1 y m2)
    sol = c.post(
        "/api/v1/solicitudes",
        json={
            "archivo_id": str(arch_id),
            "unidad": "mm",
            "material_id": str(mat_id),
            "cantidad": 2,
            "descripcion": "Soporte de sensor 20mm",
            "ubicacion_id": str(ub_cli),
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "sol-1"},
    )
    assert sol.status_code == 201
    sol_id = sol.json()["id"]

    sol_det = c.get(f"/api/v1/solicitudes/{sol_id}", headers={"Authorization": "Bearer t-cli"})
    assert sol_det.status_code == 200
    assert sol_det.json()["id"] == sol_id
    assert sol_det.json()["archivo_id"] is not None
    assert sol_det.json()["version"] == 1

    est = c.get(
        f"/api/v1/solicitudes/{sol_id}/estimacion", headers={"Authorization": "Bearer t-cli"}
    )
    assert est.status_code == 200
    assert est.json()["estado"] == "disponible"

    env = c.post(
        f"/api/v1/solicitudes/{sol_id}/enviar",
        json={"version_esperada": 1},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "env-1"},
    )
    assert env.status_code == 200
    assert env.json()["invitados_count"] == 2

    invs_m1 = c.get("/api/v1/makers/me/invitaciones", headers={"Authorization": "Bearer t-m1"})
    assert invs_m1.status_code == 200
    assert invs_m1.json()["items"][0]["archivo_id"] == sol_det.json()["archivo_id"]

    # F07: Búsqueda pública devuelve 2 makers dentro de CABA y rechaza fuera de CABA
    busq_ok = c.get("/api/v1/makers", params={"lat": -34.6037, "lon": -58.3816})
    assert busq_ok.status_code == 200
    assert len(busq_ok.json()["items"]) == 2
    assert c.get("/api/v1/makers", params={"lat": -34.9205, "lon": -57.9536}).status_code == 422

    # F09: m1 y m2 presentan ofertas; cliente contraoferta a m1; m1 acepta -> v2
    of1 = c.post(
        f"/api/v1/solicitudes/{sol_id}/ofertas",
        json={
            "solicitud_version": 1,
            "precio_total": "12000.00",
            "moneda": "ARS",
            "plazo": {"cantidad": 3, "unidad": "dias_corridos"},
            "condiciones": "Entrega en nodo amigo CABA",
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "of-m1"},
    )
    assert of1.status_code == 201
    of2 = c.post(
        f"/api/v1/solicitudes/{sol_id}/ofertas",
        json={
            "solicitud_version": 1,
            "precio_total": "11000.00",
            "moneda": "ARS",
            "plazo": {"cantidad": 4, "unidad": "dias_corridos"},
            "condiciones": "Sin postprocesado",
        },
        headers={"Authorization": "Bearer t-m2", "Idempotency-Key": "of-m2"},
    )
    assert of2.status_code == 201

    prop = c.post(
        f"/api/v1/ofertas/{of1.json()['id']}/propuestas-cambio",
        json={
            "oferta_version": 1,
            "precio_total": "10500.00",
            "plazo": {"cantidad": 3, "unidad": "dias_corridos"},
            "observacion": "Ajuste por 2 unidades",
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "pr-1"},
    )
    assert prop.status_code == 201
    inv_mk1 = c.get(
        "/api/v1/makers/me/invitaciones", headers={"Authorization": "Bearer t-m1"}
    ).json()["items"]
    inv_con_of = next(x for x in inv_mk1 if x.get("oferta", {}).get("id") == of1.json()["id"])
    assert inv_con_of["oferta"]["version"] == 1
    assert len(inv_con_of["propuestas_cambio"]) == 1
    assert inv_con_of["propuestas_cambio"][0]["id"] == prop.json()["id"]
    assert inv_con_of["propuestas_cambio"][0]["estado"] == "pendiente"
    res_prop = c.post(
        f"/api/v1/propuestas-cambio/{prop.json()['id']}/resolucion",
        json={"version_esperada": 1, "decision": "aceptar"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "rp-1"},
    )
    assert res_prop.status_code == 200
    assert res_prop.json()["version_resultante"] == 2

    # CP-X-02: aceptar con versión vieja (1) -> 409 version_conflict
    vieja = c.post(
        f"/api/v1/ofertas/{of1.json()['id']}/aceptar",
        json={"version_esperada": 1},
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "ac-vieja"},
    )
    assert vieja.status_code == 409
    assert vieja.json()["code"] == "version_conflict"

    # CP-X-01: aceptación concurrente de of1 y of2 -> exactamente UN pedido creado
    def aceptar(of_id: str, ver: int, k: str) -> int:
        with TestClient(app) as tc:
            return tc.post(
                f"/api/v1/ofertas/{of_id}/aceptar",
                json={"version_esperada": ver},
                headers={"Authorization": "Bearer t-cli", "Idempotency-Key": k},
            ).status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(aceptar, of1.json()["id"], 2, "ac-1")
        f2 = pool.submit(aceptar, of2.json()["id"], 1, "ac-2")
        codigos = sorted([f1.result(), f2.result()])
    assert codigos == [200, 409]
    with motor.connect() as cx:
        assert cx.execute(select(func.count()).select_from(pedidos)).scalar_one() == 1


def test_perf01_busqueda_50_makers_caba(motor, url_pruebas: str) -> None:
    ahora = datetime.now(UTC)
    mat_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(insert(materiales).values(id=mat_id, codigo="PETG", nombre="PETG", activo=True))
        for i in range(50):
            aid = f"perf-{i}"
            uid = uuid.uuid4()
            ub_id = uuid.uuid4()
            mk_id = uuid.uuid4()
            mem_id = uuid.uuid4()
            imp_id = uuid.uuid4()
            cx.execute(
                text(
                    'INSERT INTO auth_users (id, name, email, "emailVerified") '
                    "VALUES (:id, :id, :em, TRUE)"
                ),
                {"id": aid, "em": f"{aid}@p.test"},
            )
            cx.execute(
                text(
                    "INSERT INTO usuarios (id, identidad_externa_id, email, email_normalizado, "
                    "estado, preferencias_avisos, capacidades_admin, creado_en, actualizado_en) "
                    "VALUES (:uid, :aid, :em, :em, 'activa', '{}', '[]', :ahora, :ahora)"
                ),
                {"uid": uid, "aid": aid, "em": f"{aid}@p.test", "ahora": ahora},
            )
            cx.execute(
                insert(ubicaciones).values(
                    id=ub_id,
                    propietario_id=uid,
                    latitud=-34.60 + (i % 10) * 0.004,
                    longitud=-58.42 + (i // 10) * 0.006,
                    zona_publica="CABA",
                    precision_publica="celda_1km",
                    origen="manual",
                    confirmada_en=ahora,
                    creado_en=ahora,
                )
            )
            cx.execute(
                insert(makers).values(
                    id=mk_id,
                    usuario_id=uid,
                    ubicacion_id=ub_id,
                    nombre_publico=f"Maker Perf {i}",
                    disponible=True,
                    estado="habilitado",
                    creado_en=ahora,
                )
            )
            cx.execute(
                insert(impresoras).values(
                    id=imp_id,
                    maker_id=mk_id,
                    nombre="P1",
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
                    clave_origen=f"perf-pr-{i}",
                    inicio_en=ahora,
                    fin_en=ahora + timedelta(days=30),
                    modo="simulado",
                    entorno_aplicacion="prueba",
                    estado="vigente",
                    creado_en=ahora,
                )
            )

    app = crear_app(
        Configuracion(entorno="prueba", database_url=url_pruebas, cursor_secret="p" * 32),
        resolver_sesion=ResolverFalso({}),
    )
    app.state.reloj.fijar(ahora)
    tiempos: list[float] = []

    def consultar() -> float:
        t0 = time.perf_counter()
        with TestClient(app) as tc:
            r = tc.get(
                "/api/v1/makers",
                params={"lat": -34.6037, "lon": -58.41, "material_id": str(mat_id), "limit": 50},
            )
            assert r.status_code == 200
            assert len(r.json()["items"]) == 50
        return time.perf_counter() - t0

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        tiempos = list(pool.map(lambda _: consultar(), range(10)))
    tiempos.sort()
    p95 = tiempos[int(len(tiempos) * 0.95) - 1]
    assert p95 < 2.0, f"PERF-01 p95={p95:.3f}s supera 2s"
