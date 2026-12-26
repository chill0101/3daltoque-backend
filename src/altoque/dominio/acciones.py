"""Catálogo de acciones permitidas (docs/diseno/acciones-permitidas.md)."""

CREAR_PERFIL_MAKER = "crear_perfil_maker"
HABILITAR_MAKER = "habilitar_maker"
VOLVER_A_BUSCAR = "volver_a_buscar"
CANCELAR_PEDIDO_POR_INASISTENCIA = "cancelar_pedido_por_inasistencia"
APROBAR_REAPERTURA = "aprobar_reapertura"
RECHAZAR_REAPERTURA = "rechazar_reapertura"
AUTORIZAR_DEVOLUCION = "autorizar_devolucion"
BLOQUEAR_USUARIO = "bloquear_usuario"
DESBLOQUEAR_USUARIO = "desbloquear_usuario"
MODERAR_PUBLICACION = "moderar_publicacion"
CONCILIAR_COMPRA = "conciliar_compra"
ASIGNAR_FUNDADOR = "asignar_fundador"
CONFIGURAR_MEMBRESIA = "configurar_membresia"
CONSULTAR_REPORTES = "consultar_reportes"

ACCIONES_POR_CAPACIDAD_ADMIN: dict[str, tuple[str, ...]] = {
    "soporte": (
        CANCELAR_PEDIDO_POR_INASISTENCIA,
        APROBAR_REAPERTURA,
        RECHAZAR_REAPERTURA,
        AUTORIZAR_DEVOLUCION,
        CONCILIAR_COMPRA,
        ASIGNAR_FUNDADOR,
        CONFIGURAR_MEMBRESIA,
    ),
    "moderacion": (
        BLOQUEAR_USUARIO,
        DESBLOQUEAR_USUARIO,
        MODERAR_PUBLICACION,
    ),
    "reportes": (CONSULTAR_REPORTES,),
}

CATALOGO_ACCIONES: frozenset[str] = frozenset(
    {
        CREAR_PERFIL_MAKER,
        HABILITAR_MAKER,
        VOLVER_A_BUSCAR,
        CANCELAR_PEDIDO_POR_INASISTENCIA,
        APROBAR_REAPERTURA,
        RECHAZAR_REAPERTURA,
        AUTORIZAR_DEVOLUCION,
        BLOQUEAR_USUARIO,
        DESBLOQUEAR_USUARIO,
        MODERAR_PUBLICACION,
        CONCILIAR_COMPRA,
        ASIGNAR_FUNDADOR,
        CONFIGURAR_MEMBRESIA,
        CONSULTAR_REPORTES,
    }
)
