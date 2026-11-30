# 3DAltoque · backend

## Forma de trabajo

Este repositorio usa OpenSpec. Leer [openspec/README.md](openspec/README.md) y el contexto de [openspec/config.yaml](openspec/config.yaml). Todo cambio de comportamiento empieza con una propuesta en `openspec/changes/`.

## Fuente de requisitos

La documentación del producto vive en `docs-hidden`. Un requisito nuevo o una diferencia entre documentos se corrige primero allí. Una ruta o campo nuevo se agrega primero a `docs/diseno/openapi.json`.

## Reglas

- El backend decide permisos, importes, estados y vigencias.
- Logs y respuestas excluyen secretos, mensajes, archivos y domicilios exactos.
- Cada recurso nuevo incluye pruebas de permisos positivas y negativas.
- El piloto opera dentro de CABA.
- Sin credenciales, datos personales ni domicilios reales. Las pruebas usan datos sintéticos.

## Organización

`src/altoque/`: `dominio` y `aplicacion` sin dependencias de infraestructura; `adaptadores`; `composicion`; `worker`. `migraciones/` contiene Alembic. Una prueba de arquitectura verifica las capas.

## Comandos

Ver [README.md](README.md). Antes de abrir una pull request: `uv run pytest`, `uv run ruff check .` y `uv run mypy`.

Este repositorio es público.
