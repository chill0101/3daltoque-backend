"""Tablas de configuración, soporte, membresías y pagos (F11)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _instante(nombre: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(nombre, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "configuraciones_versiones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("dominio", sa.Text, nullable=False),
        sa.Column("numero", sa.Integer, nullable=False),
        sa.Column("valores", JSONB, nullable=False),
        sa.Column("creada_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        sa.Column("motivo", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.UniqueConstraint("dominio", "numero", name="uq_configuraciones_dominio_numero"),
    )
    op.create_table(
        "activaciones_configuracion",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column(
            "configuracion_version_id",
            sa.Uuid,
            sa.ForeignKey("configuraciones_versiones.id"),
            nullable=False,
        ),
        sa.Column("dominio", sa.Text, nullable=False),
        _instante("vigente_desde"),
        _instante("vigente_hasta", nullable=True),
        sa.Column("activada_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        sa.Column("cerrada_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
    )
    op.create_table(
        "casos_soporte",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("reportado_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        sa.Column("pedido_id", sa.Uuid),
        sa.Column("revision_id", sa.Uuid),
        sa.Column("solicitud_id", sa.Uuid),
        sa.Column("pago_id", sa.Uuid),
        sa.Column("asignado_a", sa.Uuid, sa.ForeignKey("usuarios.id")),
        sa.Column("tipo", sa.Text, nullable=False),
        sa.Column("descripcion", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("resolucion", sa.Text),
        _instante("creado_en"),
        _instante("cerrado_en", nullable=True),
    )
    op.create_table(
        "planes_membresia_versiones",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("codigo_plan", sa.Text, nullable=False),
        sa.Column("numero", sa.Integer, nullable=False),
        sa.Column("importe", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("periodo_unidad", sa.Text, nullable=False),
        sa.Column("periodo_cantidad", sa.Integer, nullable=False),
        sa.Column("condiciones", JSONB, nullable=False),
        sa.Column(
            "configuracion_version_id", sa.Uuid, sa.ForeignKey("configuraciones_versiones.id")
        ),
        sa.Column("creado_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        _instante("creado_en"),
        sa.UniqueConstraint("codigo_plan", "numero", name="uq_planes_membresia_codigo_numero"),
    )
    op.create_table(
        "membresias_maker",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("maker_id", sa.Uuid, sa.ForeignKey("makers.id"), nullable=False),
        _instante("habilitado_inicial_en", nullable=True),
        sa.Column("es_fundador", sa.Boolean, nullable=False),
        sa.Column(
            "fundador_configuracion_id", sa.Uuid, sa.ForeignKey("configuraciones_versiones.id")
        ),
        sa.Column("fundador_asignado_por", sa.Uuid, sa.ForeignKey("usuarios.id")),
        _instante("fundador_asignado_en", nullable=True),
        _instante("creado_en"),
        sa.UniqueConstraint("maker_id", name="uq_membresias_maker_id"),
    )
    op.create_table(
        "compras_membresia",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("membresia_id", sa.Uuid, sa.ForeignKey("membresias_maker.id"), nullable=False),
        sa.Column(
            "plan_version_id",
            sa.Uuid,
            sa.ForeignKey("planes_membresia_versiones.id"),
            nullable=False,
        ),
        sa.Column("importe", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("periodo_unidad", sa.Text, nullable=False),
        sa.Column("periodo_cantidad", sa.Integer, nullable=False),
        sa.Column("condiciones_aceptadas", JSONB, nullable=False),
        sa.Column("clave_operacion", sa.Text, nullable=False),
        sa.Column("modo", sa.Text, nullable=False),
        sa.Column("entorno_aplicacion", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        _instante("creado_en"),
        sa.UniqueConstraint("membresia_id", "clave_operacion", name="uq_compras_membresia_clave"),
    )
    op.create_table(
        "periodos_membresia",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("membresia_id", sa.Uuid, sa.ForeignKey("membresias_maker.id"), nullable=False),
        sa.Column("origen", sa.Text, nullable=False),
        sa.Column("clave_origen", sa.Text, nullable=False),
        sa.Column("compra_id", sa.Uuid, sa.ForeignKey("compras_membresia.id")),
        sa.Column(
            "configuracion_version_id", sa.Uuid, sa.ForeignKey("configuraciones_versiones.id")
        ),
        _instante("inicio_en"),
        _instante("fin_en"),
        sa.Column("modo", sa.Text, nullable=False),
        sa.Column("entorno_aplicacion", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.UniqueConstraint("clave_origen", name="uq_periodos_membresia_clave_origen"),
    )
    op.create_table(
        "cuentas_pago",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("proveedor", sa.Text, nullable=False),
        sa.Column("ambiente_proveedor", sa.Text, nullable=False),
        sa.Column("cuenta_externa_id", sa.Text, nullable=False),
        sa.Column("credenciales_ref", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.Column("estado", sa.Text, nullable=False),
    )
    op.create_table(
        "pagos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("compra_id", sa.Uuid, sa.ForeignKey("compras_membresia.id"), nullable=False),
        sa.Column("modo", sa.Text, nullable=False),
        sa.Column("entorno_aplicacion", sa.Text, nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("importe_debido", sa.Numeric(12, 2), nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("conciliacion_estado", sa.Text, nullable=False),
        _instante("creado_en"),
        _instante("actualizado_en"),
    )
    op.create_table(
        "intentos_pago",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("pago_id", sa.Uuid, sa.ForeignKey("pagos.id"), nullable=False),
        sa.Column("cuenta_pago_id", sa.Uuid, sa.ForeignKey("cuentas_pago.id"), nullable=False),
        sa.Column("proveedor", sa.Text, nullable=False),
        sa.Column("ambiente_proveedor", sa.Text, nullable=False),
        sa.Column("modo", sa.Text, nullable=False),
        sa.Column("clave_operacion", sa.Text, nullable=False),
        sa.Column("referencia_negocio", sa.Text, nullable=False),
        sa.Column("referencia_checkout", sa.Text),
        sa.Column("importe_solicitado", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        sa.Column("ultimo_error", sa.Text),
        _instante("creado_en"),
        _instante("actualizado_en"),
        sa.UniqueConstraint("pago_id", "clave_operacion", name="uq_intentos_pago_clave"),
    )
    op.create_table(
        "operaciones_pago",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("intento_id", sa.Uuid, sa.ForeignKey("intentos_pago.id"), nullable=False),
        sa.Column("cuenta_pago_id", sa.Uuid, sa.ForeignKey("cuentas_pago.id"), nullable=False),
        sa.Column("proveedor", sa.Text, nullable=False),
        sa.Column("ambiente_proveedor", sa.Text, nullable=False),
        sa.Column("tipo_recurso", sa.Text, nullable=False),
        sa.Column("recurso_externo_id", sa.Text, nullable=False),
        sa.Column("tipo_operacion", sa.Text, nullable=False),
        sa.Column("estado_proveedor", sa.Text, nullable=False),
        sa.Column("estado_local", sa.Text, nullable=False),
        sa.Column("importe_bruto", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("costo_proveedor_real", sa.Numeric(12, 2)),
        _instante("ocurrida_en"),
        _instante("verificada_en"),
    )
    op.create_table(
        "eventos_proveedor",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("cuenta_pago_id", sa.Uuid, sa.ForeignKey("cuentas_pago.id"), nullable=False),
        sa.Column("evento_externo_id", sa.Text, nullable=False),
        sa.Column("tipo_evento", sa.Text, nullable=False),
        sa.Column("recurso_externo_id", sa.Text, nullable=False),
        sa.Column("operacion_pago_id", sa.Uuid, sa.ForeignKey("operaciones_pago.id")),
        sa.Column("estado_procesamiento", sa.Text, nullable=False),
        sa.Column("payload_minimo", JSONB, nullable=False),
        _instante("recibido_en"),
        _instante("procesado_en", nullable=True),
        sa.Column("error_procesamiento", sa.Text),
        sa.UniqueConstraint(
            "cuenta_pago_id", "evento_externo_id", name="uq_eventos_proveedor_cuenta_evento"
        ),
    )
    op.create_table(
        "reembolsos",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("pago_id", sa.Uuid, sa.ForeignKey("pagos.id"), nullable=False),
        sa.Column("operacion_cobro_id", sa.Uuid, sa.ForeignKey("operaciones_pago.id")),
        sa.Column("operacion_resultado_id", sa.Uuid, sa.ForeignKey("operaciones_pago.id")),
        sa.Column("solicitado_por", sa.Uuid, sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("monto", sa.Numeric(12, 2), nullable=False),
        sa.Column("moneda", sa.Text, nullable=False),
        sa.Column("motivo", sa.Text, nullable=False),
        sa.Column("clave_operacion", sa.Text, nullable=False),
        sa.Column("estado", sa.Text, nullable=False),
        _instante("creado_en"),
        sa.UniqueConstraint("pago_id", "clave_operacion", name="uq_reembolsos_pago_clave"),
    )


def downgrade() -> None:
    op.drop_table("reembolsos")
    op.drop_table("eventos_proveedor")
    op.drop_table("operaciones_pago")
    op.drop_table("intentos_pago")
    op.drop_table("pagos")
    op.drop_table("cuentas_pago")
    op.drop_table("periodos_membresia")
    op.drop_table("compras_membresia")
    op.drop_table("membresias_maker")
    op.drop_table("planes_membresia_versiones")
    op.drop_table("casos_soporte")
    op.drop_table("activaciones_configuracion")
    op.drop_table("configuraciones_versiones")
