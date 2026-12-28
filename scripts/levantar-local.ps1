# Levanta infraestructura local (PostGIS, MinIO S3, Mailpit), migraciones y seeds.
$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $PSScriptRoot
Set-Location $RepoDir

Write-Host "1) Levantando PostGIS, MinIO S3 y Mailpit..."
docker compose up -d
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$env:ALTOQUE_ENTORNO = "local"
$env:ALTOQUE_DATABASE_URL = if ($env:ALTOQUE_DATABASE_URL) { $env:ALTOQUE_DATABASE_URL } else { "postgresql+psycopg://altoque:altoque-local@127.0.0.1:55432/altoque" }

Write-Host "2) Aplicando migraciones Alembic..."
.\.venv\Scripts\alembic.exe upgrade head
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "3) Ejecutando seeds (e2e + demo local CABA)..."
.\.venv\Scripts\python.exe scripts/seed-e2e.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe scripts/seed-demo-local.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Infraestructura lista:"
Write-Host "  - PostGIS: 127.0.0.1:55432 (altoque / altoque_pruebas)"
Write-Host "  - MinIO S3 API: http://127.0.0.1:9000 (consola: http://127.0.0.1:9001)"
Write-Host "  - Mailpit SMTP: 127.0.0.1:1025 (bandeja web: http://127.0.0.1:8025)"
