"""Tablas de operación según docs/modelo-datos/modelo-logico.md."""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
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
    # FK hacia ubicaciones se agrega en la migración de perfiles (0004).
    Column("ubicacion_id", Uuid),
    Column("perfil_completo", Boolean, nullable=False),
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
