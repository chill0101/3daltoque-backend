"""Rutas de perfiles Cliente y Maker, impresoras y capacidades (F02, F03)."""

import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, delete, insert, select, update

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.persistencia.auditoria import registrar_auditoria
from altoque.adaptadores.persistencia.geografia import crear_ubicacion_caba
from altoque.adaptadores.persistencia.idempotencia import (
    conflicto_idempotencia,
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.adaptadores.persistencia.tablas import (
    capacidades_impresora,
    clientes,
    impresoras,
    makers,
    materiales,
    operaciones_idempotentes,
    ubicaciones,
    usuario_roles,
    usuarios,
)
from altoque.aplicacion.identidad import Actor, exigir_rol
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e
from altoque.dominio.acciones import HABILITAR_MAKER
from altoque.dominio.geografia import LADO_CELDA_METROS, calcular_zona_mapa
from altoque.dominio.identidad import Rol


class UbicacionInlineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    zona_publica: str = Field(min_length=1, max_length=120)
    latitud: float = Field(ge=-90, le=90)
    longitud: float = Field(ge=-180, le=180)


class PatchClienteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    nombre: str | None = Field(default=None, min_length=1)
    contacto: str | None = Field(default=None, min_length=1)
    ubicacion_id: uuid.UUID | None = None
    ubicacion: UbicacionInlineInput | None = None


class AltaMakerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre_publico: str = Field(min_length=1, max_length=120)


class PatchMakerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    nombre_publico: str | None = Field(default=None, min_length=1, max_length=120)
    descripcion: str | None = Field(default=None, min_length=1, max_length=2000)
    ubicacion_id: uuid.UUID | None = None
    ubicacion: UbicacionInlineInput | None = None
    disponible: bool | None = None


class ImpresoraInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int | None = Field(default=None, ge=1)
    nombre: str = Field(min_length=1, max_length=120)
    tecnologia: str = Field(min_length=1, max_length=60)
    dimensiones_mm: list[float] = Field(min_length=3, max_length=3)
    estado: str = Field(default="activa", min_length=1)


class PatchImpresoraInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    nombre: str | None = Field(default=None, min_length=1, max_length=120)
    tecnologia: str | None = Field(default=None, min_length=1, max_length=60)
    dimensiones_mm: list[float] | None = Field(default=None, min_length=3, max_length=3)
    estado: str | None = Field(default=None, min_length=1)


class CapacidadItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    material_id: uuid.UUID
    color: str = Field(min_length=1, max_length=60)
    disponible: bool


class CapacidadesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    capacidades: list[CapacidadItemInput]


def _buscar_idempotente(
    motor: Engine, actor_id: uuid.UUID, operacion: str, clave: str, huella: str
) -> tuple[int, dict[str, Any]] | None:
    with motor.connect() as cx:
        fila = cx.execute(
            select(operaciones_idempotentes).where(
                operaciones_idempotentes.c.actor_id == actor_id,
                operaciones_idempotentes.c.operacion == operacion,
                operaciones_idempotentes.c.clave_operacion == clave,
            )
        ).first()
        if fila is None:
            return None
        if fila.huella_contenido != huella:
            raise conflicto_idempotencia()
        return int(fila.estado_http), dict(fila.respuesta_json)


def _guardar_idempotente(
    cx: Any,
    actor_id: uuid.UUID,
    operacion: str,
    clave: str,
    huella: str,
    estado_http: int,
    respuesta: dict[str, Any],
    reloj: Reloj,
) -> None:
    cx.execute(
        insert(operaciones_idempotentes).values(
            actor_id=actor_id,
            operacion=operacion,
            clave_operacion=clave,
            huella_contenido=huella,
            estado_http=estado_http,
            respuesta_json=respuesta,
            creado_en=reloj.ahora(),
        )
    )


def _zona_publica_maker(
    cx: Any, ubicacion_id: uuid.UUID | None
) -> tuple[str | None, dict[str, Any] | None]:
    if ubicacion_id is None:
        return None, None
    ub = cx.execute(select(ubicaciones).where(ubicaciones.c.id == ubicacion_id)).first()
    if ub is None:
        return None, None
    zona_mapa = None
    if ub.latitud is not None and ub.longitud is not None:
        z = calcular_zona_mapa(float(ub.latitud), float(ub.longitud))
        zona_mapa = {
            "latitud": round(z.lat, 5),
            "longitud": round(z.lon, 5),
            "lado_metros": LADO_CELDA_METROS,
        }
    return ub.zona_publica, zona_mapa


def _serializar_maker(cx: Any, fila: Any, es_titular: bool) -> dict[str, Any]:
    zona_txt, zona_mapa = _zona_publica_maker(cx, fila.ubicacion_id)
    caps_rows = (
        cx.execute(
            select(materiales.c.codigo)
            .select_from(
                impresoras.join(
                    capacidades_impresora, impresoras.c.id == capacidades_impresora.c.impresora_id
                ).join(materiales, materiales.c.id == capacidades_impresora.c.material_id)
            )
            .where(
                impresoras.c.maker_id == fila.id,
                impresoras.c.estado == "activa",
                capacidades_impresora.c.disponible.is_(True),
            )
            .distinct()
        )
        .scalars()
        .all()
    )
    acciones: list[str] = []
    if es_titular and fila.estado == "pendiente" and fila.ubicacion_id is not None and caps_rows:
        acciones.append(HABILITAR_MAKER)
    salida: dict[str, Any] = {
        "id": str(fila.id),
        "version": int(fila.version),
        "nombre_publico": fila.nombre_publico,
        "estado": fila.estado,
        "disponible": bool(fila.disponible),
        "capacidades": sorted(str(c) for c in caps_rows),
        "acciones_permitidas": acciones,
    }
    if fila.descripcion:
        salida["descripcion"] = fila.descripcion
    if zona_txt:
        salida["zona_publica"] = zona_txt
    if zona_mapa:
        salida["zona_mapa"] = zona_mapa
    if es_titular:
        if fila.ubicacion_id is not None:
            salida["ubicacion_id"] = str(fila.ubicacion_id)
        imps = cx.execute(
            select(impresoras)
            .where(impresoras.c.maker_id == fila.id)
            .order_by(impresoras.c.creado_en.asc())
        ).all()
        salida["impresoras"] = [_serializar_impresora(cx, imp) for imp in imps]
    return salida


def _serializar_impresora(cx: Any, fila: Any) -> dict[str, Any]:
    caps = cx.execute(
        select(capacidades_impresora).where(capacidades_impresora.c.impresora_id == fila.id)
    ).all()
    return {
        "id": str(fila.id),
        "version": int(fila.version),
        "nombre": fila.nombre,
        "tecnologia": fila.tecnologia,
        "dimensiones_mm": [
            float(fila.dimension_x_mm),
            float(fila.dimension_y_mm),
            float(fila.dimension_z_mm),
        ],
        "estado": fila.estado,
        "capacidades": [
            {
                "material_id": str(c.material_id),
                "color": c.color or "",
                "disponible": bool(c.disponible),
            }
            for c in caps
        ],
        "acciones_permitidas": [],
    }


def _obtener_maker_propio(cx: Any, usuario_id: uuid.UUID) -> Any:
    fila = cx.execute(select(makers).where(makers.c.usuario_id == usuario_id)).first()
    if fila is None:
        raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil maker no existe.")
    return fila


def crear_router_perfiles(
    *,
    motor: Engine,
    deps: DependenciasIdentidad,
    reloj: Reloj,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/clientes/me")
    def get_cliente_me(actor: Annotated[Actor, Depends(deps.actor)]) -> dict[str, Any]:
        with motor.connect() as cx:
            u = cx.execute(select(usuarios).where(usuarios.c.id == actor.cuenta.usuario_id)).first()
            c = cx.execute(
                select(clientes).where(clientes.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if u is None or c is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil cliente no existe.")
            zona_txt = None
            if c.ubicacion_id is not None:
                ub = cx.execute(
                    select(ubicaciones.c.zona_publica).where(ubicaciones.c.id == c.ubicacion_id)
                ).first()
                zona_txt = ub.zona_publica if ub else None
            salida: dict[str, Any] = {
                "id": str(u.id),
                "version": int(c.version),
                "acciones_permitidas": [],
            }
            if u.nombre:
                salida["nombre"] = u.nombre
            if u.telefono:
                salida["telefono"] = u.telefono
            if c.ubicacion_id is not None:
                salida["ubicacion_id"] = str(c.ubicacion_id)
            if zona_txt:
                salida["zona_publica"] = zona_txt
            return salida

    @router.patch("/clientes/me")
    def patch_cliente_me(
        datos: PatchClienteInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json", exclude_none=True))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "patch_cliente_me", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            c = cx.execute(
                select(clientes)
                .where(clientes.c.usuario_id == actor.cuenta.usuario_id)
                .with_for_update()
            ).first()
            if c is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil cliente no existe.")
            if c.version != datos.version_esperada:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "El perfil cambió. Actualizá e intentá de nuevo."
                )
            nueva_ub_id = datos.ubicacion_id
            if nueva_ub_id is not None:
                ub = cx.execute(
                    select(ubicaciones).where(
                        ubicaciones.c.id == nueva_ub_id,
                        ubicaciones.c.propietario_id == actor.cuenta.usuario_id,
                    )
                ).first()
                if ub is None:
                    raise e.ErrorAplicacion(
                        e.RESOURCE_UNAVAILABLE, "La ubicación no está disponible."
                    )
            elif datos.ubicacion is not None:
                nueva_ub_id = crear_ubicacion_caba(
                    cx,
                    propietario_id=actor.cuenta.usuario_id,
                    zona_publica=datos.ubicacion.zona_publica,
                    latitud=datos.ubicacion.latitud,
                    longitud=datos.ubicacion.longitud,
                    reloj=reloj,
                )
            cambios_u: dict[str, Any] = {"actualizado_en": reloj.ahora()}
            if datos.nombre is not None:
                cambios_u["nombre"] = datos.nombre
            if datos.contacto is not None:
                cambios_u["telefono"] = datos.contacto
            cx.execute(
                update(usuarios).where(usuarios.c.id == actor.cuenta.usuario_id).values(**cambios_u)
            )
            cambios_c: dict[str, Any] = {"version": c.version + 1}
            if nueva_ub_id is not None:
                cambios_c["ubicacion_id"] = nueva_ub_id
                cambios_c["perfil_completo"] = True
            cx.execute(
                update(clientes)
                .where(clientes.c.usuario_id == actor.cuenta.usuario_id)
                .values(**cambios_c)
            )
            u = cx.execute(select(usuarios).where(usuarios.c.id == actor.cuenta.usuario_id)).first()
            assert u is not None
            resp: dict[str, Any] = {
                "id": str(u.id),
                "version": int(c.version + 1),
                "acciones_permitidas": [],
            }
            if u.nombre:
                resp["nombre"] = u.nombre
            if u.telefono:
                resp["telefono"] = u.telefono
            uid_ub = nueva_ub_id or c.ubicacion_id
            if uid_ub:
                resp["ubicacion_id"] = str(uid_ub)
                ub_row = cx.execute(
                    select(ubicaciones.c.zona_publica).where(ubicaciones.c.id == uid_ub)
                ).first()
                if ub_row and ub_row.zona_publica:
                    resp["zona_publica"] = ub_row.zona_publica
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "patch_cliente_me", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/makers/me")
    def post_maker_me(
        datos: AltaMakerInput,
        request: Request,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(motor, actor.cuenta.usuario_id, "post_maker_me", clave, huella)
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            existente = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if existente is not None:
                resp = _serializar_maker(cx, existente, es_titular=True)
                response.status_code = 200
                _guardar_idempotente(
                    cx, actor.cuenta.usuario_id, "post_maker_me", clave, huella, 200, resp, reloj
                )
                return resp

            maker_id = uuid.uuid4()
            ahora = reloj.ahora()
            cx.execute(
                insert(makers).values(
                    id=maker_id,
                    usuario_id=actor.cuenta.usuario_id,
                    ubicacion_id=None,
                    nombre_publico=datos.nombre_publico,
                    descripcion=None,
                    disponible=False,
                    estado="pendiente",
                    horario_disponibilidad=None,
                    version=1,
                    creado_en=ahora,
                )
            )
            # Conserva el rol cliente y agrega maker (DC-16).
            rol_existe = cx.execute(
                select(usuario_roles).where(
                    usuario_roles.c.usuario_id == actor.cuenta.usuario_id,
                    usuario_roles.c.rol == Rol.MAKER.value,
                )
            ).first()
            if rol_existe is None:
                cx.execute(
                    insert(usuario_roles).values(
                        usuario_id=actor.cuenta.usuario_id,
                        rol=Rol.MAKER.value,
                        otorgado_por=actor.cuenta.usuario_id,
                        otorgado_en=ahora,
                        revocado_en=None,
                    )
                )
            registrar_auditoria(
                cx,
                reloj=reloj,
                entidad_tipo="maker",
                entidad_id=maker_id,
                accion="crear_perfil_maker",
                resultado="ok",
                correlacion_id=request.state.request_id,
                actor_usuario_id=actor.cuenta.usuario_id,
                origen_proceso="api",
            )
            fila = cx.execute(select(makers).where(makers.c.id == maker_id)).first()
            resp = _serializar_maker(cx, fila, es_titular=True)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "post_maker_me", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.get("/makers/{id}")
    def get_maker_publico(id: uuid.UUID) -> dict[str, Any]:
        with motor.connect() as cx:
            fila = cx.execute(select(makers).where(makers.c.id == id)).first()
            if fila is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil no está disponible.")
            return _serializar_maker(cx, fila, es_titular=False)

    @router.patch("/makers/me")
    def patch_maker_me(
        datos: PatchMakerInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json", exclude_none=True))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "patch_maker_me", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            fila = cx.execute(
                select(makers)
                .where(makers.c.usuario_id == actor.cuenta.usuario_id)
                .with_for_update()
            ).first()
            if fila is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El perfil maker no existe.")
            if fila.version != datos.version_esperada:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "El perfil cambió. Actualizá e intentá de nuevo."
                )
            nueva_ub_id = datos.ubicacion_id
            if nueva_ub_id is not None:
                ub = cx.execute(
                    select(ubicaciones).where(
                        ubicaciones.c.id == nueva_ub_id,
                        ubicaciones.c.propietario_id == actor.cuenta.usuario_id,
                    )
                ).first()
                if ub is None:
                    raise e.ErrorAplicacion(
                        e.RESOURCE_UNAVAILABLE, "La ubicación no está disponible."
                    )
            elif datos.ubicacion is not None:
                nueva_ub_id = crear_ubicacion_caba(
                    cx,
                    propietario_id=actor.cuenta.usuario_id,
                    zona_publica=datos.ubicacion.zona_publica,
                    latitud=datos.ubicacion.latitud,
                    longitud=datos.ubicacion.longitud,
                    reloj=reloj,
                )
            cambios: dict[str, Any] = {"version": fila.version + 1}
            if datos.nombre_publico is not None:
                cambios["nombre_publico"] = datos.nombre_publico
            if datos.descripcion is not None:
                cambios["descripcion"] = datos.descripcion
            if nueva_ub_id is not None:
                cambios["ubicacion_id"] = nueva_ub_id
            if datos.disponible is not None:
                cambios["disponible"] = datos.disponible
            cx.execute(update(makers).where(makers.c.id == fila.id).values(**cambios))
            actualizado = cx.execute(select(makers).where(makers.c.id == fila.id)).first()
            resp = _serializar_maker(cx, actualizado, es_titular=True)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "patch_maker_me", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/makers/me/impresoras")
    def post_impresora(
        datos: ImpresoraInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        if any(d <= 0 for d in datos.dimensiones_mm):
            raise e.ErrorAplicacion(
                e.VALIDATION_FAILED,
                "Las dimensiones deben ser positivas.",
                (e.ErrorDeCampo("dimensiones_mm", "Usá valores mayores a 0."),),
            )
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "post_impresora", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            maker = _obtener_maker_propio(cx, actor.cuenta.usuario_id)
            imp_id = uuid.uuid4()
            cx.execute(
                insert(impresoras).values(
                    id=imp_id,
                    maker_id=maker.id,
                    nombre=datos.nombre,
                    tecnologia=datos.tecnologia,
                    dimension_x_mm=Decimal(str(datos.dimensiones_mm[0])),
                    dimension_y_mm=Decimal(str(datos.dimensiones_mm[1])),
                    dimension_z_mm=Decimal(str(datos.dimensiones_mm[2])),
                    estado=datos.estado,
                    version=1,
                    creado_en=reloj.ahora(),
                )
            )
            fila = cx.execute(select(impresoras).where(impresoras.c.id == imp_id)).first()
            resp = _serializar_impresora(cx, fila)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "post_impresora", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.patch("/makers/me/impresoras/{id}")
    def patch_impresora(
        id: uuid.UUID,
        datos: PatchImpresoraInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        impresora_id = id
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(
            {"id": str(impresora_id), **datos.model_dump(mode="json", exclude_none=True)}
        )
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "patch_impresora", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            maker = _obtener_maker_propio(cx, actor.cuenta.usuario_id)
            fila = cx.execute(
                select(impresoras)
                .where(impresoras.c.id == impresora_id, impresoras.c.maker_id == maker.id)
                .with_for_update()
            ).first()
            if fila is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La impresora no está disponible.")
            if fila.version != datos.version_esperada:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "La impresora cambió. Actualizá e intentá de nuevo."
                )
            cambios: dict[str, Any] = {"version": fila.version + 1}
            if datos.nombre is not None:
                cambios["nombre"] = datos.nombre
            if datos.tecnologia is not None:
                cambios["tecnologia"] = datos.tecnologia
            if datos.estado is not None:
                cambios["estado"] = datos.estado
            if datos.dimensiones_mm is not None:
                cambios["dimension_x_mm"] = Decimal(str(datos.dimensiones_mm[0]))
                cambios["dimension_y_mm"] = Decimal(str(datos.dimensiones_mm[1]))
                cambios["dimension_z_mm"] = Decimal(str(datos.dimensiones_mm[2]))
            cx.execute(update(impresoras).where(impresoras.c.id == impresora_id).values(**cambios))
            actualizada = cx.execute(
                select(impresoras).where(impresoras.c.id == impresora_id)
            ).first()
            resp = _serializar_impresora(cx, actualizada)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "patch_impresora", clave, huella, 200, resp, reloj
            )
            return resp

    @router.put("/makers/me/impresoras/{id}/capacidades")
    def put_capacidades(
        id: uuid.UUID,
        datos: CapacidadesInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        impresora_id = id
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(impresora_id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "put_capacidades", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            maker = _obtener_maker_propio(cx, actor.cuenta.usuario_id)
            fila = cx.execute(
                select(impresoras)
                .where(impresoras.c.id == impresora_id, impresoras.c.maker_id == maker.id)
                .with_for_update()
            ).first()
            if fila is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La impresora no está disponible.")
            if fila.version != datos.version_esperada:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "La impresora cambió. Actualizá e intentá de nuevo."
                )
            for item in datos.capacidades:
                mat = cx.execute(
                    select(materiales).where(
                        materiales.c.id == item.material_id, materiales.c.activo.is_(True)
                    )
                ).first()
                if mat is None:
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED,
                        "Material inválido o inactivo.",
                        (e.ErrorDeCampo("material_id", "El material no está habilitado."),),
                    )
            cx.execute(
                delete(capacidades_impresora).where(
                    capacidades_impresora.c.impresora_id == impresora_id
                )
            )
            for item in datos.capacidades:
                cx.execute(
                    insert(capacidades_impresora).values(
                        id=uuid.uuid4(),
                        impresora_id=impresora_id,
                        material_id=item.material_id,
                        color=item.color,
                        disponible=item.disponible,
                        observaciones=None,
                    )
                )
            cx.execute(
                update(impresoras)
                .where(impresoras.c.id == impresora_id)
                .values(version=fila.version + 1)
            )
            actualizada = cx.execute(
                select(impresoras).where(impresoras.c.id == impresora_id)
            ).first()
            resp = _serializar_impresora(cx, actualizada)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "put_capacidades", clave, huella, 200, resp, reloj
            )
            return resp

    return router
