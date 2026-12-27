# Runner reproducible para agentes: verifica backend, contratos, mobile y frontend.
$ErrorActionPreference = "Stop"

$root = Resolve-Path "$PSScriptRoot\..\.."
$backend = Join-Path $root "3daltoque-backend"
$frontend = Join-Path $root "3daltoque-frontend"
$mobile = Join-Path $root "3daltoque-mobile"

Write-Host "== 1. Backend (ruff, mypy, pytest, OpenAPI 85/85, E2E) =="
Set-Location $backend
if (-not $env:ALTOQUE_TEST_DATABASE_URL) {
  throw "Definí ALTOQUE_TEST_DATABASE_URL antes de ejecutar verify-all-e2e.ps1."
}
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe src
.\.venv\Scripts\pytest.exe --basetemp="$env:TEMP\altoque-pytest" -q

Write-Host "== 2. Mobile (typecheck y unit tests) =="
Set-Location $mobile
npm run typecheck
npm test

Write-Host "== 3. Frontend (typecheck, vitest y build) =="
Set-Location $frontend
npm run typecheck
npm test
npm run build

Write-Host "Verificacion completa EXITOSA."
