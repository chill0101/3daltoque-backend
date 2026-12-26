# Propuesta: Avisos, reputación, administración, reportes y eventos (F14, F18, F20, F21, F24)

## Alcance
- Migración `0009_avisos_y_reputacion`: `preferencias_notificacion`, `notificaciones`, `envios_notificacion`, `valoraciones`, `valoracion_criterios`.
- Worker con manejadores reales y adaptador de correo local/Resend (`INT-04`).
- Allowlist `ALTOQUE_CUENTAS_SIMULADOR` (`CP-027`).
- Las 14 rutas OpenAPI restantes para completar 85/85 operaciones FastAPI (93/93 con Better Auth).
