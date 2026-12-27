# Especificación consolidada: Entrega completa Backend 3DAltoque

- **Contrato OpenAPI:** 85/85 operaciones FastAPI verificadas automáticamente (`tests/contrato/test_openapi.py`, 0 faltantes, 0 sobrantes). + 8 operaciones Better Auth = 93 operaciones totales.
- **Base de datos:** Migraciones `0001` a `0009` en PostGIS (`altoque`), cubriendo las 62 tablas del catálogo + `preferencias_notificacion`, `auth_login_attempts`, `auth_dev_emails`.
- **Funcionalidades cubiertas:** F01–F25 (`CU-01`–`CU-25`).
- **Reglas clave verificadas:** `CP-X-01` (aceptación concurrente), `CP-X-02` (`version_conflict`), `CP-X-04` (chat solo lectura), `CP-X-05` (membresía vencida C-06), `CP-027` (`ALTOQUE_CUENTAS_SIMULADOR`), `PD-07` (72 h soporte), `PD-08` (máx. 2 reprogramaciones), `DC-19` (admin < 8 h + capacidades granulares), `PERF-01` (50 makers / 10 concurrentes p95 < 2 s).
- **Evidencia:** `evidencia-e2e.json` y runner reproducible `scripts/verify-all-e2e.ps1`.
