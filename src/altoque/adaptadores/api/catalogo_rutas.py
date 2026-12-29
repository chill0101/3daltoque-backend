"""Rutas de portfolio del maker (F04) y catálogo de productos / pedido directo (F25)."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, delete, insert, select, update

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.api.membresias_rutas import tiene_acceso_comercial
from altoque.adaptadores.api.paginacion_http import paginar_lista
from altoque.adaptadores.api.perfiles_rutas import _buscar_idempotente, _guardar_idempotente
from altoque.adaptadores.api.solicitudes_rutas import PlazoInput, _plazo_timedelta
from altoque.adaptadores.persistencia.cola import Evento, registrar_evento
from altoque.adaptadores.persistencia.geografia import esta_en_caba
from altoque.adaptadores.persistencia.idempotencia import (
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.adaptadores.persistencia.tablas import (
    archivos,
    clientes,
    condiciones_pedido,
    conversaciones,
    historial_pedidos,
    makers,
    materiales,
    oferta_versiones,
    ofertas,
    participantes_conversacion,
    pedidos,
    portfolio_archivos,
    portfolio_trabajos,
    producto_archivos,
    producto_versiones,
    productos_maker,
    solicitud_versiones,
    solicitudes,
    ubicaciones,
)
from altoque.aplicacion.identidad import Actor, exigir_rol
from altoque.aplicacion.paginacion import CodificadorCursor
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e
from altoque.dominio.dinero import formatear_importe, redondear_importe
from altoque.dominio.identidad import Rol

MAX_FOTOS_PORTFOLIO = 5  # PD-02
MAX_FOTOS_PRODUCTO = 5  # PD-02
DIAS_BORRADOR_PRODUCTO = 90  # PD-12


class PortfolioInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int | None = Field(default=None, ge=1)
    titulo: str = Field(min_length=1)
    descripcion: str = Field(min_length=1)
    archivo_ids: list[uuid.UUID] = Field(default_factory=list)
    estado: str = Field(default="publicado", min_length=1)


class PatchPortfolioInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    titulo: str | None = Field(default=None, min_length=1)
    descripcion: str | None = Field(default=None, min_length=1)
    archivo_ids: list[uuid.UUID] | None = None
    estado: str | None = Field(default=None, min_length=1)


class ProductoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int | None = Field(default=None, ge=1)
    titulo: str = Field(min_length=1)
    descripcion: str = Field(min_length=1)
    material: str = Field(min_length=1)
    color: str = Field(min_length=1)
    dimensiones_mm: list[float] = Field(min_length=3, max_length=3)
    precio_unitario: str = Field(pattern=r"^[0-9]+(?:\.[0-9]{1,2})?$")
    moneda: str = Field(pattern="^[A-Z]{3}$")
    cantidad_minima: int = Field(ge=1)
    cantidad_maxima: int | None = Field(default=None, ge=1)
    plazo: PlazoInput
    condiciones: str = Field(min_length=1)
    archivo_ids: list[uuid.UUID] = Field(default_factory=list)


class PatchProductoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    titulo: str | None = Field(default=None, min_length=1)
    descripcion: str | None = Field(default=None, min_length=1)
    material: str | None = Field(default=None, min_length=1)
    color: str | None = Field(default=None, min_length=1)
    dimensiones_mm: list[float] | None = Field(default=None, min_length=3, max_length=3)
    precio_unitario: str | None = Field(default=None, pattern=r"^[0-9]+(?:\.[0-9]{1,2})?$")
    moneda: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    cantidad_minima: int | None = Field(default=None, ge=1)
    cantidad_maxima: int | None = Field(default=None, ge=1)
    plazo: PlazoInput | None = None
    condiciones: str | None = Field(default=None, min_length=1)
    archivo_ids: list[uuid.UUID] | None = None


class PublicacionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    accion: str = Field(pattern="^(publicar|pausar|retirar)$")


class PedidoDirectoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    cantidad: int = Field(ge=1)
    acepta_condiciones: bool


def _validar_fotos(
    cx: Connection,
    ids: list[uuid.UUID],
    propietario_id: uuid.UUID,
    finalidad_contada: str,
    maximo: int,
) -> dict[uuid.UUID, str]:
    unicos = list(dict.fromkeys(ids))
    if len(unicos) != len(ids):
        raise e.ErrorAplicacion(
            e.VALIDATION_FAILED,
            "No repitas archivos en la misma lista.",
            (e.ErrorDeCampo("archivo_ids", "Hay archivos duplicados."),),
        )
    roles: dict[uuid.UUID, str] = {}
    contadas = 0
    for aid in unicos:
        row = cx.execute(
            select(archivos).where(
                archivos.c.id == aid,
                archivos.c.propietario_id == propietario_id,
                archivos.c.estado == "habilitado",
            )
        ).first()
        if row is None:
            raise e.ErrorAplicacion(
                e.VALIDATION_FAILED,
                "Archivo inválido o no habilitado.",
                (e.ErrorDeCampo("archivo_ids", f"Archivo {aid} no disponible."),),
            )
        roles[aid] = row.finalidad
        if row.finalidad == finalidad_contada or (
            finalidad_contada == "portfolio" and row.finalidad in {"portfolio", "evidencia"}
        ):
            contadas += 1
    if len(unicos) > maximo or contadas > maximo:
        raise e.ErrorAplicacion(
            e.VALIDATION_FAILED,
            f"Se admite un máximo de {maximo} fotos.",
            (e.ErrorDeCampo("archivo_ids", f"Máximo permitido: {maximo} fotos."),),
        )
    return roles


def _serializar_producto(cx: Connection, prod: Any, ver: Any) -> dict[str, Any]:
    mat_nombre = ""
    if ver.material_id is not None:
        mat_row = cx.execute(
            select(materiales.c.nombre).where(materiales.c.id == ver.material_id)
        ).scalar_one_or_none()
        if mat_row:
            mat_nombre = str(mat_row)
    fotos = (
        cx.execute(
            select(producto_archivos.c.archivo_id)
            .where(
                producto_archivos.c.producto_id == prod.id,
                producto_archivos.c.producto_version_numero == ver.numero,
            )
            .order_by(producto_archivos.c.orden)
        )
        .scalars()
        .all()
    )
    return {
        "id": str(prod.id),
        "maker_id": str(prod.maker_id),
        "version": int(ver.numero),
        "estado": prod.estado,
        "titulo": ver.titulo,
        "descripcion": ver.descripcion,
        "material": mat_nombre,
        "color": ver.color,
        "dimensiones_mm": [
            float(ver.dimension_x_mm),
            float(ver.dimension_y_mm),
            float(ver.dimension_z_mm),
        ],
        "precio_unitario": formatear_importe(Decimal(str(ver.precio_unitario))),
        "moneda": ver.moneda,
        "cantidad_minima": int(ver.cantidad_minima),
        "cantidad_maxima": int(ver.cantidad_maxima) if ver.cantidad_maxima else None,
        "plazo": {"cantidad": int(ver.plazo_cantidad), "unidad": ver.plazo_unidad},
        "condiciones": ver.condiciones,
        "archivo_ids": [str(f) for f in fotos],
        "acciones_permitidas": [],
    }


def _serializar_trabajo(cx: Connection, tr: Any) -> dict[str, Any]:
    fotos = (
        cx.execute(
            select(portfolio_archivos.c.archivo_id)
            .where(portfolio_archivos.c.trabajo_id == tr.id, portfolio_archivos.c.activo.is_(True))
            .order_by(portfolio_archivos.c.orden)
        )
        .scalars()
        .all()
    )
    return {
        "id": str(tr.id),
        "maker_id": str(tr.maker_id),
        "titulo": tr.titulo,
        "descripcion": tr.descripcion,
        "estado": tr.estado,
        "version": int(tr.version),
        "archivo_ids": [str(f) for f in fotos],
        "acciones_permitidas": [],
    }


def crear_router_catalogo(
    *,
    motor: Engine,
    deps: DependenciasIdentidad,
    reloj: Reloj,
    codificador: CodificadorCursor,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    # --- F04: Portfolio ---

    @router.get("/makers/{id}/portfolio")
    def listar_portfolio_publico(
        id: uuid.UUID,
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            filas = cx.execute(
                select(portfolio_trabajos)
                .where(
                    portfolio_trabajos.c.maker_id == id,
                    portfolio_trabajos.c.estado == "publicado",
                )
                .order_by(portfolio_trabajos.c.creado_en.desc())
            ).all()
            items = [_serializar_trabajo(cx, f) for f in filas]
            return paginar_lista(
                codificador, items, limit=limit, cursor=cursor, ambito=f"portfolio:{id}"
            )

    @router.post("/makers/me/portfolio")
    def crear_portfolio(
        datos: PortfolioInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "crear_portfolio", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if mk is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil maker no existe.")
            _validar_fotos(
                cx, datos.archivo_ids, actor.cuenta.usuario_id, "portfolio", MAX_FOTOS_PORTFOLIO
            )
            ahora = reloj.ahora()
            tr_id = uuid.uuid4()
            cx.execute(
                insert(portfolio_trabajos).values(
                    id=tr_id,
                    maker_id=mk.id,
                    titulo=datos.titulo,
                    descripcion=datos.descripcion,
                    version=1,
                    estado=datos.estado,
                    publicado_en=ahora if datos.estado == "publicado" else None,
                    creado_en=ahora,
                    actualizado_en=ahora,
                )
            )
            for idx, aid in enumerate(datos.archivo_ids):
                cx.execute(
                    insert(portfolio_archivos).values(
                        trabajo_id=tr_id,
                        archivo_id=aid,
                        orden=idx,
                        activo=True,
                        creado_en=ahora,
                    )
                )
            tr = cx.execute(
                select(portfolio_trabajos).where(portfolio_trabajos.c.id == tr_id)
            ).first()
            resp = _serializar_trabajo(cx, tr)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "crear_portfolio", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.patch("/makers/me/portfolio/{id}")
    def editar_portfolio(
        id: uuid.UUID,
        datos: PatchPortfolioInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(
            {"id": str(id), **datos.model_dump(mode="json", exclude_none=True)}
        )
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "editar_portfolio", clave, huella
        )
        if previo is not None:
            return previo[1]
        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            tr = cx.execute(
                select(portfolio_trabajos).where(portfolio_trabajos.c.id == id).with_for_update()
            ).first()
            if mk is None or tr is None or tr.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El trabajo no está disponible.")
            if tr.version != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El trabajo cambió.")
            ahora = reloj.ahora()
            if datos.archivo_ids is not None:
                _validar_fotos(
                    cx,
                    datos.archivo_ids,
                    actor.cuenta.usuario_id,
                    "portfolio",
                    MAX_FOTOS_PORTFOLIO,
                )
                cx.execute(delete(portfolio_archivos).where(portfolio_archivos.c.trabajo_id == id))
                for idx, aid in enumerate(datos.archivo_ids):
                    cx.execute(
                        insert(portfolio_archivos).values(
                            trabajo_id=id, archivo_id=aid, orden=idx, activo=True, creado_en=ahora
                        )
                    )
            cambios: dict[str, Any] = {"version": tr.version + 1, "actualizado_en": ahora}
            if datos.titulo is not None:
                cambios["titulo"] = datos.titulo
            if datos.descripcion is not None:
                cambios["descripcion"] = datos.descripcion
            if datos.estado is not None:
                cambios["estado"] = datos.estado
            cx.execute(
                update(portfolio_trabajos).where(portfolio_trabajos.c.id == id).values(**cambios)
            )
            tr_act = cx.execute(
                select(portfolio_trabajos).where(portfolio_trabajos.c.id == id)
            ).first()
            resp = _serializar_trabajo(cx, tr_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "editar_portfolio", clave, huella, 200, resp, reloj
            )
            return resp

    @router.delete("/makers/me/portfolio/{id}", status_code=204)
    def retirar_portfolio(
        id: uuid.UUID,
        version_esperada: Annotated[int, Query(ge=1)],
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> Response:
        exigir_rol(actor, Rol.MAKER)
        validar_clave_idempotencia(idempotency_key)
        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            tr = cx.execute(
                select(portfolio_trabajos).where(portfolio_trabajos.c.id == id).with_for_update()
            ).first()
            if mk is None or tr is None or tr.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El trabajo no está disponible.")
            if tr.version != version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El trabajo cambió.")
            cx.execute(
                update(portfolio_trabajos)
                .where(portfolio_trabajos.c.id == id)
                .values(estado="retirado", version=tr.version + 1, actualizado_en=reloj.ahora())
            )
        return Response(status_code=204)

    # --- F25: Catálogo de productos (ruta fija `/makers/me/productos` ANTES de `/{id}`) ---

    @router.get("/makers/me/productos")
    def listar_mis_productos(
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        limite_borrador = reloj.ahora() - timedelta(days=DIAS_BORRADOR_PRODUCTO)
        with motor.connect() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if mk is None:
                return {"items": [], "next_cursor": None}
            # PD-12: filtrar borradores vencidos (>90 días) antes de paginar.
            filas = cx.execute(
                select(productos_maker)
                .where(
                    productos_maker.c.maker_id == mk.id,
                    (productos_maker.c.estado != "borrador")
                    | (productos_maker.c.actualizado_en > limite_borrador),
                )
                .order_by(productos_maker.c.actualizado_en.desc())
            ).all()
            items = []
            for p in filas:
                v = cx.execute(
                    select(producto_versiones).where(
                        producto_versiones.c.producto_id == p.id,
                        producto_versiones.c.numero == p.version_actual,
                    )
                ).first()
                if v is not None:
                    items.append(_serializar_producto(cx, p, v))
            ambito = f"mis_productos:{actor.cuenta.usuario_id}"
            return paginar_lista(codificador, items, limit=limit, cursor=cursor, ambito=ambito)

    @router.get("/makers/{id}/productos")
    def listar_productos_maker(
        id: uuid.UUID,
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            filas = cx.execute(
                select(productos_maker)
                .where(
                    productos_maker.c.maker_id == id,
                    productos_maker.c.estado == "publicado",
                )
                .order_by(productos_maker.c.actualizado_en.desc())
            ).all()
            items = []
            for p in filas:
                v = cx.execute(
                    select(producto_versiones).where(
                        producto_versiones.c.producto_id == p.id,
                        producto_versiones.c.numero == p.version_actual,
                    )
                ).first()
                if v is not None:
                    items.append(_serializar_producto(cx, p, v))
            return paginar_lista(
                codificador, items, limit=limit, cursor=cursor, ambito=f"productos:{id}"
            )

    @router.get("/productos/{id}")
    def get_producto(id: uuid.UUID) -> dict[str, Any]:
        with motor.connect() as cx:
            p = cx.execute(select(productos_maker).where(productos_maker.c.id == id)).first()
            if p is None or p.estado != "publicado":
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El producto no está disponible.")
            v = cx.execute(
                select(producto_versiones).where(
                    producto_versiones.c.producto_id == id,
                    producto_versiones.c.numero == p.version_actual,
                )
            ).first()
            assert v is not None
            return _serializar_producto(cx, p, v)

    @router.post("/makers/me/productos")
    def crear_producto(
        datos: ProductoInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "crear_producto", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if mk is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil maker no existe.")
            roles_arch = _validar_fotos(
                cx,
                datos.archivo_ids,
                actor.cuenta.usuario_id,
                "producto_presentacion",
                MAX_FOTOS_PRODUCTO,
            )
            mat = cx.execute(
                select(materiales).where(materiales.c.codigo == datos.material.upper())
            ).first()
            ahora = reloj.ahora()
            prod_id = uuid.uuid4()
            cx.execute(
                insert(productos_maker).values(
                    id=prod_id,
                    maker_id=mk.id,
                    version_actual=1,
                    estado="borrador",
                    creado_en=ahora,
                    actualizado_en=ahora,
                )
            )
            cx.execute(
                insert(producto_versiones).values(
                    producto_id=prod_id,
                    numero=1,
                    maker_id=mk.id,
                    titulo=datos.titulo,
                    descripcion=datos.descripcion,
                    material_id=mat.id if mat else None,
                    color=datos.color,
                    dimension_x_mm=Decimal(str(datos.dimensiones_mm[0])),
                    dimension_y_mm=Decimal(str(datos.dimensiones_mm[1])),
                    dimension_z_mm=Decimal(str(datos.dimensiones_mm[2])),
                    precio_unitario=Decimal(datos.precio_unitario),
                    moneda=datos.moneda,
                    cantidad_minima=datos.cantidad_minima,
                    cantidad_maxima=datos.cantidad_maxima,
                    plazo_cantidad=datos.plazo.cantidad,
                    plazo_unidad=datos.plazo.unidad,
                    condiciones=datos.condiciones,
                    creado_en=ahora,
                )
            )
            for idx, aid in enumerate(datos.archivo_ids):
                cx.execute(
                    insert(producto_archivos).values(
                        producto_id=prod_id,
                        producto_version_numero=1,
                        archivo_id=aid,
                        rol=roles_arch[aid],
                        orden=idx,
                    )
                )
            p = cx.execute(select(productos_maker).where(productos_maker.c.id == prod_id)).first()
            v = cx.execute(
                select(producto_versiones).where(
                    producto_versiones.c.producto_id == prod_id, producto_versiones.c.numero == 1
                )
            ).first()
            resp = _serializar_producto(cx, p, v)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "crear_producto", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.patch("/makers/me/productos/{id}")
    def editar_producto(
        id: uuid.UUID,
        datos: PatchProductoInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(
            {"id": str(id), **datos.model_dump(mode="json", exclude_none=True)}
        )
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "editar_producto", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            p = cx.execute(
                select(productos_maker).where(productos_maker.c.id == id).with_for_update()
            ).first()
            if mk is None or p is None or p.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El producto no está disponible.")
            ahora = reloj.ahora()
            if p.estado == "borrador" and p.actualizado_en <= ahora - timedelta(
                days=DIAS_BORRADOR_PRODUCTO
            ):
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El borrador venció.")
            if p.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El producto cambió.")
            v_prev = cx.execute(
                select(producto_versiones).where(
                    producto_versiones.c.producto_id == id,
                    producto_versiones.c.numero == p.version_actual,
                )
            ).first()
            assert v_prev is not None
            nuevo_num = int(p.version_actual) + 1
            dims = datos.dimensiones_mm or [
                float(v_prev.dimension_x_mm),
                float(v_prev.dimension_y_mm),
                float(v_prev.dimension_z_mm),
            ]
            cx.execute(
                insert(producto_versiones).values(
                    producto_id=id,
                    numero=nuevo_num,
                    maker_id=mk.id,
                    titulo=datos.titulo or v_prev.titulo,
                    descripcion=datos.descripcion or v_prev.descripcion,
                    material_id=v_prev.material_id,
                    color=datos.color or v_prev.color,
                    dimension_x_mm=Decimal(str(dims[0])),
                    dimension_y_mm=Decimal(str(dims[1])),
                    dimension_z_mm=Decimal(str(dims[2])),
                    precio_unitario=(
                        Decimal(datos.precio_unitario)
                        if datos.precio_unitario is not None
                        else v_prev.precio_unitario
                    ),
                    moneda=datos.moneda or v_prev.moneda,
                    cantidad_minima=(
                        datos.cantidad_minima
                        if datos.cantidad_minima is not None
                        else v_prev.cantidad_minima
                    ),
                    cantidad_maxima=(
                        datos.cantidad_maxima
                        if datos.cantidad_maxima is not None
                        else v_prev.cantidad_maxima
                    ),
                    plazo_cantidad=datos.plazo.cantidad if datos.plazo else v_prev.plazo_cantidad,
                    plazo_unidad=datos.plazo.unidad if datos.plazo else v_prev.plazo_unidad,
                    condiciones=datos.condiciones or v_prev.condiciones,
                    creado_en=ahora,
                )
            )
            if datos.archivo_ids is not None:
                roles_arch = _validar_fotos(
                    cx,
                    datos.archivo_ids,
                    actor.cuenta.usuario_id,
                    "producto_presentacion",
                    MAX_FOTOS_PRODUCTO,
                )
                for idx, aid in enumerate(datos.archivo_ids):
                    cx.execute(
                        insert(producto_archivos).values(
                            producto_id=id,
                            producto_version_numero=nuevo_num,
                            archivo_id=aid,
                            rol=roles_arch[aid],
                            orden=idx,
                        )
                    )
            cx.execute(
                update(productos_maker)
                .where(productos_maker.c.id == id)
                .values(version_actual=nuevo_num, actualizado_en=ahora)
            )
            p_act = cx.execute(select(productos_maker).where(productos_maker.c.id == id)).first()
            v_act = cx.execute(
                select(producto_versiones).where(
                    producto_versiones.c.producto_id == id,
                    producto_versiones.c.numero == nuevo_num,
                )
            ).first()
            resp = _serializar_producto(cx, p_act, v_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "editar_producto", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/makers/me/productos/{id}/publicacion")
    def cambiar_publicacion(
        id: uuid.UUID,
        datos: PublicacionInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "publicar_producto", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            p = cx.execute(
                select(productos_maker).where(productos_maker.c.id == id).with_for_update()
            ).first()
            if mk is None or p is None or p.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El producto no está disponible.")
            ahora = reloj.ahora()
            if p.estado == "borrador" and p.actualizado_en <= ahora - timedelta(
                days=DIAS_BORRADOR_PRODUCTO
            ):
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El borrador venció.")
            if p.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "El producto cambió.")
            if datos.accion == "publicar" and not tiene_acceso_comercial(cx, mk.id, ahora):
                raise e.ErrorAplicacion(
                    e.MEMBERSHIP_REQUIRED, "Necesitás una membresía vigente para publicar."
                )
            nuevo_estado = {"publicar": "publicado", "pausar": "pausado", "retirar": "retirado"}[
                datos.accion
            ]
            cx.execute(
                update(productos_maker)
                .where(productos_maker.c.id == id)
                .values(estado=nuevo_estado, actualizado_en=ahora)
            )
            p_act = cx.execute(select(productos_maker).where(productos_maker.c.id == id)).first()
            v_act = cx.execute(
                select(producto_versiones).where(
                    producto_versiones.c.producto_id == id,
                    producto_versiones.c.numero == p.version_actual,
                )
            ).first()
            resp = _serializar_producto(cx, p_act, v_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "publicar_producto", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/productos/{id}/pedidos")
    def confirmar_pedido_directo(
        id: uuid.UUID,
        datos: PedidoDirectoInput,
        request: Request,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        """F25: pedido directo idempotente recuperando acuerdo aunque cambie la publicación."""
        if not datos.acepta_condiciones:
            raise e.ErrorAplicacion(
                e.VALIDATION_FAILED,
                "Debés aceptar las condiciones del producto.",
                (e.ErrorDeCampo("acepta_condiciones", "Debe ser true."),),
            )
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        # Recupera primero por Idempotency-Key antes de validar cambios en la publicación.
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "pedido_directo", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            p = cx.execute(
                select(productos_maker).where(productos_maker.c.id == id).with_for_update()
            ).first()
            if p is None or p.estado != "publicado":
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El producto no está disponible.")
            mk = cx.execute(select(makers).where(makers.c.id == p.maker_id)).first()
            assert mk is not None
            if mk.usuario_id == actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "No podés comprar tu propio producto.")
            ahora = reloj.ahora()
            if not tiene_acceso_comercial(cx, mk.id, ahora):
                raise e.ErrorAplicacion(
                    e.MEMBERSHIP_REQUIRED, "La membresía del maker no está vigente."
                )
            # Validar cobertura CABA del cliente y del maker (PD-04).
            cli = cx.execute(
                select(clientes).where(clientes.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if cli is None or cli.ubicacion_id is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED, "Completá tu ubicación en CABA en tu perfil."
                )
            ub_cli = cx.execute(
                select(ubicaciones).where(ubicaciones.c.id == cli.ubicacion_id)
            ).first()
            if (
                ub_cli is None
                or ub_cli.latitud is None
                or ub_cli.longitud is None
                or not esta_en_caba(cx, float(ub_cli.latitud), float(ub_cli.longitud))
            ):
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED, "El piloto opera exclusivamente dentro de CABA."
                )
            if p.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La publicación cambió de versión.")
            ver = cx.execute(
                select(producto_versiones).where(
                    producto_versiones.c.producto_id == id,
                    producto_versiones.c.numero == p.version_actual,
                )
            ).first()
            assert ver is not None
            if datos.cantidad < ver.cantidad_minima or (
                ver.cantidad_maxima is not None and datos.cantidad > ver.cantidad_maxima
            ):
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "Cantidad fuera del rango publicado.",
                    (e.ErrorDeCampo("cantidad", "Fuera de límites del producto."),),
                )

            precio_unit = Decimal(str(ver.precio_unitario))
            total = redondear_importe(precio_unit * Decimal(datos.cantidad))
            sol_id = uuid.uuid4()
            of_id = uuid.uuid4()
            pedido_id = uuid.uuid4()
            conv_id = uuid.uuid4()

            cx.execute(
                insert(solicitudes).values(
                    id=sol_id,
                    cliente_id=actor.cuenta.usuario_id,
                    version_actual=1,
                    estado="confirmada",
                    expira_en=None,
                    creado_en=ahora,
                    tipo="catalogo",
                )
            )
            cx.execute(
                insert(solicitud_versiones).values(
                    solicitud_id=sol_id,
                    numero=1,
                    material_id=ver.material_id,
                    ubicacion_id=cli.ubicacion_id,
                    titulo=ver.titulo,
                    descripcion=ver.descripcion,
                    color=ver.color,
                    cantidad=datos.cantidad,
                    publicada_en=ahora,
                    creado_en=ahora,
                    producto_id=id,
                    producto_version_numero=ver.numero,
                )
            )
            cx.execute(
                insert(ofertas).values(
                    id=of_id,
                    solicitud_id=sol_id,
                    maker_id=mk.id,
                    version_actual=1,
                    estado="aceptada",
                    creado_en=ahora,
                )
            )
            cx.execute(
                insert(oferta_versiones).values(
                    oferta_id=of_id,
                    numero=1,
                    solicitud_id=sol_id,
                    solicitud_version_numero=1,
                    maker_id=mk.id,
                    precio=total,
                    moneda=ver.moneda,
                    plazo_cantidad=ver.plazo_cantidad,
                    plazo_unidad=ver.plazo_unidad,
                    vence_en=ahora + timedelta(hours=1),
                    condiciones=ver.condiciones,
                    creado_en=ahora,
                    origen="catalogo",
                    producto_id=id,
                    producto_version_numero=ver.numero,
                    precio_unitario_catalogo=precio_unit,
                    cantidad_catalogo=datos.cantidad,
                )
            )
            cx.execute(
                insert(pedidos).values(
                    id=pedido_id,
                    solicitud_id=sol_id,
                    oferta_id=of_id,
                    oferta_version_numero=1,
                    cliente_id=actor.cuenta.usuario_id,
                    maker_id=mk.id,
                    estado="confirmado",
                    revision_actual_id=None,
                    clave_aceptacion=clave,
                    huella_aceptacion=huella,
                    version=1,
                    confirmado_en=ahora,
                    entrega_estimada_en=ahora
                    + _plazo_timedelta(ver.plazo_cantidad, ver.plazo_unidad),
                    cerrado_en=None,
                )
            )
            cx.execute(
                insert(condiciones_pedido).values(
                    pedido_id=pedido_id,
                    precio_pieza=precio_unit,
                    moneda=ver.moneda,
                    total_cliente_acordado=total,
                    fijadas_en=ahora,
                    producto_id=id,
                    producto_version_numero=ver.numero,
                    cantidad_catalogo=datos.cantidad,
                    precio_unitario_catalogo=precio_unit,
                )
            )
            cx.execute(
                insert(historial_pedidos).values(
                    id=uuid.uuid4(),
                    pedido_id=pedido_id,
                    actor_id=actor.cuenta.usuario_id,
                    origen_proceso="api",
                    estado_anterior=None,
                    estado_nuevo="confirmado",
                    motivo="Pedido directo de catálogo",
                    clave_operacion=clave,
                    ocurrido_en=ahora,
                )
            )
            cx.execute(
                insert(conversaciones).values(
                    id=conv_id, pedido_id=pedido_id, estado="abierta", creado_en=ahora
                )
            )
            for uid, rol_p in ((actor.cuenta.usuario_id, "cliente"), (mk.usuario_id, "maker")):
                cx.execute(
                    insert(participantes_conversacion).values(
                        conversacion_id=conv_id,
                        usuario_id=uid,
                        tipo_participacion=rol_p,
                        puede_enviar=True,
                        activo=True,
                        autorizado_en=ahora,
                    )
                )
            registrar_evento(
                cx,
                Evento(
                    tipo="pedido.confirmado",
                    entidad_tipo="pedido",
                    entidad_id=pedido_id,
                    correlacion_id=request.state.request_id,
                    clave_evento=f"pedido-confirmado:{pedido_id}",
                    payload_minimo={
                        "pedido_id": str(pedido_id),
                        "cliente_id": str(actor.cuenta.usuario_id),
                        "maker_usuario_id": str(mk.usuario_id),
                    },
                ),
                reloj,
            )
            resp = {
                "id": str(pedido_id),
                "version": 1,
                "estado": "confirmado",
                "solicitud_id": str(sol_id),
                "maker_id": str(mk.id),
                "conversacion_id": str(conv_id),
                "total": formatear_importe(total),
                "moneda": ver.moneda,
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "pedido_directo", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    return router
