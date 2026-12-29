import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text

from altoque.adaptadores.persistencia.tablas import (
    archivos,
    capacidades_impresora,
    condiciones_versiones,
    impresoras,
    materiales,
    membresias_maker,
    pedidos,
    periodos_membresia,
    productos_maker,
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


def _setup_maker_y_cliente(motor, url_pruebas: str):
    ahora = datetime.now(UTC)
    cid = uuid.uuid4()
    mat_id = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(condiciones_versiones).values(
                id=cid,
                documento_tipo="terminos_de_uso",
                documento_version="v-cat",
                documento_hash="e" * 64,
                referencia_documento="Demo",
                provisional=True,
                vigente_desde=ahora - timedelta(days=1),
            )
        )
        cx.execute(insert(materiales).values(id=mat_id, codigo="PLA", nombre="PLA", activo=True))
        for aid in ("cli", "m1"):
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
    }
    app = crear_app(
        Configuracion(entorno="prueba", database_url=url_pruebas, cursor_secret="s" * 32),
        resolver_sesion=ResolverFalso(sesiones),
    )
    app.state.reloj.fijar(ahora)
    c = TestClient(app)

    uids: dict[str, uuid.UUID] = {}
    for aid in ("cli", "m1"):
        r = c.post(
            "/api/v1/identidad/perfil",
            json={"condiciones_version_id": str(cid)},
            headers={"Authorization": f"Bearer t-{aid}", "Idempotency-Key": f"a-{aid}"},
        )
        assert r.status_code == 201
        uids[aid] = uuid.UUID(r.json()["usuario_id"])

    mk = c.post(
        "/api/v1/makers/me",
        json={"nombre_publico": "Maker Catálogo"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "mk-m1"},
    ).json()
    mk_id = uuid.UUID(mk["id"])
    ub_id = uuid.uuid4()
    mem_id = uuid.uuid4()
    imp_id = uuid.uuid4()
    fotos_ids: list[str] = []
    with motor.begin() as cx:
        cx.execute(
            insert(ubicaciones).values(
                id=ub_id,
                propietario_id=uids["m1"],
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
                "UPDATE makers SET ubicacion_id=:ub, estado='habilitado', disponible=TRUE "
                "WHERE id=:mk"
            ),
            {"ub": ub_id, "mk": mk_id},
        )
        cx.execute(
            insert(impresoras).values(
                id=imp_id,
                maker_id=mk_id,
                nombre="Prusa MK4",
                tecnologia="FDM",
                dimension_x_mm=Decimal("250"),
                dimension_y_mm=Decimal("210"),
                dimension_z_mm=Decimal("220"),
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
                clave_origen="pr-m1",
                inicio_en=ahora - timedelta(days=1),
                fin_en=ahora + timedelta(days=30),
                modo="simulado",
                entorno_aplicacion="prueba",
                estado="vigente",
                creado_en=ahora,
            )
        )
        for i in range(6):
            fid = uuid.uuid4()
            cx.execute(
                insert(archivos).values(
                    id=fid,
                    propietario_id=uids["m1"],
                    finalidad="portfolio",
                    nombre_original=f"img-{i}.png",
                    mime_declarado="image/png",
                    mime_detectado="image/png",
                    tamano_bytes=1024,
                    checksum=f"{i}" * 64,
                    proveedor_almacenamiento="local",
                    storage_key=f"demo/img-{i}.png",
                    version_objeto="v1",
                    estado="habilitado",
                    creado_en=ahora,
                )
            )
            fotos_ids.append(str(fid))
    return app, c, uids, mk_id, fotos_ids, ahora


