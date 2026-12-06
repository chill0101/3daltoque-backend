# Propuesta: registro e ingreso (backend)

Responsable: pendiente de asignar. Aprobación de otra persona del equipo: pendiente.

## Why

Una persona necesita registrarse, ingresar y salir con un perfil Cliente antes de usar cualquier otra función. El backend tiene que reconocer la sesión de Better Auth y crear el perfil de negocio vinculado.

Origen en `docs-hidden`: F01 (versión 2.1), RF-01.1, RF-01.4, RF-01.5, RNF-04, CU-13 y ADR-004.

## What Changes

- El backend protege recursos con la sesión que consulta en Better Auth y propaga su renovación.
- Se agregan `POST /api/v1/identidad/perfil` y `GET /api/v1/identidad/perfil`, ya definidos en el contrato.
- Se agregan las tablas `usuarios`, `usuario_roles`, `clientes` y `aceptaciones_condiciones`.

Otro repositorio con un cambio del mismo nombre: `3daltoque-frontend` (componente de autenticación y pantallas Web).

Fuera de alcance:

- Verificación de correo y recuperación de contraseña: cambio `verificacion-y-recuperacion`.
- Celular: cambio `registro-e-ingreso` en `3daltoque-mobile`, después de elegir la plataforma.
- Perfil maker y selector de contexto, incluido AC-F01-03.
- Acceso de administración (regla de 8 horas y capacidades).

## Capabilities

### New Capabilities

- `acceso-con-sesion`: reconocimiento de la sesión, protección de mutaciones y permisos de cuenta y rol.
- `perfil-de-acceso`: alta y consulta del perfil de negocio de una identidad.

### Modified Capabilities

Ninguna.

## Impact

- Depende de la base del backend (rama `feat/base-backend`), que ya tiene la consulta de sesión y los permisos probados contra un Better Auth simulado. Falta conectarlos a rutas.
- La FK `usuarios.identidad_externa_id` requiere que el componente de autenticación cree antes `auth_users`.
- Casos de prueba relacionados: CP-RF-01-1-01 y 02, CP-RF-01-4-02 y CP-RF-01-5-01. Su cobertura es parcial y siguen en estado Planificado.

## Preguntas abiertas

| N.º | Pregunta | Bloquea | Se responde en |
| --- | --- | --- | --- |
| 1 | El contrato pide `condiciones_version_id` como UUID. `aceptaciones_condiciones` guarda tipo, versión, hash y referencia del documento. En lo revisado del contrato y el modelo no encontré una ruta ni una tabla que relacione ese UUID con el documento. ¿De dónde lo obtiene el cliente y cómo lo valida el servidor? | Sí | Contrato y modelo lógico |
| 2 | ¿Qué valores admite `usuarios.estado` y cuáles permiten operar? | Sí | Modelo lógico |
| 3 | ¿El equipo aprueba PostgreSQL con PostGIS, SQLAlchemy y Alembic? | Sí | ADR-001 |
| 4 | ¿Dónde se guarda la clave de operación y su contenido para detectar su reutilización? No encontré esa tabla en lo revisado del modelo. | Sí | Modelo lógico |
| 5 | ¿Qué valores lleva `acciones_permitidas` para un Cliente? No encontré su catálogo en lo revisado. | Sí | Contrato |
| 6 | ¿Qué documento de condiciones se usa mientras sus términos siguen pendientes (PD-12)? | Para producción | PD-12 |
