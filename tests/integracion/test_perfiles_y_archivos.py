import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, text

from altoque.adaptadores.persistencia.tablas import (
    condiciones_versiones,
    invitaciones_maker,
    materiales,
    rondas_busqueda,
    solicitud_versiones,
    solicitudes,
    ubicaciones,
)
from altoque.aplicacion.identidad import Credencial, SesionExterna, SesionResuelta
from altoque.composicion.app import crear_app
from altoque.composicion.config import Configuracion
from altoque.dominio.archivos import analizar_stl

pytestmark = pytest.mark.integracion

FIXTURES = Path(__file__).parents[3] / "docs-hidden-vigente" / "docs" / "pruebas" / "fixtures"


class ResolverFalso:
    def __init__(self, sesiones: dict[str, SesionExterna]) -> None:
        self._sesiones = sesiones

    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        token = getattr(credencial, "token", getattr(credencial, "valor", ""))
        sesion = self._sesiones.get(token)
        return SesionResuelta(sesion) if sesion else None


def _setup_usuario(
    motor, cliente: TestClient, auth_id: str, email: str, cid: uuid.UUID
) -> uuid.UUID:
    with motor.begin() as cx:
        cx.execute(
            text(
                'INSERT INTO auth_users (id, name, email, "emailVerified") '
                "VALUES (:id, :name, :email, TRUE)"
            ),
            {"id": auth_id, "name": email.split("@")[0], "email": email},
        )
    r = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid)},
        headers={"Authorization": f"Bearer tok-{auth_id}", "Idempotency-Key": f"k-{auth_id}"},
    )
    assert r.status_code == 201
    return uuid.UUID(r.json()["usuario_id"])


def test_analizador_stl_fixtures_reales() -> None:
    cubo = (FIXTURES / "cubo-20mm.stl").read_bytes()
    res_ok = analizar_stl(cubo)
    assert res_ok.estado == "completado"
    assert res_ok.malla_cerrada is True
    assert float(res_ok.volumen_mm3) == pytest.approx(8000.0, rel=0.02)

    abierto = (FIXTURES / "cubo-abierto.stl").read_bytes()
    res_ab = analizar_stl(abierto)
    assert res_ab.estado == "invalido"
    assert res_ab.malla_cerrada is False
    assert "malla_abierta" in res_ab.advertencias


