# Propuesta: perfiles y archivos privados

Origen en `docs-hidden`: F02, F03 (sin habilitación comercial), F23, RF-01.2, RF-01.3, RF-09.1, RF-10.1..10.4, CU-21, CU-22, CU-24.

## Alcance
- Migración `0004_perfiles_y_archivos.py` (`ubicaciones`, `makers`, `impresoras`, `materiales`, `capacidades_impresora`, `archivos`, `analisis_archivos`, FK `clientes.ubicacion_id`).
- `AlmacenamientoLocal` con URLs firmadas HMAC de 300 s (PD-12), validación de magic bytes (PD-02) y analizador geométrico STL binario/ASCII.
- Rutas F02, F03 (excepto habilitación que entra en PR 4) y F23.
- Pantallas Web `WEB-CLI-01` (`/mi-perfil`), `WEB-MKR-01` (`/maker/perfil`), perfil público `/makers/[id]` y `ContextSwitcher`.
