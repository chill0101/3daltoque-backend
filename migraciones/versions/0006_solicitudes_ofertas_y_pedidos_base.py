"""Tablas de solicitudes, búsqueda, ofertas, pedidos base y conversaciones (F05..F10)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "solicitudes",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("cliente_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("version_actual", sa.Integer, nullable=False, server_default="1"),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("expira_en", nullable=True),
        _instante("creado_en"),
        sa.Column("tipo", sa.Text, nullable=False),
    )
    op.create_table(
        "solicitud_versiones",
        sa.Column("solicitud_id", sa.Uuid, sa.ForeignKey("solicitudes.id"), primary_key=True),
        sa.Column("numero", sa.Integer, primary_key=True),
        sa.Column("archivo_stl_id", sa.Uuid, sa.ForeignKey("archivos.id")),
        sa.Column("material_id", sa.Uuid, sa.ForeignKey("materiales.id")),
        sa.Column("ubicacion_id", sa.Uuid, sa.ForeignKey("ubicaciones.id")),
        sa.Column("titulo", sa.Text),
        sa.Column("descripcion", sa.Text),
        sa.Column("color", sa.Text),
        sa.Column("cantidad", sa.Integer, nullable=False),
        sa.Column("unidad_declarada", sa.Text),
        sa.Column("urgencia", sa.Text),
        sa.Column("presupuesto_referencia", sa.Numeric(12, 2)),
        sa.Column("moneda_referencia", sa.Text),
        _instante("publicada_en", nullable=True),
        _instante("creado_en"),
        sa.Column("producto_id", sa.Uuid),
        sa.Column("producto_version_numero", sa.Integer),
    )
    op.create_table(
        "estimaciones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("solicitud_id", sa.Uuid, sa.ForeignKey("solicitudes.id"), nullable=False),
        sa.Column("solicitud_version_numero", sa.Integer, nullable=False),
        sa.Column("analisis_archivo_id", sa.Uuid, sa.ForeignKey("analisis_archivos.id")),
        sa.Column("metodo", sa.Text, nullable=False),
        sa.Column("version_metodo", sa.Text, nullable=False),
        sa.Column("parametros", JSONB, nullable=False),
        sa.Column("monto_desde", sa.Numeric(12, 2)),
        sa.Column("monto_hasta", sa.Numeric(12, 2)),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("advertencias", JSONB),
        _instante("creado_en"),
    )
    op.create_table(
        "rondas_busqueda",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("solicitud_id", sa.Uuid, sa.ForeignKey("solicitudes.id"), nullable=False),
        sa.Column("solicitud_version_numero", sa.Integer, nullable=False),
        sa.Column("numero", sa.Integer, nullable=False),
        sa.Column(
            "configuracion_version_id", sa.Uuid, sa.ForeignKey("configuraciones_versiones.id")
        ),
        sa.Column("radio_metros", sa.Integer, nullable=False),
        sa.Column("limite_makers", sa.Integer, nullable=False),
        sa.Column("criterios_orden", JSONB, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.UniqueConstraint("solicitud_id", "numero", name="uq_rondas_busqueda_sol_num"),
    )
    op.create_table(
        "invitaciones_maker",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("ronda_id", sa.Uuid, sa.ForeignKey("rondas_busqueda.id"), nullable=False),
        sa.Column("solicitud_id", sa.Uuid, sa.ForeignKey("solicitudes.id"), nullable=False),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("distancia_metros", sa.Numeric(12, 2)),
        _instante("respondida_en", nullable=True),
        sa.Column("motivo_rechazo", sa.Text),
        _instante("creado_en"),
        sa.UniqueConstraint("ronda_id", "maker_id", name="uq_invitaciones_ronda_maker"),
    )
    op.create_table(
        "ofertas",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("solicitud_id", sa.Uuid, sa.ForeignKey("solicitudes.id"), nullable=False),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("version_actual", sa.Integer, nullable=False, server_default="1"),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.UniqueConstraint("solicitud_id", "maker_id", name="uq_ofertas_solicitud_maker"),
    )
    op.create_table(
        "oferta_versiones",
        sa.Column("oferta_id", sa.Uuid, sa.ForeignKey("ofertas.id"), primary_key=True),
        sa.Column("numero", sa.Integer, primary_key=True),
        sa.Column("solicitud_id", sa.Uuid, sa.ForeignKey("solicitudes.id"), nullable=False),
        sa.Column("solicitud_version_numero", sa.Integer, nullable=False),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("invitacion_id", sa.Uuid, sa.ForeignKey("invitaciones_maker.id")),
        sa.Column(
            "configuracion_contratacion_version_id",
            sa.Uuid,
            sa.ForeignKey("configuraciones_versiones.id"),
        ),
        sa.Column("precio", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("plazo_cantidad", sa.Integer, nullable=False),
        sa.Column("plazo_unidad", sa.Text, nullable=False),
        _instante("vence_en"),
        sa.Column("condiciones", sa.Text, nullable=False),
        sa.Column("observaciones", sa.Text),
        _instante("creado_en"),
        sa.Column("origen", sa.Text, nullable=False),
        sa.Column("producto_id", sa.Uuid),
        sa.Column("producto_version_numero", sa.Integer),
        sa.Column("precio_unitario_catalogo", sa.Numeric(12, 2)),
        sa.Column("cantidad_catalogo", sa.Integer),
    )
    op.create_table(
        "propuestas_cambio_oferta",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("oferta_id", sa.Uuid, sa.ForeignKey("ofertas.id"), nullable=False),
        sa.Column("version_origen", sa.Integer, nullable=False),
        sa.Column("cliente_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("precio_total_propuesto", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("plazo_cantidad", sa.Integer, nullable=False),
        sa.Column("plazo_unidad", sa.Text, nullable=False),
        sa.Column("observacion", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("version_resultante", sa.Integer),
        sa.Column("resuelta_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        _instante("creada_en"),
        _instante("resuelta_en", nullable=True),
    )
    op.create_table(
        "pedidos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("solicitud_id", sa.Uuid, sa.ForeignKey("solicitudes.id"), nullable=False),
        sa.Column("oferta_id", sa.Uuid, sa.ForeignKey("ofertas.id"), nullable=False),
        sa.Column("oferta_version_numero", sa.Integer, nullable=False),
        sa.Column("cliente_id", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("revision_actual_id", sa.Uuid),
        sa.Column("clave_aceptacion", sa.Text, nullable=False),
        sa.Column("huella_aceptacion", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        _instante("confirmado_en"),
        _instante("entrega_estimada_en", nullable=True),
        _instante("cerrado_en", nullable=True),
        sa.UniqueConstraint("solicitud_id", name="uq_pedidos_solicitud_id"),
        sa.UniqueConstraint("cliente_id", "clave_aceptacion", name="uq_pedidos_cliente_clave"),
    )
    op.create_table(
        "condiciones_pedido",
        sa.Column("pedido_id", sa.Uuid, sa.ForeignKey("pedidos.id"), primary_key=True),
        sa.Column("precio_pieza", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("total_cliente_acordado", sa.Numeric(12, 2), nullable=False),
        _instante("fijadas_en"),
        sa.Column("producto_id", sa.Uuid),
        sa.Column("producto_version_numero", sa.Integer),
        sa.Column("cantidad_catalogo", sa.Integer),
        sa.Column("precio_unitario_catalogo", sa.Numeric(12, 2)),
    )
    op.create_table(
        "historial_pedidos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("pedido_id", sa.Uuid, sa.ForeignKey("pedidos.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid, sa.ForeignKey("usuarios.id")),
        sa.Column("origen_proceso", sa.Text, nullable=False),
        sa.Column("estado_anterior", sa.Text),
        sa.Column("estado_nuevo", sa.Text, nullable=False),
        sa.Column("motivo", sa.Text),
        sa.Column("clave_operacion", sa.Text),
        _instante("ocurrido_en"),
    )
    op.create_table(
        "conversaciones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("pedido_id", sa.Uuid, sa.ForeignKey("pedidos.id"), nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.UniqueConstraint("pedido_id", name="uq_conversaciones_pedido_id"),
    )
    op.create_table(
        "participantes_conversacion",
        sa.Column("conversacion_id", sa.Uuid, sa.ForeignKey("conversaciones.id"), primary_key=True),
        sa.Column("usuario_id", sa.Uuid, sa.ForeignKey("usuarios.id"), primary_key=True),
        sa.Column("tipo_participacion", sa.Text, nullable=False),
        sa.Column("puede_enviar", sa.Boolean, nullable=False),
        sa.Column("activo", sa.Boolean, nullable=False),
        _instante("autorizado_en"),
    )


def downgrade() -> None:
    op.drop_table("participantes_conversacion")
    op.drop_table("conversaciones")
    op.drop_table("historial_pedidos")
    op.drop_table("condiciones_pedido")
    op.drop_table("pedidos")
    op.drop_table("propuestas_cambio_oferta")
    op.drop_table("oferta_versiones")
    op.drop_table("ofertas")
    op.drop_table("invitaciones_maker")
    op.drop_table("rondas_busqueda")
    op.drop_table("estimaciones")
    op.drop_table("solicitud_versiones")
    op.drop_table("solicitudes")
