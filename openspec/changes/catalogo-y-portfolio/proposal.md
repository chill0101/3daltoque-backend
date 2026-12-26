# Propuesta: Catálogo de productos y portfolio (F04, F25)

## Alcance
- Tablas y migración `0007_catalogo_y_portfolio`: `portfolio_trabajos`, `portfolio_archivos`, `productos_maker`, `producto_versiones`, `producto_archivos`.
- Rutas F04 (CRUD portfolio, máximo 5 fotos PD-02) y F25 (CRUD productos, publicación/pausa/retiro, listado propio antes de `/{id}`, filtro de borradores >90 días PD-12, pedido directo idempotente con bloqueo de autocompra y validación CABA).
- Verificación: `ruff`, `mypy --strict`, `pytest` de integración y contrato OpenAPI.