def test_portfolio_limite_fotos_y_crud(motor, url_pruebas: str) -> None:
    _, c, _, mk_id, fotos_ids, _ = _setup_maker_y_cliente(motor, url_pruebas)

    # F04: más de 5 fotos debe rechazarse
    r_fail = c.post(
        "/api/v1/makers/me/portfolio",
        json={
            "titulo": "Excede",
            "descripcion": "Seis fotos",
            "archivo_ids": fotos_ids[:6],
            "estado": "publicado",
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "port-fail"},
    )
    assert r_fail.status_code == 422

    r_ok = c.post(
        "/api/v1/makers/me/portfolio",
        json={
            "titulo": "Soporte monitor",
            "descripcion": "Impreso en PLA negro",
            "archivo_ids": fotos_ids[:5],
            "estado": "publicado",
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "port-ok"},
    )
    assert r_ok.status_code == 201
    port_id = r_ok.json()["id"]

    r_pub = c.get(f"/api/v1/makers/{mk_id}/portfolio")
    assert r_pub.status_code == 200
    assert len(r_pub.json()["items"]) == 1
    assert r_pub.json()["items"][0]["id"] == port_id

    r_patch = c.patch(
        f"/api/v1/makers/me/portfolio/{port_id}",
        json={"version_esperada": 1, "titulo": "Soporte monitor V2"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "port-patch"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["version"] == 2

    r_del = c.delete(
        f"/api/v1/makers/me/portfolio/{port_id}?version_esperada=2",
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "port-del"},
    )
    assert r_del.status_code == 204
    assert c.get(f"/api/v1/makers/{mk_id}/portfolio").json()["items"] == []


def test_catalogo_orden_rutas_borrador_90d_y_pedido_directo_idempotente(
    motor, url_pruebas: str
) -> None:
    app, c, uids, mk_id, fotos_ids, ahora = _setup_maker_y_cliente(motor, url_pruebas)

    payload_base = {
        "titulo": "Llavero articulado",
        "descripcion": "Modelo listo para imprimir",
        "material": "PLA",
        "color": "Negro",
        "dimensiones_mm": [50, 20, 10],
        "precio_unitario": "2500.00",
        "moneda": "ARS",
        "cantidad_minima": 1,
        "cantidad_maxima": 10,
        "plazo": {"cantidad": 2, "unidad": "dias_corridos"},
        "condiciones": "Retiro en CABA",
        "archivo_ids": fotos_ids[:2],
    }

    r_prod = c.post(
        "/api/v1/makers/me/productos",
        json=payload_base,
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "prod-1"},
    )
    assert r_prod.status_code == 201
    prod_id = r_prod.json()["id"]

    # Verificar que /makers/me/productos no colisiona con /makers/{id}/productos
    r_mios = c.get(
        "/api/v1/makers/me/productos",
        headers={"Authorization": "Bearer t-m1"},
    )
    assert r_mios.status_code == 200
    assert any(p["id"] == prod_id for p in r_mios.json()["items"])

    # Borrador no visible públicamente
    r_pub_vacio = c.get(f"/api/v1/makers/{mk_id}/productos")
    assert r_pub_vacio.status_code == 200
    assert r_pub_vacio.json()["items"] == []

    # Borrador >90 días oculto en listado de borradores
    r_old = c.post(
        "/api/v1/makers/me/productos",
        json={**payload_base, "titulo": "Borrador viejo"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "prod-old"},
    )
    old_id = uuid.UUID(r_old.json()["id"])
    with motor.begin() as cx:
        cx.execute(
            text("UPDATE productos_maker SET creado_en=:f, actualizado_en=:f WHERE id=:id"),
            {"f": ahora - timedelta(days=95), "id": old_id},
        )
    r_mios_filtrados = c.get(
        "/api/v1/makers/me/productos",
        headers={"Authorization": "Bearer t-m1"},
    )
    ids_mios = [p["id"] for p in r_mios_filtrados.json()["items"]]
    assert prod_id in ids_mios
    assert str(old_id) not in ids_mios

    # Publicar producto
    r_pub_accion = c.post(
        f"/api/v1/makers/me/productos/{prod_id}/publicacion",
        json={"version_esperada": 1, "accion": "publicar"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "prod-pub"},
    )
    assert r_pub_accion.status_code == 200
    assert r_pub_accion.json()["estado"] == "publicado"

    # Detalle público expone material y archivo_ids asociados
    r_det_pub = c.get(f"/api/v1/productos/{prod_id}")
    assert r_det_pub.status_code == 200
    assert r_det_pub.json()["material"] == "PLA"
    assert r_det_pub.json()["archivo_ids"] == fotos_ids[:2]

    # Autocompra prohibida (403)
    r_self = c.post(
        f"/api/v1/productos/{prod_id}/pedidos",
        json={
            "version_esperada": 1,
            "cantidad": 2,
            "acepta_condiciones": True,
        },
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "ped-self"},
    )
    assert r_self.status_code == 403

    # Ubicación cliente fuera de CABA rechazada (422)
    ub_cli_out = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(ubicaciones).values(
                id=ub_cli_out,
                propietario_id=uids["cli"],
                latitud=-34.9205,
                longitud=-57.9536,
                zona_publica="La Plata",
                precision_publica="celda_1km",
                origen="manual",
                confirmada_en=ahora,
                creado_en=ahora,
            )
        )
        cx.execute(
            text("UPDATE clientes SET ubicacion_id=:ub WHERE usuario_id=:u"),
            {"ub": ub_cli_out, "u": uids["cli"]},
        )
    r_out = c.post(
        f"/api/v1/productos/{prod_id}/pedidos",
        json={
            "version_esperada": 1,
            "cantidad": 2,
            "acepta_condiciones": True,
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "ped-out"},
    )
    assert r_out.status_code == 422

    # Actualizar cliente a ubicación válida dentro de CABA
    ub_cli_ok = uuid.uuid4()
    with motor.begin() as cx:
        cx.execute(
            insert(ubicaciones).values(
                id=ub_cli_ok,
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
            text("UPDATE clientes SET ubicacion_id=:ub WHERE usuario_id=:u"),
            {"ub": ub_cli_ok, "u": uids["cli"]},
        )

    # Pedido directo válido
    r_ped = c.post(
        f"/api/v1/productos/{prod_id}/pedidos",
        json={
            "version_esperada": 1,
            "cantidad": 2,
            "acepta_condiciones": True,
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "ped-dir-1"},
    )
    assert r_ped.status_code == 201
    ped_id = r_ped.json()["id"]
    assert r_ped.json()["total"] == "5000.00"

    # Pausar y modificar el producto luego del pedido
    r_pausa = c.post(
        f"/api/v1/makers/me/productos/{prod_id}/publicacion",
        json={"version_esperada": 1, "accion": "pausar"},
        headers={"Authorization": "Bearer t-m1", "Idempotency-Key": "prod-pausa"},
    )
    assert r_pausa.status_code == 200

    # Reintento idempotente recupera el mismo pedido aun con el producto pausado
    r_retry = c.post(
        f"/api/v1/productos/{prod_id}/pedidos",
        json={
            "version_esperada": 1,
            "cantidad": 2,
            "acepta_condiciones": True,
        },
        headers={"Authorization": "Bearer t-cli", "Idempotency-Key": "ped-dir-1"},
    )
    assert r_retry.status_code == 201
    assert r_retry.json()["id"] == ped_id

    with motor.begin() as cx:
        cant = cx.execute(select(pedidos.c.id)).all()
        assert len(cant) == 1
        est_prod = cx.execute(
            select(productos_maker.c.estado).where(productos_maker.c.id == uuid.UUID(prod_id))
        ).scalar_one()
        assert est_prod == "pausado"
    assert app is not None
