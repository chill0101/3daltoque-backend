"""Rutas de archivos privados con URLs firmadas de 300 s y análisis STL (F23)."""

import uuid
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, insert, select, update

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.api.perfiles_rutas import _buscar_idempotente, _guardar_idempotente
from altoque.adaptadores.archivos.local import AlmacenamientoLocal
from altoque.adaptadores.persistencia.idempotencia import (
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.adaptadores.persistencia.tablas import (
    analisis_archivos,
    archivos,
    conversaciones,
    evidencias,
    invitaciones_maker,
    makers,
    mensaje_archivos,
    mensajes,
    pedidos,
    revisiones_resultado,
    solicitud_versiones,
)
from altoque.aplicacion.identidad import Actor
from altoque.aplicacion.puertos import PuertoAlmacenamiento, Reloj
from altoque.dominio import errores as e
from altoque.dominio.archivos import (
    DIAS_LIMPIEZA_HUERFANO,
    VIGENCIA_URL_SEGUNDOS,
    analizar_stl,
    detectar_mime_real,
    validar_archivo_declarado,
)


class ArchivoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finalidad: str = Field(
        pattern="^(solicitud|chat|evidencia|portfolio|producto_presentacion|producto_fabricacion)$"
    )
    contexto_id: uuid.UUID | None = None
    nombre: str = Field(min_length=1, max_length=255)
    tipo: str = Field(min_length=1, max_length=120)
    tamano_bytes: int = Field(ge=1)


class FinalizacionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sha256: str = Field(pattern="^[a-f0-9]{64}$")
    tamano_bytes: int = Field(ge=1)


def _mime_compatible(finalidad: str, mime_declarado: str, mime_real: str | None) -> bool:
    if mime_real is None:
        return False
    if finalidad in {"solicitud", "producto_fabricacion"}:
        return mime_real == "model/stl"
    return mime_real == mime_declarado.strip().lower()


def crear_router_archivos(
    *,
    motor: Engine,
    deps: DependenciasIdentidad,
    reloj: Reloj,
    almacenamiento: PuertoAlmacenamiento,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.post("/archivos/autorizaciones")
    def autorizar_carga(
        datos: ArchivoInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        try:
            validar_archivo_declarado(datos.finalidad, datos.tipo, datos.tamano_bytes)
        except ValueError as err:
            raise e.ErrorAplicacion(
                e.VALIDATION_FAILED,
                str(err),
                (e.ErrorDeCampo("archivo", str(err)),),
            ) from None

        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "autorizar_archivo", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        archivo_id = uuid.uuid4()
        storage_key = f"{archivo_id.hex}"
        ahora = reloj.ahora()
        url_carga, expira = almacenamiento.autorizar_url("PUT", storage_key, ahora)

        with motor.begin() as cx:
            cx.execute(
                insert(archivos).values(
                    id=archivo_id,
                    propietario_id=actor.cuenta.usuario_id,
                    finalidad=datos.finalidad,
                    nombre_original=datos.nombre,
                    mime_declarado=datos.tipo.strip().lower(),
                    mime_detectado=None,
                    tamano_bytes=datos.tamano_bytes,
                    checksum=None,
                    proveedor_almacenamiento=almacenamiento.proveedor,
                    storage_key=storage_key,
                    version_objeto="v1",
                    estado="pendiente_carga",
                    version=1,
                    autorizacion_expira_en=expira,
                    retirar_despues_de=None,
                    retirado_en=None,
                    creado_en=ahora,
                )
            )
            resp: dict[str, Any] = {
                "id": str(archivo_id),
                "estado": "pendiente_carga",
                "url": url_carga,
                "expires_at": expira.isoformat(),
                "metodo": "PUT",
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "autorizar_archivo", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/archivos/{id}/finalizacion")
    def finalizar_carga(
        id: uuid.UUID,
        datos: FinalizacionInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        archivo_id = id
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(archivo_id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "finalizar_archivo", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            fila = cx.execute(
                select(archivos).where(archivos.c.id == archivo_id).with_for_update()
            ).first()
            if fila is None or fila.propietario_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El archivo no está disponible.")

            contenido = almacenamiento.leer(fila.storage_key)
            if contenido is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "El objeto todavía no fue cargado.",
                    (e.ErrorDeCampo("archivo", "Completá la subida antes de finalizar."),),
                )
            tamano_real = len(contenido)
            if tamano_real != datos.tamano_bytes:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "El tamaño real no coincide con el declarado.",
                    (e.ErrorDeCampo("tamano_bytes", "Tamaño inconsistente."),),
                )
            import hashlib

            sha_real = hashlib.sha256(contenido).hexdigest()
            if sha_real != datos.sha256:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "La integridad SHA-256 no coincide.",
                    (e.ErrorDeCampo("sha256", "Checksum inválido."),),
                )

            mime_real = detectar_mime_real(contenido)
            if not _mime_compatible(fila.finalidad, fila.mime_declarado, mime_real):
                cx.execute(
                    update(archivos)
                    .where(archivos.c.id == archivo_id)
                    .values(estado="rechazado", mime_detectado=mime_real, version=fila.version + 1)
                )
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "El contenido real no coincide con el formato permitido.",
                    (e.ErrorDeCampo("tipo", "Formato no válido para esta finalidad."),),
                )

            cx.execute(
                update(archivos)
                .where(archivos.c.id == archivo_id)
                .values(
                    estado="habilitado",
                    mime_detectado=mime_real,
                    tamano_bytes=tamano_real,
                    checksum=sha_real,
                    version=fila.version + 1,
                )
            )

            analisis_dict: dict[str, Any] | None = None
            if fila.finalidad in {"solicitud", "producto_fabricacion"}:
                res_stl = analizar_stl(contenido)
                cx.execute(
                    insert(analisis_archivos).values(
                        id=uuid.uuid4(),
                        archivo_id=archivo_id,
                        analizador="altoque-stl",
                        version_analizador="1.0",
                        estado=res_stl.estado,
                        unidad_declarada="mm",
                        dimension_x_mm=res_stl.dimension_x_mm,
                        dimension_y_mm=res_stl.dimension_y_mm,
                        dimension_z_mm=res_stl.dimension_z_mm,
                        volumen_geometrico_mm3=res_stl.volumen_mm3,
                        advertencias=list(res_stl.advertencias),
                        motivo_error=res_stl.motivo_error,
                        creado_en=reloj.ahora(),
                    )
                )
                analisis_dict = {
                    "estado": res_stl.estado,
                    "malla_cerrada": res_stl.malla_cerrada,
                    "volumen_mm3": str(res_stl.volumen_mm3),
                    "dimensiones_mm": [
                        str(res_stl.dimension_x_mm),
                        str(res_stl.dimension_y_mm),
                        str(res_stl.dimension_z_mm),
                    ],
                    "advertencias": list(res_stl.advertencias),
                }

            resp: dict[str, Any] = {
                "id": str(archivo_id),
                "estado": "habilitado",
                "tamano_bytes": tamano_real,
                "sha256": sha_real,
            }
            if analisis_dict is not None:
                resp["analisis"] = analisis_dict
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "finalizar_archivo", clave, huella, 200, resp, reloj
            )
            return resp

    @router.get("/archivos/{id}/acceso")
    def obtener_acceso(
        id: uuid.UUID,
        actor: Annotated[Actor, Depends(deps.actor)],
    ) -> dict[str, Any]:
        archivo_id = id
        with motor.connect() as cx:
            fila = cx.execute(select(archivos).where(archivos.c.id == archivo_id)).first()
            if fila is None or fila.estado != "habilitado" or fila.retirado_en is not None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El archivo no está disponible.")
            if fila.finalidad in {"portfolio", "producto_presentacion"}:
                pass
            elif fila.propietario_id != actor.cuenta.usuario_id:
                permitido = False
                mk_id = cx.execute(
                    select(makers.c.id).where(makers.c.usuario_id == actor.cuenta.usuario_id)
                ).scalar_one_or_none()
                ev_ped = cx.execute(
                    select(pedidos.c.cliente_id, pedidos.c.maker_id)
                    .select_from(
                        evidencias.join(
                            revisiones_resultado,
                            evidencias.c.revision_id == revisiones_resultado.c.id,
                        ).join(pedidos, revisiones_resultado.c.pedido_id == pedidos.c.id)
                    )
                    .where(evidencias.c.archivo_id == archivo_id)
                ).all()
                for ped in ev_ped:
                    if ped.cliente_id == actor.cuenta.usuario_id or (
                        mk_id is not None and ped.maker_id == mk_id
                    ):
                        permitido = True
                        break
                if not permitido:
                    chat_ped = cx.execute(
                        select(pedidos.c.cliente_id, pedidos.c.maker_id)
                        .select_from(
                            mensaje_archivos.join(
                                mensajes, mensaje_archivos.c.mensaje_id == mensajes.c.id
                            )
                            .join(conversaciones, mensajes.c.conversacion_id == conversaciones.c.id)
                            .join(pedidos, conversaciones.c.pedido_id == pedidos.c.id)
                        )
                        .where(mensaje_archivos.c.archivo_id == archivo_id)
                    ).all()
                    for ped in chat_ped:
                        if ped.cliente_id == actor.cuenta.usuario_id or (
                            mk_id is not None and ped.maker_id == mk_id
                        ):
                            permitido = True
                            break
                if not permitido and mk_id is not None:
                    inv_stl = cx.execute(
                        select(invitaciones_maker.c.id)
                        .select_from(
                            solicitud_versiones.join(
                                invitaciones_maker,
                                solicitud_versiones.c.solicitud_id
                                == invitaciones_maker.c.solicitud_id,
                            )
                        )
                        .where(
                            solicitud_versiones.c.archivo_stl_id == archivo_id,
                            invitaciones_maker.c.maker_id == mk_id,
                        )
                    ).first()
                    if inv_stl is not None:
                        permitido = True
                if not permitido:
                    raise e.ErrorAplicacion(
                        e.RESOURCE_UNAVAILABLE, "El archivo no está disponible."
                    )
            url, expira = almacenamiento.autorizar_url(
                "GET", fila.storage_key, reloj.ahora(), VIGENCIA_URL_SEGUNDOS
            )
            return {
                "id": str(fila.id),
                "estado": fila.estado,
                "url": url,
                "expires_at": expira.isoformat(),
                "metodo": "GET",
            }

    @router.delete("/archivos/{id}", status_code=204)
    def eliminar_archivo(
        id: uuid.UUID,
        version_esperada: Annotated[int, Query(ge=1)],
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> Response:
        archivo_id = id
        validar_clave_idempotencia(idempotency_key)
        with motor.begin() as cx:
            fila = cx.execute(
                select(archivos).where(archivos.c.id == archivo_id).with_for_update()
            ).first()
            if fila is None or fila.propietario_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El archivo no está disponible.")
            if fila.version != version_esperada:
                raise e.ErrorAplicacion(
                    e.VERSION_CONFLICT, "El archivo cambió. Actualizá e intentá de nuevo."
                )
            ahora = reloj.ahora()
            cx.execute(
                update(archivos)
                .where(archivos.c.id == archivo_id)
                .values(
                    estado="retiro_programado",
                    retirar_despues_de=ahora + timedelta(days=DIAS_LIMPIEZA_HUERFANO),
                    version=fila.version + 1,
                )
            )
        return Response(status_code=204)

    return router


def crear_router_storage_local(
    *,
    almacenamiento: AlmacenamientoLocal,
    reloj: Reloj,
) -> APIRouter:
    """Endpoint de transferencia local firmado HMAC (reemplaza bucket S3 en local/prueba)."""
    router = APIRouter(prefix="/__storage", include_in_schema=False)

    @router.put("/{storage_key}")
    async def subir_objeto(
        storage_key: str,
        request: Request,
        exp: int,
        sig: str,
    ) -> dict[str, Any]:
        if not almacenamiento.verificar_firma("PUT", storage_key, exp, sig, reloj.ahora()):
            raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "Firma inválida o vencida.")
        cuerpo = await request.body()
        tamano, sha = almacenamiento.guardar(storage_key, cuerpo)
        return {"ok": True, "tamano_bytes": tamano, "sha256": sha}

    @router.get("/{storage_key}")
    def bajar_objeto(storage_key: str, exp: int, sig: str) -> Response:
        if not almacenamiento.verificar_firma("GET", storage_key, exp, sig, reloj.ahora()):
            raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "Firma inválida o vencida.")
        datos = almacenamiento.leer(storage_key)
        if datos is None:
            return PlainTextResponse("No encontrado", status_code=404)
        return Response(content=datos, media_type="application/octet-stream")

    return router
