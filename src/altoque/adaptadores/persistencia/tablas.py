"""Tablas de operación según docs/modelo-datos/modelo-logico.md."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

# Provisional: el modelo lógico nombra EstadoTrabajo sin enumerar sus valores.
ESTADOS_TRABAJO = ("pendiente", "en_proceso", "completado", "fallido")
_VALORES = ", ".join(f"'{v}'" for v in ESTADOS_TRABAJO)


def _instante(nombre: str, nullable: bool = False) -> Column[object]:
    return Column(nombre, DateTime(timezone=True), nullable=nullable)


eventos_salida = Table(
    "eventos_salida",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("tipo", Text, nullable=False),
    Column("version_contrato", Integer, nullable=False),
    Column("entidad_tipo", Text, nullable=False),
    Column("entidad_id", Uuid, nullable=False),
    Column("version_entidad", Text),
    Column("correlacion_id", Text, nullable=False),
    Column("clave_evento", Text, nullable=False),
    Column("payload_minimo", JSONB, nullable=False),
    _instante("ocurrido_en"),
    Column("estado_publicacion", Text, nullable=False),
    UniqueConstraint("clave_evento", name="uq_eventos_salida_clave_evento"),
    CheckConstraint(f"estado_publicacion IN ({_VALORES})", name="ck_eventos_salida_estado"),
    Index("ix_eventos_salida_pendientes", "estado_publicacion", "ocurrido_en"),
)

trabajos = Table(
    "trabajos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("evento_salida_id", Uuid, ForeignKey("eventos_salida.id")),
    Column("tipo", Text, nullable=False),
    Column("clave_deduplicacion", Text, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("estado", Text, nullable=False),
    Column("intentos", Integer, nullable=False),
    _instante("proxima_ejecucion_en"),
    _instante("reservado_hasta", nullable=True),
    Column("reservado_por", Text),
    Column("ultimo_error", Text),
    _instante("creado_en"),
    UniqueConstraint("tipo", "clave_deduplicacion", name="uq_trabajos_tipo_clave"),
    CheckConstraint(f"estado IN ({_VALORES})", name="ck_trabajos_estado"),
    Index("ix_trabajos_disponibles", "estado", "proxima_ejecucion_en"),
    Index("ix_trabajos_en_proceso_reserva", "estado", "reservado_hasta"),
)

# La FK actor_usuario_id -> usuarios se agrega con la migración de identidad.
auditoria = Table(
    "auditoria",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("actor_usuario_id", Uuid, ForeignKey("usuarios.id")),
    Column("origen_proceso", Text),
    Column("entidad_tipo", Text, nullable=False),
    Column("entidad_id", Uuid, nullable=False),
    Column("accion", Text, nullable=False),
    Column("resultado", Text, nullable=False),
    Column("motivo", Text),
    Column("correlacion_id", Text, nullable=False),
    Column("datos_pertinentes", JSONB),
    _instante("ocurrido_en"),
)

ESTADOS_USUARIO = ("activa", "bloqueada", "anonimizada")
_ESTADOS_USUARIO_SQL = ", ".join(f"'{v}'" for v in ESTADOS_USUARIO)
ROLES_SQL = "'cliente', 'maker', 'administrador'"

condiciones_versiones = Table(
    "condiciones_versiones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("documento_tipo", Text, nullable=False),
    Column("documento_version", Text, nullable=False),
    Column("documento_hash", Text, nullable=False),
    Column("referencia_documento", Text, nullable=False),
    Column("provisional", Boolean, nullable=False),
    _instante("vigente_desde"),
    _instante("vigente_hasta", nullable=True),
    UniqueConstraint(
        "documento_tipo", "documento_version", name="uq_condiciones_versiones_tipo_version"
    ),
)

usuarios = Table(
    "usuarios",
    metadata,
    Column("id", Uuid, primary_key=True),
    # Referencia lógica/FK a auth_users(id), propiedad de Better Auth.
    Column("identidad_externa_id", Text, nullable=False),
    Column("email", Text, nullable=False),
    Column("email_normalizado", Text, nullable=False),
    Column("nombre", Text),
    Column("apellido", Text),
    Column("telefono", Text),
    Column("estado", Text, nullable=False),
    Column("preferencias_avisos", JSONB, nullable=False),
    # Capacidades administrativas granulares (PD-14: soporte, moderacion, reportes).
    Column("capacidades_admin", JSONB, nullable=False),
    _instante("creado_en"),
    _instante("actualizado_en"),
    UniqueConstraint("email_normalizado", name="uq_usuarios_email_normalizado"),
    UniqueConstraint("identidad_externa_id", name="uq_usuarios_identidad_externa_id"),
    CheckConstraint(f"estado IN ({_ESTADOS_USUARIO_SQL})", name="ck_usuarios_estado"),
)

usuario_roles = Table(
    "usuario_roles",
    metadata,
    Column("usuario_id", Uuid, ForeignKey("usuarios.id"), primary_key=True),
    Column("rol", Text, primary_key=True),
    Column("otorgado_por", Uuid, ForeignKey("usuarios.id")),
    _instante("otorgado_en"),
    _instante("revocado_en", nullable=True),
    CheckConstraint(f"rol IN ({ROLES_SQL})", name="ck_usuario_roles_rol"),
)

clientes = Table(
    "clientes",
    metadata,
    Column("usuario_id", Uuid, ForeignKey("usuarios.id"), primary_key=True),
    Column("ubicacion_id", Uuid, ForeignKey("ubicaciones.id")),
    Column("perfil_completo", Boolean, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    _instante("creado_en"),
)

aceptaciones_condiciones = Table(
    "aceptaciones_condiciones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("usuario_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("documento_tipo", Text, nullable=False),
    Column("documento_version", Text, nullable=False),
    Column("documento_hash", Text, nullable=False),
    Column("referencia_documento", Text, nullable=False),
    Column("finalidad", Text, nullable=False),
    _instante("aceptada_en"),
    Column("clave_operacion", Text),
    Column("huella_contenido", Text),
    UniqueConstraint(
        "usuario_id",
        "documento_tipo",
        "documento_version",
        "finalidad",
        name="uq_aceptaciones_usuario_doc_finalidad",
    ),
    UniqueConstraint(
        "usuario_id", "clave_operacion", name="uq_aceptaciones_usuario_clave_operacion"
    ),
)

operaciones_idempotentes = Table(
    "operaciones_idempotentes",
    metadata,
    Column("actor_id", Uuid, ForeignKey("usuarios.id"), primary_key=True),
    Column("operacion", Text, primary_key=True),
    Column("clave_operacion", Text, primary_key=True),
    Column("huella_contenido", Text, nullable=False),
    Column("estado_http", Integer, nullable=False),
    Column("respuesta_json", JSONB, nullable=False),
    _instante("creado_en"),
)

# --- PR 3: Perfiles, capacidades y archivos privados (F02, F03, F23) ---

ubicaciones = Table(
    "ubicaciones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("propietario_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("latitud", Numeric(9, 6)),
    Column("longitud", Numeric(9, 6)),
    Column("zona_publica", Text),
    Column("precision_publica", Text),
    Column("origen", Text, nullable=False),
    Column("proveedor", Text),
    Column("referencia_externa", Text),
    _instante("confirmada_en", nullable=True),
    _instante("valida_hasta", nullable=True),
    _instante("creado_en"),
)

makers = Table(
    "makers",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("usuario_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("ubicacion_id", Uuid, ForeignKey("ubicaciones.id")),
    Column("nombre_publico", Text, nullable=False),
    Column("descripcion", Text),
    Column("disponible", Boolean, nullable=False),
    Column("estado", Text, nullable=False),
    Column("horario_disponibilidad", JSONB),
    Column("version", Integer, nullable=False, server_default="1"),
    _instante("creado_en"),
    UniqueConstraint("usuario_id", name="uq_makers_usuario_id"),
)

impresoras = Table(
    "impresoras",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("nombre", Text, nullable=False),
    Column("tecnologia", Text, nullable=False),
    Column("dimension_x_mm", Numeric(10, 2), nullable=False),
    Column("dimension_y_mm", Numeric(10, 2), nullable=False),
    Column("dimension_z_mm", Numeric(10, 2), nullable=False),
    Column("estado", Text, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    _instante("creado_en"),
)

materiales = Table(
    "materiales",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("codigo", Text, nullable=False),
    Column("nombre", Text, nullable=False),
    Column("descripcion", Text),
    Column("activo", Boolean, nullable=False),
    UniqueConstraint("codigo", name="uq_materiales_codigo"),
)

capacidades_impresora = Table(
    "capacidades_impresora",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("impresora_id", Uuid, ForeignKey("impresoras.id"), nullable=False),
    Column("material_id", Uuid, ForeignKey("materiales.id"), nullable=False),
    Column("color", Text),
    Column("disponible", Boolean, nullable=False),
    Column("observaciones", Text),
    UniqueConstraint(
        "impresora_id", "material_id", "color", name="uq_capacidades_impresora_mat_color"
    ),
)

archivos = Table(
    "archivos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("propietario_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("finalidad", Text, nullable=False),
    Column("nombre_original", Text, nullable=False),
    Column("mime_declarado", Text, nullable=False),
    Column("mime_detectado", Text),
    Column("tamano_bytes", BigInteger),
    Column("checksum", Text),
    Column("proveedor_almacenamiento", Text, nullable=False),
    Column("storage_key", Text, nullable=False),
    Column("version_objeto", Text),
    Column("estado", Text, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    _instante("autorizacion_expira_en", nullable=True),
    _instante("retirar_despues_de", nullable=True),
    _instante("retirado_en", nullable=True),
    _instante("creado_en"),
    UniqueConstraint(
        "proveedor_almacenamiento",
        "storage_key",
        "version_objeto",
        name="uq_archivos_proveedor_key_version",
    ),
)

analisis_archivos = Table(
    "analisis_archivos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("archivo_id", Uuid, ForeignKey("archivos.id"), nullable=False),
    Column("analizador", Text, nullable=False),
    Column("version_analizador", Text, nullable=False),
    Column("estado", Text, nullable=False),
    Column("unidad_declarada", Text),
    Column("dimension_x_mm", Numeric(12, 3)),
    Column("dimension_y_mm", Numeric(12, 3)),
    Column("dimension_z_mm", Numeric(12, 3)),
    Column("volumen_geometrico_mm3", Numeric(18, 3)),
    Column("advertencias", JSONB),
    Column("motivo_error", Text),
    _instante("creado_en"),
)

# --- PR 4: Configuración, soporte, membresías y pagos (F11) ---

configuraciones_versiones = Table(
    "configuraciones_versiones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("dominio", Text, nullable=False),
    Column("numero", Integer, nullable=False),
    Column("valores", JSONB, nullable=False),
    Column("creada_por", Uuid, ForeignKey("usuarios.id")),
    Column("motivo", Text, nullable=False),
    _instante("creado_en"),
    UniqueConstraint("dominio", "numero", name="uq_configuraciones_dominio_numero"),
)

activaciones_configuracion = Table(
    "activaciones_configuracion",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column(
        "configuracion_version_id",
        Uuid,
        ForeignKey("configuraciones_versiones.id"),
        nullable=False,
    ),
    Column("dominio", Text, nullable=False),
    _instante("vigente_desde"),
    _instante("vigente_hasta", nullable=True),
    Column("activada_por", Uuid, ForeignKey("usuarios.id")),
    Column("cerrada_por", Uuid, ForeignKey("usuarios.id")),
)

casos_soporte = Table(
    "casos_soporte",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("reportado_por", Uuid, ForeignKey("usuarios.id")),
    Column("pedido_id", Uuid),
    Column("revision_id", Uuid),
    Column("solicitud_id", Uuid),
    Column("pago_id", Uuid),
    Column("asignado_a", Uuid, ForeignKey("usuarios.id")),
    Column("tipo", Text, nullable=False),
    Column("descripcion", Text, nullable=False),
    Column("estado", Text, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("resolucion", Text),
    _instante("creado_en"),
    _instante("cerrado_en", nullable=True),
)

planes_membresia_versiones = Table(
    "planes_membresia_versiones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("codigo_plan", Text, nullable=False),
    Column("numero", Integer, nullable=False),
    Column("importe", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("periodo_unidad", Text, nullable=False),
    Column("periodo_cantidad", Integer, nullable=False),
    Column("condiciones", JSONB, nullable=False),
    Column("configuracion_version_id", Uuid, ForeignKey("configuraciones_versiones.id")),
    Column("creado_por", Uuid, ForeignKey("usuarios.id")),
    _instante("creado_en"),
    UniqueConstraint("codigo_plan", "numero", name="uq_planes_membresia_codigo_numero"),
)

membresias_maker = Table(
    "membresias_maker",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    _instante("habilitado_inicial_en", nullable=True),
    Column("es_fundador", Boolean, nullable=False),
    Column("fundador_configuracion_id", Uuid, ForeignKey("configuraciones_versiones.id")),
    Column("fundador_asignado_por", Uuid, ForeignKey("usuarios.id")),
    _instante("fundador_asignado_en", nullable=True),
    _instante("creado_en"),
    UniqueConstraint("maker_id", name="uq_membresias_maker_id"),
)

compras_membresia = Table(
    "compras_membresia",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("membresia_id", Uuid, ForeignKey("membresias_maker.id"), nullable=False),
    Column("plan_version_id", Uuid, ForeignKey("planes_membresia_versiones.id"), nullable=False),
    Column("importe", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("periodo_unidad", Text, nullable=False),
    Column("periodo_cantidad", Integer, nullable=False),
    Column("condiciones_aceptadas", JSONB, nullable=False),
    Column("clave_operacion", Text, nullable=False),
    Column("modo", Text, nullable=False),
    Column("entorno_aplicacion", Text, nullable=False),
    Column("estado", Text, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    _instante("creado_en"),
    UniqueConstraint("membresia_id", "clave_operacion", name="uq_compras_membresia_clave"),
)

periodos_membresia = Table(
    "periodos_membresia",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("membresia_id", Uuid, ForeignKey("membresias_maker.id"), nullable=False),
    Column("origen", Text, nullable=False),
    Column("clave_origen", Text, nullable=False),
    Column("compra_id", Uuid, ForeignKey("compras_membresia.id")),
    Column("configuracion_version_id", Uuid, ForeignKey("configuraciones_versiones.id")),
    _instante("inicio_en"),
    _instante("fin_en"),
    Column("modo", Text, nullable=False),
    Column("entorno_aplicacion", Text, nullable=False),
    Column("estado", Text, nullable=False),
    _instante("creado_en"),
    UniqueConstraint("clave_origen", name="uq_periodos_membresia_clave_origen"),
)

cuentas_pago = Table(
    "cuentas_pago",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("proveedor", Text, nullable=False),
    Column("ambiente_proveedor", Text, nullable=False),
    Column("cuenta_externa_id", Text, nullable=False),
    Column("credenciales_ref", Text, nullable=False),
    _instante("creado_en"),
    Column("estado", Text, nullable=False),
)

pagos = Table(
    "pagos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("compra_id", Uuid, ForeignKey("compras_membresia.id"), nullable=False),
    Column("modo", Text, nullable=False),
    Column("entorno_aplicacion", Text, nullable=False),
    Column("moneda", Text, nullable=False),
    Column("importe_debido", Numeric(12, 2), nullable=False),
    Column("estado", Text, nullable=False),
    Column("conciliacion_estado", Text, nullable=False),
    _instante("creado_en"),
    _instante("actualizado_en"),
)

intentos_pago = Table(
    "intentos_pago",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("pago_id", Uuid, ForeignKey("pagos.id"), nullable=False),
    Column("cuenta_pago_id", Uuid, ForeignKey("cuentas_pago.id"), nullable=False),
    Column("proveedor", Text, nullable=False),
    Column("ambiente_proveedor", Text, nullable=False),
    Column("modo", Text, nullable=False),
    Column("clave_operacion", Text, nullable=False),
    Column("referencia_negocio", Text, nullable=False),
    Column("referencia_checkout", Text),
    Column("importe_solicitado", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("estado", Text, nullable=False),
    Column("ultimo_error", Text),
    _instante("creado_en"),
    _instante("actualizado_en"),
    UniqueConstraint("pago_id", "clave_operacion", name="uq_intentos_pago_clave"),
)

operaciones_pago = Table(
    "operaciones_pago",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("intento_id", Uuid, ForeignKey("intentos_pago.id"), nullable=False),
    Column("cuenta_pago_id", Uuid, ForeignKey("cuentas_pago.id"), nullable=False),
    Column("proveedor", Text, nullable=False),
    Column("ambiente_proveedor", Text, nullable=False),
    Column("tipo_recurso", Text, nullable=False),
    Column("recurso_externo_id", Text, nullable=False),
    Column("tipo_operacion", Text, nullable=False),
    Column("estado_proveedor", Text, nullable=False),
    Column("estado_local", Text, nullable=False),
    Column("importe_bruto", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("costo_proveedor_real", Numeric(12, 2)),
    _instante("ocurrida_en"),
    _instante("verificada_en"),
)

eventos_proveedor = Table(
    "eventos_proveedor",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("cuenta_pago_id", Uuid, ForeignKey("cuentas_pago.id"), nullable=False),
    Column("evento_externo_id", Text, nullable=False),
    Column("tipo_evento", Text, nullable=False),
    Column("recurso_externo_id", Text, nullable=False),
    Column("operacion_pago_id", Uuid, ForeignKey("operaciones_pago.id")),
    Column("estado_procesamiento", Text, nullable=False),
    Column("payload_minimo", JSONB, nullable=False),
    _instante("recibido_en"),
    _instante("procesado_en", nullable=True),
    Column("error_procesamiento", Text),
    UniqueConstraint(
        "cuenta_pago_id", "evento_externo_id", name="uq_eventos_proveedor_cuenta_evento"
    ),
)

reembolsos = Table(
    "reembolsos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("pago_id", Uuid, ForeignKey("pagos.id"), nullable=False),
    Column("operacion_cobro_id", Uuid, ForeignKey("operaciones_pago.id")),
    Column("operacion_resultado_id", Uuid, ForeignKey("operaciones_pago.id")),
    Column("solicitado_por", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("monto", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("motivo", Text, nullable=False),
    Column("clave_operacion", Text, nullable=False),
    Column("estado", Text, nullable=False),
    _instante("creado_en"),
    UniqueConstraint("pago_id", "clave_operacion", name="uq_reembolsos_pago_clave"),
)

# --- PR 5: Solicitudes, búsqueda, ofertas y pedidos base (F05..F10) ---

solicitudes = Table(
    "solicitudes",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("cliente_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("version_actual", Integer, nullable=False, server_default="1"),
    Column("estado", Text, nullable=False),
    _instante("expira_en", nullable=True),
    _instante("creado_en"),
    Column("tipo", Text, nullable=False),
)

solicitud_versiones = Table(
    "solicitud_versiones",
    metadata,
    Column("solicitud_id", Uuid, ForeignKey("solicitudes.id"), primary_key=True),
    Column("numero", Integer, primary_key=True),
    Column("archivo_stl_id", Uuid, ForeignKey("archivos.id")),
    Column("material_id", Uuid, ForeignKey("materiales.id")),
    Column("ubicacion_id", Uuid, ForeignKey("ubicaciones.id")),
    Column("titulo", Text),
    Column("descripcion", Text),
    Column("color", Text),
    Column("cantidad", Integer, nullable=False),
    Column("unidad_declarada", Text),
    Column("urgencia", Text),
    Column("presupuesto_referencia", Numeric(12, 2)),
    Column("moneda_referencia", Text),
    _instante("publicada_en", nullable=True),
    _instante("creado_en"),
    Column("producto_id", Uuid),
    Column("producto_version_numero", Integer),
)

estimaciones = Table(
    "estimaciones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("solicitud_id", Uuid, ForeignKey("solicitudes.id"), nullable=False),
    Column("solicitud_version_numero", Integer, nullable=False),
    Column("analisis_archivo_id", Uuid, ForeignKey("analisis_archivos.id")),
    Column("metodo", Text, nullable=False),
    Column("version_metodo", Text, nullable=False),
    Column("parametros", JSONB, nullable=False),
    Column("monto_desde", Numeric(12, 2)),
    Column("monto_hasta", Numeric(12, 2)),
    Column("moneda", Text, nullable=False),
    Column("estado", Text, nullable=False),
    Column("advertencias", JSONB),
    _instante("creado_en"),
)

rondas_busqueda = Table(
    "rondas_busqueda",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("solicitud_id", Uuid, ForeignKey("solicitudes.id"), nullable=False),
    Column("solicitud_version_numero", Integer, nullable=False),
    Column("numero", Integer, nullable=False),
    Column("configuracion_version_id", Uuid, ForeignKey("configuraciones_versiones.id")),
    Column("radio_metros", Integer, nullable=False),
    Column("limite_makers", Integer, nullable=False),
    Column("criterios_orden", JSONB, nullable=False),
    Column("estado", Text, nullable=False),
    _instante("creado_en"),
    UniqueConstraint("solicitud_id", "numero", name="uq_rondas_busqueda_sol_num"),
)

invitaciones_maker = Table(
    "invitaciones_maker",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("ronda_id", Uuid, ForeignKey("rondas_busqueda.id"), nullable=False),
    Column("solicitud_id", Uuid, ForeignKey("solicitudes.id"), nullable=False),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("estado", Text, nullable=False),
    Column("distancia_metros", Numeric(12, 2)),
    _instante("respondida_en", nullable=True),
    Column("motivo_rechazo", Text),
    _instante("creado_en"),
    UniqueConstraint("ronda_id", "maker_id", name="uq_invitaciones_ronda_maker"),
)

ofertas = Table(
    "ofertas",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("solicitud_id", Uuid, ForeignKey("solicitudes.id"), nullable=False),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("version_actual", Integer, nullable=False, server_default="1"),
    Column("estado", Text, nullable=False),
    _instante("creado_en"),
    UniqueConstraint("solicitud_id", "maker_id", name="uq_ofertas_solicitud_maker"),
)

oferta_versiones = Table(
    "oferta_versiones",
    metadata,
    Column("oferta_id", Uuid, ForeignKey("ofertas.id"), primary_key=True),
    Column("numero", Integer, primary_key=True),
    Column("solicitud_id", Uuid, ForeignKey("solicitudes.id"), nullable=False),
    Column("solicitud_version_numero", Integer, nullable=False),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("invitacion_id", Uuid, ForeignKey("invitaciones_maker.id")),
    Column(
        "configuracion_contratacion_version_id",
        Uuid,
        ForeignKey("configuraciones_versiones.id"),
    ),
    Column("precio", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("plazo_cantidad", Integer, nullable=False),
    Column("plazo_unidad", Text, nullable=False),
    _instante("vence_en"),
    Column("condiciones", Text, nullable=False),
    Column("observaciones", Text),
    _instante("creado_en"),
    Column("origen", Text, nullable=False),
    Column("producto_id", Uuid),
    Column("producto_version_numero", Integer),
    Column("precio_unitario_catalogo", Numeric(12, 2)),
    Column("cantidad_catalogo", Integer),
)

propuestas_cambio_oferta = Table(
    "propuestas_cambio_oferta",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("oferta_id", Uuid, ForeignKey("ofertas.id"), nullable=False),
    Column("version_origen", Integer, nullable=False),
    Column("cliente_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("precio_total_propuesto", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("plazo_cantidad", Integer, nullable=False),
    Column("plazo_unidad", Text, nullable=False),
    Column("observacion", Text, nullable=False),
    Column("estado", Text, nullable=False),
    Column("version_resultante", Integer),
    Column("resuelta_por", Uuid, ForeignKey("usuarios.id")),
    _instante("creada_en"),
    _instante("resuelta_en", nullable=True),
)

pedidos = Table(
    "pedidos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("solicitud_id", Uuid, ForeignKey("solicitudes.id"), nullable=False),
    Column("oferta_id", Uuid, ForeignKey("ofertas.id"), nullable=False),
    Column("oferta_version_numero", Integer, nullable=False),
    Column("cliente_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("estado", Text, nullable=False),
    Column("revision_actual_id", Uuid),
    Column("clave_aceptacion", Text, nullable=False),
    Column("huella_aceptacion", Text, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    _instante("confirmado_en"),
    _instante("entrega_estimada_en", nullable=True),
    _instante("cerrado_en", nullable=True),
    UniqueConstraint("solicitud_id", name="uq_pedidos_solicitud_id"),
    UniqueConstraint("cliente_id", "clave_aceptacion", name="uq_pedidos_cliente_clave"),
)

condiciones_pedido = Table(
    "condiciones_pedido",
    metadata,
    Column("pedido_id", Uuid, ForeignKey("pedidos.id"), primary_key=True),
    Column("precio_pieza", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("total_cliente_acordado", Numeric(12, 2), nullable=False),
    _instante("fijadas_en"),
    Column("producto_id", Uuid),
    Column("producto_version_numero", Integer),
    Column("cantidad_catalogo", Integer),
    Column("precio_unitario_catalogo", Numeric(12, 2)),
)

historial_pedidos = Table(
    "historial_pedidos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("pedido_id", Uuid, ForeignKey("pedidos.id"), nullable=False),
    Column("actor_id", Uuid, ForeignKey("usuarios.id")),
    Column("origen_proceso", Text, nullable=False),
    Column("estado_anterior", Text),
    Column("estado_nuevo", Text, nullable=False),
    Column("motivo", Text),
    Column("clave_operacion", Text),
    _instante("ocurrido_en"),
)

conversaciones = Table(
    "conversaciones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("pedido_id", Uuid, ForeignKey("pedidos.id"), nullable=False),
    Column("estado", Text, nullable=False),
    _instante("creado_en"),
    UniqueConstraint("pedido_id", name="uq_conversaciones_pedido_id"),
)

participantes_conversacion = Table(
    "participantes_conversacion",
    metadata,
    Column("conversacion_id", Uuid, ForeignKey("conversaciones.id"), primary_key=True),
    Column("usuario_id", Uuid, ForeignKey("usuarios.id"), primary_key=True),
    Column("tipo_participacion", Text, nullable=False),
    Column("puede_enviar", Boolean, nullable=False),
    Column("activo", Boolean, nullable=False),
    _instante("autorizado_en"),
)

# --- PR 6: Catálogo y portfolio (F04, F25) ---

portfolio_trabajos = Table(
    "portfolio_trabajos",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("titulo", Text, nullable=False),
    Column("descripcion", Text, nullable=False),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("estado", Text, nullable=False),
    _instante("publicado_en", nullable=True),
    _instante("creado_en"),
    _instante("actualizado_en"),
)

portfolio_archivos = Table(
    "portfolio_archivos",
    metadata,
    Column("trabajo_id", Uuid, ForeignKey("portfolio_trabajos.id"), primary_key=True),
    Column("archivo_id", Uuid, ForeignKey("archivos.id"), primary_key=True),
    Column("orden", Integer, nullable=False),
    Column("activo", Boolean, nullable=False),
    _instante("creado_en"),
    _instante("retirado_en", nullable=True),
)

productos_maker = Table(
    "productos_maker",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("version_actual", Integer, nullable=False, server_default="1"),
    Column("estado", Text, nullable=False),
    _instante("creado_en"),
    _instante("actualizado_en"),
)

producto_versiones = Table(
    "producto_versiones",
    metadata,
    Column("producto_id", Uuid, ForeignKey("productos_maker.id"), primary_key=True),
    Column("numero", Integer, primary_key=True),
    Column("maker_id", Uuid, ForeignKey("makers.id"), nullable=False),
    Column("titulo", Text, nullable=False),
    Column("descripcion", Text, nullable=False),
    Column("material_id", Uuid, ForeignKey("materiales.id")),
    Column("color", Text, nullable=False),
    Column("dimension_x_mm", Numeric(10, 2), nullable=False),
    Column("dimension_y_mm", Numeric(10, 2), nullable=False),
    Column("dimension_z_mm", Numeric(10, 2), nullable=False),
    Column("precio_unitario", Numeric(12, 2), nullable=False),
    Column("moneda", Text, nullable=False),
    Column("cantidad_minima", Integer, nullable=False),
    Column("cantidad_maxima", Integer),
    Column("plazo_cantidad", Integer, nullable=False),
    Column("plazo_unidad", Text, nullable=False),
    Column("condiciones", Text, nullable=False),
    _instante("creado_en"),
)

producto_archivos = Table(
    "producto_archivos",
    metadata,
    Column("producto_id", Uuid, ForeignKey("productos_maker.id"), primary_key=True),
    Column("producto_version_numero", Integer, primary_key=True),
    Column("archivo_id", Uuid, ForeignKey("archivos.id"), primary_key=True),
    Column("rol", Text, nullable=False),
    Column("orden", Integer, nullable=False),
)

revisiones_resultado = Table(
    "revisiones_resultado",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("pedido_id", Uuid, ForeignKey("pedidos.id"), nullable=False),
    Column("numero", Integer, nullable=False),
    Column("presentada_por", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("estado", Text, nullable=False),
    Column("comentario_maker", Text),
    _instante("presentada_en", nullable=True),
    _instante("creado_en"),
    UniqueConstraint("pedido_id", "numero", name="uq_revisiones_pedido_numero"),
    UniqueConstraint("pedido_id", "id", name="uq_revisiones_pedido_id"),
)

evidencias = Table(
    "evidencias",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("revision_id", Uuid, ForeignKey("revisiones_resultado.id"), nullable=False),
    Column("archivo_id", Uuid, ForeignKey("archivos.id"), nullable=False),
    Column("descripcion", Text),
    Column("orden", Integer, nullable=False),
    UniqueConstraint("revision_id", "archivo_id", name="uq_evidencias_revision_archivo"),
    UniqueConstraint("revision_id", "orden", name="uq_evidencias_revision_orden"),
)

decisiones_revision = Table(
    "decisiones_revision",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("revision_id", Uuid, ForeignKey("revisiones_resultado.id"), nullable=False),
    Column("cliente_id", Uuid, ForeignKey("clientes.usuario_id"), nullable=False),
    Column("decision", Text, nullable=False),
    Column("observacion", Text),
    Column("clave_operacion", Text, nullable=False),
    _instante("decidida_en"),
    UniqueConstraint(
        "revision_id", "cliente_id", "clave_operacion", name="uq_decisiones_revision_clave"
    ),
)

puntos_encuentro = Table(
    "puntos_encuentro",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("ubicacion_id", Uuid, ForeignKey("ubicaciones.id"), nullable=False),
    Column("creado_por", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("etiqueta", Text, nullable=False),
    Column("indicaciones", Text),
    Column("activo", Boolean, nullable=False, server_default="true"),
    _instante("creado_en"),
)

entregas = Table(
    "entregas",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("pedido_id", Uuid, ForeignKey("pedidos.id"), nullable=False),
    Column("revision_aprobada_id", Uuid, nullable=False),
    Column("punto_encuentro_id", Uuid, ForeignKey("puntos_encuentro.id")),
    Column("estado", Text, nullable=False),
    _instante("fecha_hora_acordada", nullable=True),
    _instante("acordada_en", nullable=True),
    _instante("completada_en", nullable=True),
    Column("clave_operacion_cierre", Text),
    Column("version", Integer, nullable=False, server_default="1"),
    Column("propuesta_por", Uuid, ForeignKey("usuarios.id")),
    Column("aceptada_por", Uuid, ForeignKey("usuarios.id")),
    UniqueConstraint("pedido_id", name="uq_entregas_pedido_id"),
    ForeignKeyConstraint(
        ["pedido_id", "revision_aprobada_id"],
        ["revisiones_resultado.pedido_id", "revisiones_resultado.id"],
        name="fk_entregas_revision_pedido",
    ),
)

confirmaciones_entrega = Table(
    "confirmaciones_entrega",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("entrega_id", Uuid, ForeignKey("entregas.id"), nullable=False),
    Column("actor_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("mecanismo", Text, nullable=False),
    Column("verificacion_ref", Text),
    Column("resultado", Text, nullable=False),
    Column("clave_operacion", Text, nullable=False),
    _instante("confirmada_en"),
    UniqueConstraint("entrega_id", "actor_id", "clave_operacion", name="uq_confirmaciones_clave"),
)

mensajes = Table(
    "mensajes",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("conversacion_id", Uuid, ForeignKey("conversaciones.id"), nullable=False),
    Column("remitente_id", Uuid, nullable=False),
    Column("clave_cliente", Text, nullable=False),
    Column("texto", Text),
    _instante("enviado_en"),
    UniqueConstraint(
        "conversacion_id", "remitente_id", "clave_cliente", name="uq_mensajes_clave_cliente"
    ),
    ForeignKeyConstraint(
        ["conversacion_id", "remitente_id"],
        ["participantes_conversacion.conversacion_id", "participantes_conversacion.usuario_id"],
        name="fk_mensajes_participante",
    ),
)

mensaje_archivos = Table(
    "mensaje_archivos",
    metadata,
    Column("mensaje_id", Uuid, ForeignKey("mensajes.id"), primary_key=True),
    Column("archivo_id", Uuid, ForeignKey("archivos.id"), primary_key=True),
)

preferencias_notificacion = Table(
    "preferencias_notificacion",
    metadata,
    Column("usuario_id", Uuid, ForeignKey("usuarios.id"), primary_key=True),
    Column("tipo_aviso", Text, primary_key=True),
    Column("canal", Text, primary_key=True),
    Column("activo", Boolean, nullable=False),
    _instante("actualizado_en"),
)

notificaciones = Table(
    "notificaciones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("evento_salida_id", Uuid, ForeignKey("eventos_salida.id"), nullable=False),
    Column("destinatario_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("tipo_aviso", Text, nullable=False),
    Column("titulo", Text, nullable=False),
    Column("texto", Text, nullable=False),
    Column("recurso_tipo", Text, nullable=False),
    Column("recurso_id", Uuid, nullable=False),
    Column("visible_en_app", Boolean, nullable=False, server_default="true"),
    _instante("leida_en", nullable=True),
    _instante("creado_en"),
    UniqueConstraint(
        "evento_salida_id",
        "destinatario_id",
        "tipo_aviso",
        name="uq_notificaciones_evento_dest_tipo",
    ),
)

envios_notificacion = Table(
    "envios_notificacion",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("notificacion_id", Uuid, ForeignKey("notificaciones.id"), nullable=False),
    Column("canal", Text, nullable=False),
    Column("destino_ref", Text, nullable=False),
    Column("proveedor", Text, nullable=False),
    Column("plantilla_version", Text, nullable=False),
    Column("referencia_externa", Text),
    Column("estado", Text, nullable=False),
    Column("intentos", Integer, nullable=False, server_default="0"),
    _instante("proximo_intento_en", nullable=True),
    _instante("aceptado_en", nullable=True),
    _instante("entregado_en", nullable=True),
    Column("ultimo_error", Text),
    UniqueConstraint(
        "notificacion_id", "canal", "destino_ref", name="uq_envios_notif_canal_destino"
    ),
)

valoraciones = Table(
    "valoraciones",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("pedido_id", Uuid, ForeignKey("pedidos.id"), nullable=False),
    Column("autor_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("destinatario_id", Uuid, ForeignKey("usuarios.id"), nullable=False),
    Column("rol_autor", Text, nullable=False),
    Column(
        "configuracion_version_id",
        Uuid,
        ForeignKey("configuraciones_versiones.id"),
        nullable=False,
    ),
    Column("puntaje_global", Numeric(4, 2), nullable=False),
    Column("comentario", Text),
    Column("estado", Text, nullable=False),
    Column("clave_operacion", Text, nullable=False),
    _instante("creado_en"),
    UniqueConstraint("pedido_id", "autor_id", name="uq_valoraciones_pedido_autor"),
    UniqueConstraint("autor_id", "clave_operacion", name="uq_valoraciones_autor_clave"),
)

valoracion_criterios = Table(
    "valoracion_criterios",
    metadata,
    Column("valoracion_id", Uuid, ForeignKey("valoraciones.id"), primary_key=True),
    Column("criterio_codigo", Text, primary_key=True),
    Column("puntaje", Numeric(4, 2), nullable=False),
)
