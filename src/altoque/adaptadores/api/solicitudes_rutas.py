"""Rutas de solicitudes, estimación, búsqueda PostGIS, rondas, ofertas y aceptación (F05..F10)."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, func, insert, select, update

from altoque.adaptadores.api.identidad import DependenciasIdentidad
from altoque.adaptadores.api.membresias_rutas import tiene_acceso_comercial
from altoque.adaptadores.api.paginacion_http import paginar_lista
from altoque.adaptadores.api.perfiles_rutas import (
    UbicacionInlineInput,
    _buscar_idempotente,
    _guardar_idempotente,
)
from altoque.adaptadores.persistencia.cola import Evento, registrar_evento
from altoque.adaptadores.persistencia.geografia import (
    crear_ubicacion_caba,
    distancia_postgis_metros,
    esta_en_caba,
)
from altoque.adaptadores.persistencia.idempotencia import (
    huella_contenido,
    validar_clave_idempotencia,
)
from altoque.adaptadores.persistencia.tablas import (
    analisis_archivos,
    archivos,
    capacidades_impresora,
    clientes,
    condiciones_pedido,
    conversaciones,
    estimaciones,
    historial_pedidos,
    impresoras,
    invitaciones_maker,
    makers,
    materiales,
    oferta_versiones,
    ofertas,
    participantes_conversacion,
    pedidos,
    propuestas_cambio_oferta,
    rondas_busqueda,
    solicitud_versiones,
    solicitudes,
    ubicaciones,
)
from altoque.aplicacion.identidad import Actor, exigir_rol
from altoque.aplicacion.paginacion import CodificadorCursor, validar_limite
from altoque.aplicacion.puertos import Reloj
from altoque.dominio import errores as e
from altoque.dominio.dinero import formatear_importe
from altoque.dominio.estimacion import calcular_estimacion
from altoque.dominio.geografia import LADO_CELDA_METROS, RADIO_INICIAL_METROS, calcular_zona_mapa
from altoque.dominio.identidad import Rol

DIAS_BORRADOR_SOLICITUD = 90  # PD-12
DIAS_SOLICITUD_ABIERTA = 7  # PD-05
HORAS_VIGENCIA_OFERTA = 72  # PD-05
LIMITE_MAKERS_RONDA = 5  # PD-04


class SolicitudInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int | None = Field(default=None, ge=1)
    archivo_id: uuid.UUID
    unidad: str = Field(pattern="^(mm|cm|m|in)$")
    material_id: uuid.UUID
    color: str | None = Field(default=None, min_length=1)
    cantidad: int = Field(ge=1)
    urgencia: str | None = Field(default=None, min_length=1)
    descripcion: str = Field(min_length=1)
    ubicacion_id: uuid.UUID | None = None
    ubicacion: UbicacionInlineInput | None = None


class PatchSolicitudInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    archivo_id: uuid.UUID | None = None
    unidad: str | None = Field(default=None, pattern="^(mm|cm|m|in)$")
    material_id: uuid.UUID | None = None
    color: str | None = Field(default=None, min_length=1)
    cantidad: int | None = Field(default=None, ge=1)
    urgencia: str | None = Field(default=None, min_length=1)
    descripcion: str | None = Field(default=None, min_length=1)
    ubicacion_id: uuid.UUID | None = None


class VersionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)


class ReintentoRondaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    ronda_anterior_id: uuid.UUID


class RechazoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    motivo: str | None = Field(default=None, min_length=1)


class PlazoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cantidad: int = Field(ge=1)
    unidad: str = Field(pattern="^(horas|dias_corridos)$")


class OfertaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int | None = Field(default=None, ge=1)
    solicitud_version: int = Field(ge=1)
    precio_total: str = Field(pattern=r"^[0-9]+(?:\.[0-9]{1,2})?$")
    moneda: str = Field(pattern="^[A-Z]{3}$")
    plazo: PlazoInput
    condiciones: str = Field(min_length=1)


class PropuestaInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    oferta_version: int = Field(ge=1)
    precio_total: str = Field(pattern=r"^[0-9]+(?:\.[0-9]{1,2})?$")
    plazo: PlazoInput
    observacion: str = Field(min_length=1)


class ResolucionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_esperada: int = Field(ge=1)
    decision: str = Field(pattern="^(aceptar|rechazar)$")
    motivo: str | None = Field(default=None, min_length=1)


def _plazo_timedelta(cantidad: int, unidad: str) -> timedelta:
    return timedelta(hours=cantidad) if unidad == "horas" else timedelta(days=cantidad)


def _ejecutar_ronda_matching(
    cx: Connection,
    *,
    solicitud_id: uuid.UUID,
    version_num: int,
    cliente_id: uuid.UUID,
    ubicacion_id: uuid.UUID,
    material_id: uuid.UUID | None,
    radio_metros: int = RADIO_INICIAL_METROS,
    limite_makers: int = LIMITE_MAKERS_RONDA,
    reloj: Reloj,
    correlacion_id: str,
) -> tuple[uuid.UUID, int]:
    """Evalúa candidatos elegibles dentro de CABA y crea la ronda + invitaciones."""
    ahora = reloj.ahora()
    ub_cli = cx.execute(select(ubicaciones).where(ubicaciones.c.id == ubicacion_id)).first()
    if (
        ub_cli is None
        or ub_cli.latitud is None
        or ub_cli.longitud is None
        or not esta_en_caba(cx, float(ub_cli.latitud), float(ub_cli.longitud))
    ):
        raise e.ErrorAplicacion(
            e.VALIDATION_FAILED,
            "La ubicación de referencia debe estar dentro de CABA.",
            (e.ErrorDeCampo("ubicacion_id", "Fuera de cobertura de CABA."),),
        )

    num_prev = cx.execute(
        select(func.coalesce(func.max(rondas_busqueda.c.numero), 0)).where(
            rondas_busqueda.c.solicitud_id == solicitud_id
        )
    ).scalar_one()
    ronda_id = uuid.uuid4()
    nuevo_num = int(num_prev) + 1
    cx.execute(
        insert(rondas_busqueda).values(
            id=ronda_id,
            solicitud_id=solicitud_id,
            solicitud_version_numero=version_num,
            numero=nuevo_num,
            configuracion_version_id=None,
            radio_metros=radio_metros,
            limite_makers=limite_makers,
            criterios_orden={"orden": ["distancia_metros", "maker_id"], "cobertura": "CABA"},
            estado="completada",
            creado_en=ahora,
        )
    )

    todos_makers = cx.execute(
        select(makers).where(
            makers.c.estado == "habilitado",
            makers.c.disponible.is_(True),
            makers.c.usuario_id != cliente_id,
            makers.c.ubicacion_id.is_not(None),
        )
    ).all()

    candidatos: list[tuple[float, uuid.UUID]] = []
    for mk in todos_makers:
        if not tiene_acceso_comercial(cx, mk.id, ahora):
            continue
        ub_mk = cx.execute(select(ubicaciones).where(ubicaciones.c.id == mk.ubicacion_id)).first()
        if ub_mk is None or ub_mk.latitud is None or ub_mk.longitud is None:
            continue
        if not esta_en_caba(cx, float(ub_mk.latitud), float(ub_mk.longitud)):
            continue
        if material_id is not None:
            cap = cx.execute(
                select(capacidades_impresora.c.id)
                .select_from(
                    impresoras.join(
                        capacidades_impresora,
                        impresoras.c.id == capacidades_impresora.c.impresora_id,
                    )
                )
                .where(
                    impresoras.c.maker_id == mk.id,
                    impresoras.c.estado == "activa",
                    capacidades_impresora.c.material_id == material_id,
                    capacidades_impresora.c.disponible.is_(True),
                )
                .limit(1)
            ).first()
            if cap is None:
                continue
        dist = distancia_postgis_metros(
            cx,
            float(ub_cli.latitud),
            float(ub_cli.longitud),
            float(ub_mk.latitud),
            float(ub_mk.longitud),
        )
        if dist <= radio_metros:
            candidatos.append((dist, mk.id))

    candidatos.sort(key=lambda x: (x[0], str(x[1])))
    elegidos = candidatos[:limite_makers]
    for dist, mk_id in elegidos:
        inv_id = uuid.uuid4()
        cx.execute(
            insert(invitaciones_maker).values(
                id=inv_id,
                ronda_id=ronda_id,
                solicitud_id=solicitud_id,
                maker_id=mk_id,
                estado="pendiente",
                distancia_metros=Decimal(f"{dist:.2f}"),
                respondida_en=None,
                motivo_rechazo=None,
                creado_en=ahora,
            )
        )
        registrar_evento(
            cx,
            Evento(
                tipo="solicitud.invitacion_creada",
                entidad_tipo="invitacion_maker",
                entidad_id=inv_id,
                correlacion_id=correlacion_id,
                clave_evento=f"inv:{inv_id}",
                payload_minimo={"solicitud_id": str(solicitud_id), "maker_id": str(mk_id)},
            ),
            reloj,
        )
    return ronda_id, len(elegidos)


def _serializar_oferta(cx: Connection, oferta: Any, version: Any) -> dict[str, Any]:
    return {
        "id": str(oferta.id),
        "solicitud_id": str(oferta.solicitud_id),
        "maker_id": str(oferta.maker_id),
        "version": int(version.numero),
        "estado": oferta.estado,
        "precio_total": formatear_importe(Decimal(str(version.precio))),
        "moneda": version.moneda,
        "plazo": {"cantidad": int(version.plazo_cantidad), "unidad": version.plazo_unidad},
        "condiciones": version.condiciones,
        "vigente_hasta": version.vence_en.isoformat(),
        "acciones_permitidas": [],
    }


def _serializar_solicitud_resumen(cx: Connection, sol: Any) -> dict[str, Any]:
    salida: dict[str, Any] = {
        "id": str(sol.id),
        "version": int(sol.version_actual),
        "estado": sol.estado,
        "acciones_permitidas": [],
    }
    if sol.expira_en is not None:
        salida["expira_en"] = sol.expira_en.isoformat()
    return salida


def crear_router_solicitudes(
    *,
    motor: Engine,
    deps: DependenciasIdentidad,
    reloj: Reloj,
    codificador: CodificadorCursor,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.post("/solicitudes")
    def crear_solicitud(
        datos: SolicitudInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(datos.model_dump(mode="json"))
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "crear_solicitud", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            arch = cx.execute(
                select(archivos).where(
                    archivos.c.id == datos.archivo_id,
                    archivos.c.propietario_id == actor.cuenta.usuario_id,
                    archivos.c.estado == "habilitado",
                )
            ).first()
            if arch is None:
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "El archivo STL no está habilitado.",
                    (e.ErrorDeCampo("archivo_id", "Archivo inválido o pendiente."),),
                )
            if datos.ubicacion_id is not None:
                ub_id: uuid.UUID = datos.ubicacion_id
                ub = cx.execute(
                    select(ubicaciones).where(
                        ubicaciones.c.id == ub_id,
                        ubicaciones.c.propietario_id == actor.cuenta.usuario_id,
                    )
                ).first()
                if ub is None:
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED,
                        "La ubicación no está disponible.",
                        (e.ErrorDeCampo("ubicacion_id", "Ubicación inválida."),),
                    )
            elif datos.ubicacion is not None:
                ub_id = crear_ubicacion_caba(
                    cx,
                    propietario_id=actor.cuenta.usuario_id,
                    zona_publica=datos.ubicacion.zona_publica,
                    latitud=datos.ubicacion.latitud,
                    longitud=datos.ubicacion.longitud,
                    reloj=reloj,
                )
            else:
                cli_ub = cx.execute(
                    select(clientes.c.ubicacion_id).where(
                        clientes.c.usuario_id == actor.cuenta.usuario_id
                    )
                ).scalar_one_or_none()
                if cli_ub is None:
                    raise e.ErrorAplicacion(
                        e.VALIDATION_FAILED,
                        "Elegí un barrio dentro de CABA.",
                        (e.ErrorDeCampo("ubicacion", "Ubicación requerida en CABA."),),
                    )
                ub_id = uuid.UUID(str(cli_ub))
            ahora = reloj.ahora()
            sol_id = uuid.uuid4()
            cx.execute(
                insert(solicitudes).values(
                    id=sol_id,
                    cliente_id=actor.cuenta.usuario_id,
                    version_actual=1,
                    estado="borrador",
                    expira_en=ahora + timedelta(days=DIAS_BORRADOR_SOLICITUD),
                    creado_en=ahora,
                    tipo="personalizada",
                )
            )
            cx.execute(
                insert(solicitud_versiones).values(
                    solicitud_id=sol_id,
                    numero=1,
                    archivo_stl_id=datos.archivo_id,
                    material_id=datos.material_id,
                    ubicacion_id=ub_id,
                    titulo=datos.descripcion[:80],
                    descripcion=datos.descripcion,
                    color=datos.color,
                    cantidad=datos.cantidad,
                    unidad_declarada=datos.unidad,
                    urgencia=datos.urgencia,
                    publicada_en=None,
                    creado_en=ahora,
                )
            )
            sol = cx.execute(select(solicitudes).where(solicitudes.c.id == sol_id)).first()
            resp = _serializar_solicitud_resumen(cx, sol)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "crear_solicitud", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.patch("/solicitudes/{id}")
    def editar_solicitud(
        id: uuid.UUID,
        datos: PatchSolicitudInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido(
            {"id": str(id), **datos.model_dump(mode="json", exclude_none=True)}
        )
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "editar_solicitud", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            sol = cx.execute(
                select(solicitudes).where(solicitudes.c.id == id).with_for_update()
            ).first()
            if sol is None or sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La solicitud no está disponible.")
            ahora = reloj.ahora()
            if sol.expira_en is not None and sol.expira_en <= ahora:
                if sol.estado == "borrador":
                    raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El borrador venció.")
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La solicitud ya venció.")
            if sol.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La solicitud cambió.")

            # PD-05: tras enviar, edición permitida solo antes de la 1ª oferta publicada.
            if sol.estado == "enviada":
                tiene_oferta = cx.execute(
                    select(ofertas.c.id).where(ofertas.c.solicitud_id == id).limit(1)
                ).first()
                if tiene_oferta is not None:
                    raise e.ErrorAplicacion(
                        e.REQUEST_CLOSED,
                        "No se puede editar la solicitud después de la primera oferta.",
                    )
            elif sol.estado != "borrador":
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La solicitud no admite edición.")

            ver_prev = cx.execute(
                select(solicitud_versiones).where(
                    solicitud_versiones.c.solicitud_id == id,
                    solicitud_versiones.c.numero == sol.version_actual,
                )
            ).first()
            assert ver_prev is not None
            nueva_ver = int(sol.version_actual) + 1
            archivo_id = datos.archivo_id or ver_prev.archivo_stl_id
            mat_id = datos.material_id or ver_prev.material_id
            ub_id = datos.ubicacion_id or ver_prev.ubicacion_id
            cx.execute(
                insert(solicitud_versiones).values(
                    solicitud_id=id,
                    numero=nueva_ver,
                    archivo_stl_id=archivo_id,
                    material_id=mat_id,
                    ubicacion_id=ub_id,
                    titulo=(datos.descripcion or ver_prev.descripcion or "")[:80],
                    descripcion=datos.descripcion or ver_prev.descripcion,
                    color=datos.color if datos.color is not None else ver_prev.color,
                    cantidad=datos.cantidad if datos.cantidad is not None else ver_prev.cantidad,
                    unidad_declarada=datos.unidad or ver_prev.unidad_declarada,
                    urgencia=datos.urgencia if datos.urgencia is not None else ver_prev.urgencia,
                    publicada_en=ahora if sol.estado == "enviada" else None,
                    creado_en=ahora,
                )
            )
            nuevo_expira = (
                ahora + timedelta(days=DIAS_BORRADOR_SOLICITUD)
                if sol.estado == "borrador"
                else sol.expira_en
            )
            cx.execute(
                update(solicitudes)
                .where(solicitudes.c.id == id)
                .values(version_actual=nueva_ver, expira_en=nuevo_expira)
            )
            if sol.estado == "enviada":
                cx.execute(
                    update(invitaciones_maker)
                    .where(
                        invitaciones_maker.c.solicitud_id == id,
                        invitaciones_maker.c.estado == "pendiente",
                    )
                    .values(estado="reemplazada")
                )
                assert ub_id is not None
                _ejecutar_ronda_matching(
                    cx,
                    solicitud_id=id,
                    version_num=nueva_ver,
                    cliente_id=actor.cuenta.usuario_id,
                    ubicacion_id=ub_id,
                    material_id=mat_id,
                    reloj=reloj,
                    correlacion_id=request.state.request_id,
                )
            sol_act = cx.execute(select(solicitudes).where(solicitudes.c.id == id)).first()
            resp = _serializar_solicitud_resumen(cx, sol_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "editar_solicitud", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/solicitudes/{id}/enviar")
    def enviar_solicitud(
        id: uuid.UUID,
        datos: VersionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "enviar_solicitud", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            sol = cx.execute(
                select(solicitudes).where(solicitudes.c.id == id).with_for_update()
            ).first()
            if sol is None or sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La solicitud no está disponible.")
            ahora = reloj.ahora()
            if sol.estado == "enviada":
                return _serializar_solicitud_resumen(cx, sol)
            if sol.estado != "borrador":
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La solicitud no puede enviarse.")
            if sol.expira_en is not None and sol.expira_en <= ahora:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "El borrador venció.")
            if sol.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La solicitud cambió.")

            ver = cx.execute(
                select(solicitud_versiones).where(
                    solicitud_versiones.c.solicitud_id == id,
                    solicitud_versiones.c.numero == sol.version_actual,
                )
            ).first()
            assert ver is not None and ver.ubicacion_id is not None
            ronda_id, invitados = _ejecutar_ronda_matching(
                cx,
                solicitud_id=id,
                version_num=sol.version_actual,
                cliente_id=actor.cuenta.usuario_id,
                ubicacion_id=ver.ubicacion_id,
                material_id=ver.material_id,
                reloj=reloj,
                correlacion_id=request.state.request_id,
            )
            expira = ahora + timedelta(days=DIAS_SOLICITUD_ABIERTA)
            cx.execute(
                update(solicitudes)
                .where(solicitudes.c.id == id)
                .values(estado="enviada", expira_en=expira)
            )
            cx.execute(
                update(solicitud_versiones)
                .where(
                    solicitud_versiones.c.solicitud_id == id,
                    solicitud_versiones.c.numero == sol.version_actual,
                )
                .values(publicada_en=ahora)
            )
            sol_act = cx.execute(select(solicitudes).where(solicitudes.c.id == id)).first()
            resp = _serializar_solicitud_resumen(cx, sol_act)
            resp["ronda_id"] = str(ronda_id)
            resp["invitados_count"] = invitados
            if invitados == 0:
                resp["acciones_permitidas"] = ["volver_a_buscar"]
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "enviar_solicitud", clave, huella, 200, resp, reloj
            )
            return resp

    @router.get("/solicitudes/{id}/estimacion")
    def get_estimacion(
        id: uuid.UUID, actor: Annotated[Actor, Depends(deps.actor)]
    ) -> dict[str, Any]:
        with motor.begin() as cx:
            sol = cx.execute(select(solicitudes).where(solicitudes.c.id == id)).first()
            if sol is None or sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La solicitud no está disponible.")
            ver = cx.execute(
                select(solicitud_versiones).where(
                    solicitud_versiones.c.solicitud_id == id,
                    solicitud_versiones.c.numero == sol.version_actual,
                )
            ).first()
            assert ver is not None
            mat = cx.execute(select(materiales).where(materiales.c.id == ver.material_id)).first()
            analisis = cx.execute(
                select(analisis_archivos)
                .where(analisis_archivos.c.archivo_id == ver.archivo_stl_id)
                .order_by(analisis_archivos.c.creado_en.desc())
                .limit(1)
            ).first()
            res = calcular_estimacion(
                cantidad=int(ver.cantidad),
                material_codigo=mat.codigo if mat else "PLA",
                volumen_mm3=(
                    Decimal(str(analisis.volumen_geometrico_mm3))
                    if analisis and analisis.volumen_geometrico_mm3 is not None
                    else None
                ),
                analisis_estado=analisis.estado if analisis else None,
            )
            est_id = uuid.uuid4()
            cx.execute(
                insert(estimaciones).values(
                    id=est_id,
                    solicitud_id=id,
                    solicitud_version_numero=sol.version_actual,
                    analisis_archivo_id=analisis.id if analisis else None,
                    metodo=res.metodo,
                    version_metodo=res.version_metodo,
                    parametros=res.parametros,
                    monto_desde=res.monto_desde,
                    monto_hasta=res.monto_hasta,
                    moneda=res.moneda,
                    estado=res.estado,
                    advertencias=list(res.advertencias),
                    creado_en=reloj.ahora(),
                )
            )
            salida: dict[str, Any] = {
                "id": str(est_id),
                "estado": res.estado,
                "moneda": res.moneda,
                "metodo": res.metodo,
                "version_metodo": res.version_metodo,
                "advertencias": list(res.advertencias),
            }
            if res.monto_desde is not None and res.monto_hasta is not None:
                salida["monto_desde"] = formatear_importe(res.monto_desde)
                salida["monto_hasta"] = formatear_importe(res.monto_hasta)
            return salida

    @router.get("/makers")
    def buscar_makers(
        lat: Annotated[float | None, Query(ge=-90, le=90)] = None,
        lon: Annotated[float | None, Query(ge=-180, le=180)] = None,
        radio_metros: Annotated[int, Query(ge=100, le=50000)] = RADIO_INICIAL_METROS,
        material_id: Annotated[uuid.UUID | None, Query()] = None,
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        validar_limite(limit)
        ahora = reloj.ahora()
        with motor.connect() as cx:
            if lat is not None and lon is not None and not esta_en_caba(cx, lat, lon):
                raise e.ErrorAplicacion(
                    e.VALIDATION_FAILED,
                    "La búsqueda del piloto opera dentro de CABA.",
                    (e.ErrorDeCampo("lat", "Coordenada fuera de CABA."),),
                )
            from sqlalchemy import text as sql_text

            filtro_mat = (
                "AND EXISTS (SELECT 1 FROM impresoras imp "
                "JOIN capacidades_impresora ci ON ci.impresora_id = imp.id "
                "WHERE imp.maker_id = mk.id AND imp.estado = 'activa' "
                "AND ci.disponible = TRUE AND ci.material_id = :material_id)"
                if material_id is not None
                else ""
            )
            filas = cx.execute(
                sql_text(
                    f"""
                    SELECT mk.id, mk.nombre_publico, mk.descripcion, mk.estado, mk.disponible,
                           ub.latitud, ub.longitud, ub.zona_publica,
                           ARRAY(
                             SELECT DISTINCT mat.codigo
                             FROM impresoras imp2
                             JOIN capacidades_impresora ci2 ON ci2.impresora_id = imp2.id
                             JOIN materiales mat ON mat.id = ci2.material_id
                             WHERE imp2.maker_id = mk.id
                               AND imp2.estado = 'activa'
                               AND ci2.disponible = TRUE
                             ORDER BY mat.codigo
                           ) AS capacidades
                    FROM makers mk
                    JOIN ubicaciones ub ON ub.id = mk.ubicacion_id
                    WHERE mk.estado = 'habilitado'
                      AND mk.disponible = TRUE
                      AND ub.latitud IS NOT NULL
                      AND ub.longitud IS NOT NULL
                      AND EXISTS (
                        SELECT 1 FROM membresias_maker mm
                        JOIN periodos_membresia pm ON pm.membresia_id = mm.id
                        WHERE mm.maker_id = mk.id
                          AND pm.estado = 'vigente'
                          AND pm.inicio_en <= :ahora
                          AND pm.fin_en > :ahora
                      )
                      {filtro_mat}
                    """
                ),
                {"ahora": ahora, "material_id": material_id},
            ).all()

            from altoque.dominio.geografia import Coordenada, distancia_metros

            resultados: list[tuple[float, str, dict[str, Any]]] = []
            for f in filas:
                z = calcular_zona_mapa(float(f.latitud), float(f.longitud))
                dist = 0.0
                if lat is not None and lon is not None:
                    dist = distancia_metros(Coordenada(lat, lon), Coordenada(z.lat, z.lon))
                    if dist > radio_metros:
                        continue
                item: dict[str, Any] = {
                    "id": str(f.id),
                    "nombre_publico": f.nombre_publico,
                    "estado": f.estado,
                    "disponible": bool(f.disponible),
                    "capacidades": list(f.capacidades or ()),
                    "acciones_permitidas": [],
                    "zona_mapa": {
                        "latitud": round(z.lat, 5),
                        "longitud": round(z.lon, 5),
                        "lado_metros": LADO_CELDA_METROS,
                    },
                }
                if f.descripcion:
                    item["descripcion"] = f.descripcion
                if f.zona_publica:
                    item["zona_publica"] = f.zona_publica
                if lat is not None and lon is not None:
                    item["distancia_metros"] = round(dist, 0)
                resultados.append((dist, str(f.id), item))
            resultados.sort(key=lambda x: (x[0], x[1]))
            ambito = f"makers:{lat}:{lon}:{radio_metros}:{material_id}"
            return paginar_lista(
                codificador,
                [r[2] for r in resultados],
                limit=limit,
                cursor=cursor,
                ambito=ambito,
            )

    @router.post("/solicitudes/{id}/rondas")
    def nueva_ronda(
        id: uuid.UUID,
        datos: ReintentoRondaInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(motor, actor.cuenta.usuario_id, "nueva_ronda", clave, huella)
        if previo is not None:
            return previo[1]
        with motor.begin() as cx:
            sol = cx.execute(
                select(solicitudes).where(solicitudes.c.id == id).with_for_update()
            ).first()
            if sol is None or sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La solicitud no está disponible.")
            ahora = reloj.ahora()
            if sol.estado != "enviada" or (sol.expira_en and sol.expira_en <= ahora):
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La solicitud no está abierta.")
            if sol.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La solicitud cambió.")
            ultima = cx.execute(
                select(rondas_busqueda)
                .where(
                    rondas_busqueda.c.solicitud_id == id,
                    rondas_busqueda.c.solicitud_version_numero == sol.version_actual,
                )
                .order_by(rondas_busqueda.c.numero.desc())
                .limit(1)
            ).first()
            if ultima is None or ultima.id != datos.ronda_anterior_id:
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La ronda indicada no es la última.")
            invs = cx.execute(
                select(func.count())
                .select_from(invitaciones_maker)
                .where(invitaciones_maker.c.ronda_id == ultima.id)
            ).scalar_one()
            if int(invs) > 0:
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La última ronda registró invitaciones.")
            ver = cx.execute(
                select(solicitud_versiones).where(
                    solicitud_versiones.c.solicitud_id == id,
                    solicitud_versiones.c.numero == sol.version_actual,
                )
            ).first()
            assert ver is not None and ver.ubicacion_id is not None
            ronda_id, count = _ejecutar_ronda_matching(
                cx,
                solicitud_id=id,
                version_num=sol.version_actual,
                cliente_id=actor.cuenta.usuario_id,
                ubicacion_id=ver.ubicacion_id,
                material_id=ver.material_id,
                radio_metros=int(ultima.radio_metros),
                limite_makers=int(ultima.limite_makers),
                reloj=reloj,
                correlacion_id=request.state.request_id,
            )
            resp = {
                "id": str(id),
                "version": int(sol.version_actual),
                "estado": sol.estado,
                "ronda_id": str(ronda_id),
                "invitados_count": count,
                "acciones_permitidas": ["volver_a_buscar"] if count == 0 else [],
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "nueva_ronda", clave, huella, 200, resp, reloj
            )
            return resp

    @router.get("/makers/me/invitaciones")
    def listar_invitaciones(
        actor: Annotated[Actor, Depends(deps.actor)],
        estado: Annotated[str | None, Query()] = None,
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        validar_limite(limit)
        with motor.connect() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if mk is None:
                return {"items": [], "next_cursor": None}
            q = select(invitaciones_maker).where(invitaciones_maker.c.maker_id == mk.id)
            if estado:
                q = q.where(invitaciones_maker.c.estado == estado)
            filas = cx.execute(q.order_by(invitaciones_maker.c.creado_en.desc())).all()
            items: list[dict[str, Any]] = []
            for f in filas:
                sol_row = cx.execute(
                    select(solicitudes.c.version_actual).where(solicitudes.c.id == f.solicitud_id)
                ).first()
                sv_num = int(sol_row.version_actual) if sol_row else 1
                sv_row = cx.execute(
                    select(solicitud_versiones).where(
                        solicitud_versiones.c.solicitud_id == f.solicitud_id,
                        solicitud_versiones.c.numero == sv_num,
                    )
                ).first()
                mat_nombre: str | None = None
                if sv_row is not None and sv_row.material_id is not None:
                    mat_nombre = cx.execute(
                        select(materiales.c.codigo).where(materiales.c.id == sv_row.material_id)
                    ).scalar_one_or_none()
                item_inv: dict[str, Any] = {
                    "id": str(f.id),
                    "solicitud_id": str(f.solicitud_id),
                    "ronda_id": str(f.ronda_id),
                    "estado": f.estado,
                    "distancia_metros": float(f.distancia_metros or 0),
                    "solicitud_version": sv_num,
                }
                if sv_row is not None:
                    if sv_row.archivo_stl_id is not None:
                        item_inv["archivo_id"] = str(sv_row.archivo_stl_id)
                    if sv_row.descripcion:
                        item_inv["solicitud_descripcion"] = sv_row.descripcion
                    if sv_row.cantidad is not None:
                        item_inv["cantidad"] = int(sv_row.cantidad)
                    if sv_row.color:
                        item_inv["color"] = sv_row.color
                if mat_nombre:
                    item_inv["material"] = str(mat_nombre)
                of_row = cx.execute(
                    select(ofertas).where(
                        ofertas.c.solicitud_id == f.solicitud_id,
                        ofertas.c.maker_id == mk.id,
                    )
                ).first()
                if of_row is not None:
                    of_ver = cx.execute(
                        select(oferta_versiones).where(
                            oferta_versiones.c.oferta_id == of_row.id,
                            oferta_versiones.c.numero == of_row.version_actual,
                        )
                    ).first()
                    if of_ver is not None:
                        item_inv["oferta"] = _serializar_oferta(cx, of_row, of_ver)
                    props = cx.execute(
                        select(propuestas_cambio_oferta)
                        .where(propuestas_cambio_oferta.c.oferta_id == of_row.id)
                        .order_by(propuestas_cambio_oferta.c.creada_en.desc())
                    ).all()
                    item_inv["propuestas_cambio"] = [
                        {
                            "id": str(pr.id),
                            "version_origen": int(pr.version_origen),
                            "precio_total_propuesto": formatear_importe(
                                Decimal(str(pr.precio_total_propuesto))
                            ),
                            "moneda": str(pr.moneda),
                            "plazo_cantidad": int(pr.plazo_cantidad),
                            "plazo_unidad": str(pr.plazo_unidad),
                            "observacion": str(pr.observacion),
                            "estado": str(pr.estado),
                            "creada_en": pr.creada_en.isoformat(),
                        }
                        for pr in props
                    ]
                items.append(item_inv)
            ambito = f"inv:{actor.cuenta.usuario_id}:{estado or '*'}"
            return paginar_lista(codificador, items, limit=limit, cursor=cursor, ambito=ambito)

    @router.get("/invitaciones/{id}")
    def get_invitacion(
        id: uuid.UUID, actor: Annotated[Actor, Depends(deps.actor)]
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        with motor.connect() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            inv = cx.execute(
                select(invitaciones_maker).where(invitaciones_maker.c.id == id)
            ).first()
            if mk is None or inv is None or inv.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La invitación no está disponible.")
            return {
                "id": str(inv.id),
                "solicitud_id": str(inv.solicitud_id),
                "ronda_id": str(inv.ronda_id),
                "estado": inv.estado,
                "distancia_metros": float(inv.distancia_metros or 0),
                "acciones_permitidas": [],
            }

    @router.post("/invitaciones/{id}/rechazo")
    def rechazar_invitacion(
        id: uuid.UUID,
        datos: RechazoInput,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "rechazar_invitacion", clave, huella
        )
        if previo is not None:
            return previo[1]
        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            inv = cx.execute(
                select(invitaciones_maker).where(invitaciones_maker.c.id == id).with_for_update()
            ).first()
            if mk is None or inv is None or inv.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La invitación no está disponible.")
            cx.execute(
                update(invitaciones_maker)
                .where(invitaciones_maker.c.id == id)
                .values(
                    estado="rechazada",
                    motivo_rechazo=datos.motivo,
                    respondida_en=reloj.ahora(),
                )
            )
            resp = {"id": str(id), "estado": "rechazada"}
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "rechazar_invitacion", clave, huella, 200, resp, reloj
            )
            return resp

    @router.get("/solicitudes/{id}/ofertas")
    def listar_ofertas_solicitud(
        id: uuid.UUID,
        actor: Annotated[Actor, Depends(deps.actor)],
        cursor: Annotated[str | None, Query()] = None,
        limit: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        with motor.connect() as cx:
            sol = cx.execute(select(solicitudes).where(solicitudes.c.id == id)).first()
            if sol is None or sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La solicitud no está disponible.")
            filas = cx.execute(select(ofertas).where(ofertas.c.solicitud_id == id)).all()
            items = []
            for of in filas:
                ver = cx.execute(
                    select(oferta_versiones).where(
                        oferta_versiones.c.oferta_id == of.id,
                        oferta_versiones.c.numero == of.version_actual,
                    )
                ).first()
                if ver is not None:
                    items.append(_serializar_oferta(cx, of, ver))
            ambito = f"ofertas:{actor.cuenta.usuario_id}:{id}"
            return paginar_lista(codificador, items, limit=limit, cursor=cursor, ambito=ambito)

    @router.post("/solicitudes/{id}/ofertas")
    def crear_oferta(
        id: uuid.UUID,
        datos: OfertaInput,
        request: Request,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(motor, actor.cuenta.usuario_id, "crear_oferta", clave, huella)
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            if mk is None:
                raise e.ErrorAplicacion(e.ACTION_FORBIDDEN, "Perfil maker requerido.")
            ahora = reloj.ahora()
            if not tiene_acceso_comercial(cx, mk.id, ahora):
                raise e.ErrorAplicacion(
                    e.MEMBERSHIP_REQUIRED, "Necesitás una membresía vigente para ofertar."
                )
            sol = cx.execute(
                select(solicitudes).where(solicitudes.c.id == id).with_for_update()
            ).first()
            if sol is None or sol.estado != "enviada":
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La solicitud no acepta ofertas.")
            if sol.expira_en is not None and sol.expira_en <= ahora:
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La solicitud venció.")
            if sol.cliente_id == actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "No podés ofertar en tu propia solicitud."
                )
            if sol.version_actual != datos.solicitud_version:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La solicitud cambió de versión.")
            inv = cx.execute(
                select(invitaciones_maker).where(
                    invitaciones_maker.c.solicitud_id == id,
                    invitaciones_maker.c.maker_id == mk.id,
                    invitaciones_maker.c.estado == "pendiente",
                )
            ).first()
            if inv is None:
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "No tenés una invitación vigente para esta solicitud."
                )

            of_id = uuid.uuid4()
            cx.execute(
                insert(ofertas).values(
                    id=of_id,
                    solicitud_id=id,
                    maker_id=mk.id,
                    version_actual=1,
                    estado="publicada",
                    creado_en=ahora,
                )
            )
            vence = ahora + timedelta(hours=HORAS_VIGENCIA_OFERTA)
            cx.execute(
                insert(oferta_versiones).values(
                    oferta_id=of_id,
                    numero=1,
                    solicitud_id=id,
                    solicitud_version_numero=datos.solicitud_version,
                    maker_id=mk.id,
                    invitacion_id=inv.id,
                    configuracion_contratacion_version_id=None,
                    precio=Decimal(datos.precio_total),
                    moneda=datos.moneda,
                    plazo_cantidad=datos.plazo.cantidad,
                    plazo_unidad=datos.plazo.unidad,
                    vence_en=vence,
                    condiciones=datos.condiciones,
                    observaciones=None,
                    creado_en=ahora,
                    origen="personalizada",
                )
            )
            cx.execute(
                update(invitaciones_maker)
                .where(invitaciones_maker.c.id == inv.id)
                .values(estado="respondida", respondida_en=ahora)
            )
            registrar_evento(
                cx,
                Evento(
                    tipo="oferta.publicada",
                    entidad_tipo="oferta",
                    entidad_id=of_id,
                    correlacion_id=request.state.request_id,
                    clave_evento=f"oferta:{of_id}:v1",
                    payload_minimo={
                        "oferta_id": str(of_id),
                        "solicitud_id": str(id),
                        "destinatario_id": str(sol.cliente_id),
                        "version": 1,
                    },
                ),
                reloj,
            )
            of_row = cx.execute(select(ofertas).where(ofertas.c.id == of_id)).first()
            ver_row = cx.execute(
                select(oferta_versiones).where(
                    oferta_versiones.c.oferta_id == of_id, oferta_versiones.c.numero == 1
                )
            ).first()
            resp = _serializar_oferta(cx, of_row, ver_row)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "crear_oferta", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/ofertas/{id}/versiones")
    def nueva_version_oferta(
        id: uuid.UUID,
        datos: OfertaInput,
        request: Request,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "version_oferta", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]

        with motor.begin() as cx:
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            of = cx.execute(select(ofertas).where(ofertas.c.id == id).with_for_update()).first()
            if mk is None or of is None or of.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La oferta no está disponible.")
            if datos.version_esperada is not None and of.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La oferta cambió.")
            ahora = reloj.ahora()
            if not tiene_acceso_comercial(cx, mk.id, ahora):
                raise e.ErrorAplicacion(e.MEMBERSHIP_REQUIRED, "Membresía vencida.")
            sol = cx.execute(select(solicitudes).where(solicitudes.c.id == of.solicitud_id)).first()
            assert sol is not None
            nuevo_num = int(of.version_actual) + 1
            cx.execute(
                insert(oferta_versiones).values(
                    oferta_id=id,
                    numero=nuevo_num,
                    solicitud_id=of.solicitud_id,
                    solicitud_version_numero=datos.solicitud_version,
                    maker_id=mk.id,
                    invitacion_id=None,
                    precio=Decimal(datos.precio_total),
                    moneda=datos.moneda,
                    plazo_cantidad=datos.plazo.cantidad,
                    plazo_unidad=datos.plazo.unidad,
                    vence_en=ahora + timedelta(hours=HORAS_VIGENCIA_OFERTA),
                    condiciones=datos.condiciones,
                    creado_en=ahora,
                    origen="personalizada",
                )
            )
            cx.execute(update(ofertas).where(ofertas.c.id == id).values(version_actual=nuevo_num))
            registrar_evento(
                cx,
                Evento(
                    tipo="oferta.publicada",
                    entidad_tipo="oferta",
                    entidad_id=id,
                    correlacion_id=request.state.request_id,
                    clave_evento=f"oferta:{id}:v{nuevo_num}",
                    payload_minimo={
                        "oferta_id": str(id),
                        "solicitud_id": str(of.solicitud_id),
                        "destinatario_id": str(sol.cliente_id),
                        "version": nuevo_num,
                    },
                ),
                reloj,
            )
            of_act = cx.execute(select(ofertas).where(ofertas.c.id == id)).first()
            ver_act = cx.execute(
                select(oferta_versiones).where(
                    oferta_versiones.c.oferta_id == id, oferta_versiones.c.numero == nuevo_num
                )
            ).first()
            resp = _serializar_oferta(cx, of_act, ver_act)
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "version_oferta", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/ofertas/{id}/propuestas-cambio")
    def proponer_cambio(
        id: uuid.UUID,
        datos: PropuestaInput,
        response: Response,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "proponer_cambio", clave, huella
        )
        if previo is not None:
            response.status_code = previo[0]
            return previo[1]
        with motor.begin() as cx:
            of = cx.execute(select(ofertas).where(ofertas.c.id == id)).first()
            if of is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La oferta no está disponible.")
            sol = cx.execute(select(solicitudes).where(solicitudes.c.id == of.solicitud_id)).first()
            if sol is None or sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La oferta no está disponible.")
            prop_id = uuid.uuid4()
            cx.execute(
                insert(propuestas_cambio_oferta).values(
                    id=prop_id,
                    oferta_id=id,
                    version_origen=datos.oferta_version,
                    cliente_id=actor.cuenta.usuario_id,
                    precio_total_propuesto=Decimal(datos.precio_total),
                    moneda="ARS",
                    plazo_cantidad=datos.plazo.cantidad,
                    plazo_unidad=datos.plazo.unidad,
                    observacion=datos.observacion,
                    estado="pendiente",
                    creada_en=reloj.ahora(),
                )
            )
            resp = {"id": str(prop_id), "estado": "pendiente", "oferta_id": str(id)}
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "proponer_cambio", clave, huella, 201, resp, reloj
            )
            response.status_code = 201
            return resp

    @router.post("/propuestas-cambio/{id}/resolucion")
    def resolver_propuesta(
        id: uuid.UUID,
        datos: ResolucionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        exigir_rol(actor, Rol.MAKER)
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "resolver_propuesta", clave, huella
        )
        if previo is not None:
            return previo[1]
        with motor.begin() as cx:
            prop = cx.execute(
                select(propuestas_cambio_oferta)
                .where(propuestas_cambio_oferta.c.id == id)
                .with_for_update()
            ).first()
            if prop is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La propuesta no está disponible.")
            mk = cx.execute(
                select(makers).where(makers.c.usuario_id == actor.cuenta.usuario_id)
            ).first()
            of = cx.execute(
                select(ofertas).where(ofertas.c.id == prop.oferta_id).with_for_update()
            ).first()
            if mk is None or of is None or of.maker_id != mk.id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La propuesta no está disponible.")
            ahora = reloj.ahora()
            if datos.decision == "aceptar":
                nuevo_num = int(of.version_actual) + 1
                sol = cx.execute(
                    select(solicitudes).where(solicitudes.c.id == of.solicitud_id)
                ).first()
                assert sol is not None
                cx.execute(
                    insert(oferta_versiones).values(
                        oferta_id=of.id,
                        numero=nuevo_num,
                        solicitud_id=of.solicitud_id,
                        solicitud_version_numero=sol.version_actual,
                        maker_id=mk.id,
                        precio=prop.precio_total_propuesto,
                        moneda=prop.moneda,
                        plazo_cantidad=prop.plazo_cantidad,
                        plazo_unidad=prop.plazo_unidad,
                        vence_en=ahora + timedelta(hours=HORAS_VIGENCIA_OFERTA),
                        condiciones=prop.observacion,
                        creado_en=ahora,
                        origen="contraoferta_aceptada",
                    )
                )
                cx.execute(
                    update(ofertas).where(ofertas.c.id == of.id).values(version_actual=nuevo_num)
                )
                cx.execute(
                    update(propuestas_cambio_oferta)
                    .where(propuestas_cambio_oferta.c.id == id)
                    .values(
                        estado="aceptada",
                        version_resultante=nuevo_num,
                        resuelta_por=actor.cuenta.usuario_id,
                        resuelta_en=ahora,
                    )
                )
                registrar_evento(
                    cx,
                    Evento(
                        tipo="oferta.publicada",
                        entidad_tipo="oferta",
                        entidad_id=of.id,
                        correlacion_id=request.state.request_id,
                        clave_evento=f"oferta:{of.id}:v{nuevo_num}",
                        payload_minimo={
                            "oferta_id": str(of.id),
                            "solicitud_id": str(of.solicitud_id),
                            "destinatario_id": str(sol.cliente_id),
                            "version": nuevo_num,
                        },
                    ),
                    reloj,
                )
                resp = {"id": str(id), "estado": "aceptada", "version_resultante": nuevo_num}
            else:
                cx.execute(
                    update(propuestas_cambio_oferta)
                    .where(propuestas_cambio_oferta.c.id == id)
                    .values(
                        estado="rechazada",
                        resuelta_por=actor.cuenta.usuario_id,
                        resuelta_en=ahora,
                    )
                )
                resp = {"id": str(id), "estado": "rechazada"}
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "resolver_propuesta", clave, huella, 200, resp, reloj
            )
            return resp

    @router.post("/ofertas/{id}/aceptar")
    def aceptar_oferta(
        id: uuid.UUID,
        datos: VersionInput,
        request: Request,
        actor: Annotated[Actor, Depends(deps.actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        """C-04: aceptación atómica, cierre de alternativas y creación de pedido + chat."""
        clave = validar_clave_idempotencia(idempotency_key)
        huella = huella_contenido({"id": str(id), **datos.model_dump(mode="json")})
        previo = _buscar_idempotente(
            motor, actor.cuenta.usuario_id, "aceptar_oferta", clave, huella
        )
        if previo is not None:
            return previo[1]

        with motor.begin() as cx:
            # Lock en orden canónico: SIEMPRE primero `solicitudes` y luego `ofertas`
            # para evitar deadlocks cuando se aceptan dos ofertas a la vez (CP-X-01).
            sol_id_row = cx.execute(
                select(ofertas.c.solicitud_id).where(ofertas.c.id == id)
            ).first()
            if sol_id_row is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La oferta no está disponible.")
            sol = cx.execute(
                select(solicitudes)
                .where(solicitudes.c.id == sol_id_row.solicitud_id)
                .with_for_update()
            ).first()
            if sol is None or sol.cliente_id != actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La oferta no está disponible.")
            of = cx.execute(select(ofertas).where(ofertas.c.id == id).with_for_update()).first()
            if of is None:
                raise e.ErrorAplicacion(e.RESOURCE_UNAVAILABLE, "La oferta no está disponible.")
            mk = cx.execute(select(makers).where(makers.c.id == of.maker_id)).first()
            assert mk is not None
            # Bloqueo estricto de autocontratación (ADR-004).
            if mk.usuario_id == actor.cuenta.usuario_id:
                raise e.ErrorAplicacion(
                    e.ACTION_FORBIDDEN, "No podés aceptar una oferta de tu propio perfil maker."
                )

            pedido_existente = cx.execute(
                select(pedidos).where(pedidos.c.solicitud_id == sol.id)
            ).first()
            if pedido_existente is not None:
                if pedido_existente.clave_aceptacion == clave:
                    return {
                        "id": str(pedido_existente.id),
                        "version": int(pedido_existente.version),
                        "estado": pedido_existente.estado,
                        "solicitud_id": str(sol.id),
                        "maker_id": str(pedido_existente.maker_id),
                    }
                raise e.ErrorAplicacion(
                    e.REQUEST_CLOSED, "La solicitud ya fue confirmada con otra oferta."
                )

            ahora = reloj.ahora()
            if sol.estado != "enviada" or (sol.expira_en and sol.expira_en <= ahora):
                raise e.ErrorAplicacion(e.REQUEST_CLOSED, "La solicitud ya no está abierta.")
            if of.version_actual != datos.version_esperada:
                raise e.ErrorAplicacion(e.VERSION_CONFLICT, "La oferta cambió de versión.")
            ver = cx.execute(
                select(oferta_versiones).where(
                    oferta_versiones.c.oferta_id == id,
                    oferta_versiones.c.numero == of.version_actual,
                )
            ).first()
            assert ver is not None
            if ver.vence_en <= ahora:
                raise e.ErrorAplicacion(e.OFFER_EXPIRED, "La oferta venció.")
            if not tiene_acceso_comercial(cx, mk.id, ahora):
                raise e.ErrorAplicacion(
                    e.MEMBERSHIP_REQUIRED, "La membresía del maker no está vigente."
                )

            pedido_id = uuid.uuid4()
            conv_id = uuid.uuid4()
            cx.execute(
                insert(pedidos).values(
                    id=pedido_id,
                    solicitud_id=sol.id,
                    oferta_id=of.id,
                    oferta_version_numero=ver.numero,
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
                    precio_pieza=ver.precio,
                    moneda=ver.moneda,
                    total_cliente_acordado=ver.precio,
                    fijadas_en=ahora,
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
                    motivo="Oferta aceptada",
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
            cx.execute(
                update(solicitudes).where(solicitudes.c.id == sol.id).values(estado="confirmada")
            )
            cx.execute(update(ofertas).where(ofertas.c.id == of.id).values(estado="aceptada"))
            cx.execute(
                update(ofertas)
                .where(ofertas.c.solicitud_id == sol.id, ofertas.c.id != of.id)
                .values(estado="cerrada")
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
                "solicitud_id": str(sol.id),
                "maker_id": str(mk.id),
                "conversacion_id": str(conv_id),
                "total": formatear_importe(Decimal(str(ver.precio))),
                "moneda": ver.moneda,
            }
            _guardar_idempotente(
                cx, actor.cuenta.usuario_id, "aceptar_oferta", clave, huella, 200, resp, reloj
            )
            return resp

    return router
