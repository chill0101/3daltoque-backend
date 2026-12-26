import concurrent.futures
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, text, update

from altoque.adaptadores.persistencia.tablas import (
    aceptaciones_condiciones,
    clientes,
    condiciones_versiones,
    usuario_roles,
    usuarios,
)
from altoque.aplicacion.identidad import (
    Credencial,
    SesionExterna,
    SesionResuelta,
    exigir_admin,
    obtener_actor,
)
from altoque.composicion.app import crear_app
from altoque.dominio.acciones import CATALOGO_ACCIONES
from altoque.dominio.errores import ErrorAplicacion
from altoque.dominio.identidad import Rol
from tests.conftest import configuracion

pytestmark = pytest.mark.integracion


class ResolverFalso:
    def __init__(self, sesiones: dict[str, SesionExterna]) -> None:
        self._sesiones = sesiones

    def resolver(self, credencial: Credencial) -> SesionResuelta | None:
        token = getattr(credencial, "token", getattr(credencial, "valor", ""))
        sesion = self._sesiones.get(token)
        return SesionResuelta(sesion) if sesion else None


def _sembrar_condicion(
    motor, vigente: bool = True, ahora: datetime | None = None
) -> uuid.UUID:
    cid = uuid.uuid4()
    ref = ahora or datetime.now(UTC)
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version=f"v-{cid.hex[:6]}",
                documento_hash="a" * 64,
                referencia_documento="Texto de prueba",
                provisional=True,
                vigente_desde=ref - timedelta(days=2),
                vigente_hasta=None if vigente else ref - timedelta(days=1),
            )
        )
    return cid


def _sembrar_auth_user(motor, auth_id: str, email: str) -> None:
    with motor.begin() as cx:
        cx.execute(
            text(
                "INSERT INTO auth_users (id, name, email, \"emailVerified\") "
                "VALUES (:id, :name, :email, FALSE)"
            ),
            {"id": auth_id, "name": "Persona", "email": email},
        )


def test_alta_consulta_reintento_y_conflictos(motor, url_pruebas: str) -> None:
    cid = _sembrar_condicion(motor, vigente=True)
    cid_vencida = _sembrar_condicion(motor, vigente=False)
    _sembrar_auth_user(motor, "auth-1", "uno@prueba.test")
    ahora = datetime.now(UTC)
    sesion = SesionExterna("auth-1", "uno@prueba.test", False, ahora, ahora + timedelta(days=7))
    app = crear_app(configuracion(url_pruebas), resolver_sesion=ResolverFalso({"tok-1": sesion}))
    cliente = TestClient(app)

    # Condiciones vigentes pública
    cond_resp = cliente.get("/api/v1/condiciones/vigentes")
    assert cond_resp.status_code == 200
    assert [i["id"] for i in cond_resp.json()["items"]] == [str(cid)]

    # Antes del alta -> 409 profile_setup_required
    prev = cliente.get("/api/v1/identidad/perfil", headers={"Authorization": "Bearer tok-1"})
    assert prev.status_code == 409
    assert prev.json()["code"] == "profile_setup_required"

    # Intento de elegir rol -> 422
    extra = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid), "rol": "administrador"},
        headers={"Authorization": "Bearer tok-1", "Idempotency-Key": "k-1"},
    )
    assert extra.status_code == 422

    # Falta Idempotency-Key -> 422
    sin_clave = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid)},
        headers={"Authorization": "Bearer tok-1"},
    )
    assert sin_clave.status_code == 422

    # Condiciones no vigentes -> 422
    venc = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid_vencida)},
        headers={"Authorization": "Bearer tok-1", "Idempotency-Key": "k-v"},
    )
    assert venc.status_code == 422

    # Alta válida -> 201 con solo rol cliente
    alta = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid)},
        headers={"Authorization": "Bearer tok-1", "Idempotency-Key": "k-1"},
    )
    assert alta.status_code == 201
    assert alta.json()["roles"] == ["cliente"]
    assert alta.json()["correo_verificado"] is False

    # Reintento misma clave mismo contenido -> 200 mismo usuario
    reintento = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid)},
        headers={"Authorization": "Bearer tok-1", "Idempotency-Key": "k-1"},
    )
    assert reintento.status_code == 200
    assert reintento.json()["usuario_id"] == alta.json()["usuario_id"]

    # Reutilización de clave con otro contenido -> 409 idempotency_conflict
    conflicto = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid_vencida)},
        headers={"Authorization": "Bearer tok-1", "Idempotency-Key": "k-1"},
    )
    assert conflicto.status_code == 409
    assert conflicto.json()["code"] == "idempotency_conflict"

    # GET perfil -> 200
    perfil = cliente.get("/api/v1/identidad/perfil", headers={"Authorization": "Bearer tok-1"})
    assert perfil.status_code == 200
    assert perfil.json()["usuario_id"] == alta.json()["usuario_id"]
    assert set(perfil.json()["acciones_permitidas"]) <= CATALOGO_ACCIONES

    # Cuenta bloqueada -> 403 action_forbidden
    with motor.begin() as cx:
        cx.execute(
            update(usuarios)
            .where(usuarios.c.identidad_externa_id == "auth-1")
            .values(estado="bloqueada")
        )
    bloq = cliente.get("/api/v1/identidad/perfil", headers={"Authorization": "Bearer tok-1"})
    assert bloq.status_code == 403
    assert bloq.json()["code"] == "action_forbidden"