def test_perfiles_maker_impresoras_y_archivos_e2e(motor, url_pruebas: str, tmp_path: Path) -> None:
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    mat_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="v-test",
                documento_hash="b" * 64,
                referencia_documento="Demo",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
                vigente_hasta=None,
            )
        )
        cx.execute(
            insert(materiales).values(
                id=mat_id, codigo="PLA", nombre="PLA", descripcion="Std", activo=True
            )
        )

    sesiones = {
        "tok-m1": SesionExterna("m1", "m1@prueba.test", True, ahora, ahora + timedelta(days=7)),
        "tok-c1": SesionExterna("c1", "c1@prueba.test", True, ahora, ahora + timedelta(days=7)),
    }
    cfg = Configuracion(
        entorno="prueba",
        database_url=url_pruebas,
        cursor_secret="z" * 32,
        storage_dir=str(tmp_path / "storage"),
        public_api_url="http://testserver",
    )
    app = crear_app(cfg, resolver_sesion=ResolverFalso(sesiones))
    cliente = TestClient(app)

    uid_m1 = _setup_usuario(motor, cliente, "m1", "m1@prueba.test", cid)
    uid_c1 = _setup_usuario(motor, cliente, "c1", "c1@prueba.test", cid)

    ub_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(ubicaciones).values(
                id=ub_id,
                propietario_id=uid_m1,
                latitud=-34.60370,
                longitud=-58.38160,
                zona_publica="San Nicolás, CABA",
                precision_publica="celda_1km",
                origen="manual",
                confirmada_en=ahora,
                creado_en=ahora,
            )
        )

    # Crear perfil maker conserva cliente y empieza pendiente/no disponible
    m_res = cliente.post(
        "/api/v1/makers/me",
        json={"nombre_publico": "Taller Demo"},
        headers={"Authorization": "Bearer tok-m1", "Idempotency-Key": "mk-1"},
    )
    assert m_res.status_code == 201
    maker_id = m_res.json()["id"]
    assert m_res.json()["estado"] == "pendiente"
    assert m_res.json()["disponible"] is False

    # Perfil público expone zona_mapa (celda 1 km) y oculta la coordenada exacta
    p_res = cliente.patch(
        "/api/v1/makers/me",
        json={"version_esperada": 1, "ubicacion_id": str(ub_id), "descripcion": "Impresión FDM"},
        headers={"Authorization": "Bearer tok-m1", "Idempotency-Key": "mk-p1"},
    )
    assert p_res.status_code == 200
    pub = cliente.get(f"/api/v1/makers/{maker_id}")
    assert pub.status_code == 200
    zm = pub.json()["zona_mapa"]
    assert zm["lado_metros"] == 1000
    assert (zm["latitud"], zm["longitud"]) != (-34.60370, -58.38160)

    # Cliente sin rol maker no puede crear impresoras -> 403
    no_perm = cliente.post(
        "/api/v1/makers/me/impresoras",
        json={"nombre": "X", "tecnologia": "FDM", "dimensiones_mm": [220, 220, 250]},
        headers={"Authorization": "Bearer tok-c1", "Idempotency-Key": "imp-no"},
    )
    assert no_perm.status_code == 403

    # Maker crea impresora y asigna capacidades
    imp = cliente.post(
        "/api/v1/makers/me/impresoras",
        json={"nombre": "Ender Demo", "tecnologia": "FDM", "dimensiones_mm": [220, 220, 250]},
        headers={"Authorization": "Bearer tok-m1", "Idempotency-Key": "imp-1"},
    )
    assert imp.status_code == 201
    imp_id = imp.json()["id"]
    caps = cliente.put(
        f"/api/v1/makers/me/impresoras/{imp_id}/capacidades",
        json={
            "version_esperada": 1,
            "capacidades": [{"material_id": str(mat_id), "color": "negro", "disponible": True}],
        },
        headers={"Authorization": "Bearer tok-m1", "Idempotency-Key": "cap-1"},
    )
    assert caps.status_code == 200
    assert len(caps.json()["capacidades"]) == 1

    # F23: Subida de cubo-20mm.stl firmado, finalización, acceso y denegación a tercero
    stl_bytes = (FIXTURES / "cubo-20mm.stl").read_bytes()
    sha = hashlib.sha256(stl_bytes).hexdigest()
    aut = cliente.post(
        "/api/v1/archivos/autorizaciones",
        json={
            "finalidad": "solicitud",
            "nombre": "cubo-20mm.stl",
            "tipo": "model/stl",
            "tamano_bytes": len(stl_bytes),
        },
        headers={"Authorization": "Bearer tok-c1", "Idempotency-Key": "ar-1"},
    )
    assert aut.status_code == 201
    archivo_id = aut.json()["id"]
    put_parts = urlsplit(aut.json()["url"])
    put_res = cliente.put(f"{put_parts.path}?{put_parts.query}", content=stl_bytes)
    assert put_res.status_code == 200

    fin = cliente.post(
        f"/api/v1/archivos/{archivo_id}/finalizacion",
        json={"sha256": sha, "tamano_bytes": len(stl_bytes)},
        headers={"Authorization": "Bearer tok-c1", "Idempotency-Key": "ar-fin"},
    )
    assert fin.status_code == 200
    assert fin.json()["estado"] == "habilitado"
    assert fin.json()["analisis"]["estado"] == "completado"

    # Tercero no puede obtener acceso -> 404
    ajeno = cliente.get(
        f"/api/v1/archivos/{archivo_id}/acceso",
        headers={"Authorization": "Bearer tok-m1"},
    )
    assert ajeno.status_code == 404

    # Dueño obtiene URL temporal de 300s y descarga bytes idénticos
    acc = cliente.get(
        f"/api/v1/archivos/{archivo_id}/acceso",
        headers={"Authorization": "Bearer tok-c1"},
    )
    assert acc.status_code == 200
    get_parts = urlsplit(acc.json()["url"])
    bajada = cliente.get(f"{get_parts.path}?{get_parts.query}")
    assert bajada.status_code == 200
    assert bajada.content == stl_bytes

    # Maker invitado a una solicitud con este STL sí obtiene acceso
    sol_id = uuid.uuid4()
    ronda_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(solicitudes).values(
                id=sol_id,
                cliente_id=uid_c1,
                version_actual=1,
                estado="enviada",
                creado_en=ahora,
                tipo="cotizacion_stl",
            )
        )
        cx.execute(
            insert(solicitud_versiones).values(
                solicitud_id=sol_id,
                numero=1,
                archivo_stl_id=uuid.UUID(archivo_id),
                material_id=mat_id,
                cantidad=1,
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(rondas_busqueda).values(
                id=ronda_id,
                solicitud_id=sol_id,
                solicitud_version_numero=1,
                numero=1,
                radio_metros=3000,
                limite_makers=5,
                criterios_orden=[],
                estado="activa",
                creado_en=ahora,
            )
        )
        cx.execute(
            insert(invitaciones_maker).values(
                id=uuid.uuid4(),
                ronda_id=ronda_id,
                solicitud_id=sol_id,
                maker_id=uuid.UUID(maker_id),
                estado="pendiente",
                creado_en=ahora,
            )
        )
    acc_inv = cliente.get(
        f"/api/v1/archivos/{archivo_id}/acceso",
        headers={"Authorization": "Bearer tok-m1"},
    )
    assert acc_inv.status_code == 200
    assert "url" in acc_inv.json()
