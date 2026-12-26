# 3DAltoque · Backend

API FastAPI y worker de 3DAltoque. Estado: fundaciones técnicas y adaptador de sesión con guardas de permisos. Todavía no expone rutas de negocio.

## Requisitos

[uv](https://docs.astral.sh/uv/), Python 3.12 o superior y Docker.

## Puesta en marcha (PowerShell)

```powershell
uv sync
```

```powershell
docker compose up -d --wait
```

Definir las variables de [.env.example](.env.example) en la sesión. La aplicación lee el entorno del proceso; no carga archivos `.env`. Con la base de `compose.yaml`:

```powershell
$env:ALTOQUE_ENTORNO = "local"
$env:ALTOQUE_DATABASE_URL = "postgresql+psycopg://altoque:altoque-local@127.0.0.1:55432/altoque"
$env:ALTOQUE_CURSOR_SECRET = [guid]::NewGuid().ToString("N")
```

```powershell
uv run alembic upgrade head
```

```powershell
uv run uvicorn altoque.composicion.app:crear_app --factory --no-access-log
```

El log de accesos de Uvicorn se desactiva porque incluye la URL completa; la aplicación registra la plantilla de cada ruta.

Worker: `uv run python -m altoque.worker`.

## Verificaciones

```powershell
$env:ALTOQUE_TEST_DATABASE_URL = "postgresql+psycopg://altoque:altoque-local@127.0.0.1:55432/altoque_pruebas"
```

```powershell
uv run pytest
```

```powershell
uv run ruff check .
```

```powershell
uv run mypy
```

Las pruebas de integración aplican y revierten migraciones y vacían tablas en `ALTOQUE_TEST_DATABASE_URL`. Usar siempre una base descartable. Sin esa variable se omiten; en CI son obligatorias.

## Contrato

`contrato/openapi.json` es una copia de `docs/diseno/openapi.json` de `docs-hidden`, rama `docs/pl04-alcance-piloto-caba`, commit `05602c9`. Los cambios se hacen primero en esa fuente.

## Identidad

`ResolverBetterAuth` consulta la sesión del componente de autenticación y `crear_dependencias` entrega las dependencias `sesion` y `actor`. Se prueban con un Better Auth simulado según el OpenAPI; la integración con el componente real está pendiente. La aplicación las conectará cuando exista el repositorio de cuentas. El control de acceso del administrador está pendiente y `exigir_rol` rechaza ese rol hasta entonces.

Pendiente para el despliegue: FastAPI consulta `get-session` desde una sola IP para todos los usuarios. El limitador por IP de Better Auth tiene que contemplarlo; un 429 en esa consulta se responde como 503.

## Valores provisionales

| Tema | Estado |
| --- | --- |
| Protección CSRF | Comprobación de `Origin` en mutaciones con cookie. El esquema de token CSRF sigue sin definir. |
| Formato de error | Sigue el esquema `Error` del OpenAPI mientras DIF-05-01 esté abierta. |
| Estados de `trabajos` y `eventos_salida` | `pendiente`, `en_proceso`, `completado`, `fallido`. El modelo lógico no enumera `EstadoTrabajo`. |
| Reintentos del worker | 5 intentos, reserva de 60 s y espera de 30 s por intento (PD-13). |
| Herramientas | uv, Ruff, mypy y pytest (D1-25); SQLAlchemy y Alembic (D1-11). |