def test_alta_simultanea_crea_una_sola_cuenta(motor, url_pruebas: str) -> None:
    cid = _sembrar_condicion(motor, vigente=True)
    _sembrar_auth_user(motor, "auth-conc", "conc@prueba.test")
    ahora = datetime.now(UTC)
    sesion = SesionExterna("auth-conc", "conc@prueba.test", True, ahora, ahora + timedelta(days=7))
    app = crear_app(configuracion(url_pruebas), resolver_sesion=ResolverFalso({"tok-c": sesion}))

    def enviar() -> int:
        with TestClient(app) as c:
            return c.post(
                "/api/v1/identidad/perfil",
                json={"condiciones_version_id": str(cid)},
                headers={"Authorization": "Bearer tok-c", "Idempotency-Key": "k-conc"},
            ).status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        resultados = sorted(pool.map(lambda _: enviar(), range(2)))

    assert resultados in ([200, 201], [200, 200])
    with motor.connect() as cx:
        assert cx.execute(select(func.count()).select_from(usuarios)).scalar_one() == 1
        assert cx.execute(select(func.count()).select_from(usuario_roles)).scalar_one() == 1
        assert cx.execute(select(func.count()).select_from(clientes)).scalar_one() == 1
        assert (
            cx.execute(select(func.count()).select_from(aceptaciones_condiciones)).scalar_one() == 1
        )


def test_guarda_admin_ocho_horas_y_capacidad(motor, url_pruebas: str, reloj) -> None:
    ahora = reloj.ahora()
    cid = _sembrar_condicion(motor, vigente=True, ahora=ahora)
    _sembrar_auth_user(motor, "auth-adm", "adm@prueba.test")
    sesion_ok = SesionExterna("auth-adm", "adm@prueba.test", True, ahora, ahora + timedelta(days=7))
    app = crear_app(configuracion(url_pruebas), resolver_sesion=ResolverFalso({"tok-a": sesion_ok}))
    app.state.reloj.fijar(ahora)
    cliente = TestClient(app)
    resp = cliente.post(
        "/api/v1/identidad/perfil",
        json={"condiciones_version_id": str(cid)},
        headers={"Authorization": "Bearer tok-a", "Idempotency-Key": "k-adm"},
    )
    assert resp.status_code == 201
    uid = uuid.UUID(resp.json()["usuario_id"])
    with motor.begin() as cx:
        cx.execute(
            insert(usuario_roles).values(
                usuario_id=uid, rol=Rol.ADMINISTRADOR.value, otorgado_en=ahora
            )
        )
        cx.execute(
            update(usuarios).where(usuarios.c.id == uid).values(capacidades_admin=["soporte"])
        )

    actor = obtener_actor(sesion_ok, app.state.cuentas)
    perfil_adm = cliente.get("/api/v1/identidad/perfil", headers={"Authorization": "Bearer tok-a"})
    assert perfil_adm.status_code == 200
    acciones_adm = set(perfil_adm.json()["acciones_permitidas"])
    assert acciones_adm <= CATALOGO_ACCIONES
    assert "aprobar_reapertura" in acciones_adm
    assert "consultar_reportes" not in acciones_adm
    exigir_admin(actor, reloj, "soporte")
    with pytest.raises(ErrorAplicacion) as err_cap:
        exigir_admin(actor, reloj, "reportes")
    assert err_cap.value.code == "action_forbidden"

    reloj.avanzar(timedelta(hours=8))
    with pytest.raises(ErrorAplicacion) as err_8h:
        exigir_admin(actor, reloj, "soporte")
    assert err_8h.value.code == "reauthentication_required"
