# Design

## Context

La base del backend tiene el puerto `ResolverSesion`, el adaptador HTTP hacia Better Auth, las dependencias `sesion` y `actor` y los permisos de cuenta, rol y propiedad. Sus pruebas usan un Better Auth simulado según el OpenAPI. La aplicación todavía no conecta esas dependencias y no tiene repositorio de cuentas ni rutas de negocio.

## Goals / Non-Goals

**Goals:** conectar la identidad a la aplicación, persistir la cuenta de negocio y exponer las dos rutas de perfil. Los cambios de contrato se limitan a lo que resuelvan las preguntas 1 y 5 de la propuesta.

**Non-Goals:** credenciales, contraseñas, duración de sesiones y límite de intentos, que pertenecen al componente de autenticación.

## Decisions

- **Reutilizar la consulta de sesión existente.** Better Auth conserva la autoridad sobre la sesión. La alternativa de leer sus tablas desde FastAPI acopla el backend a su esquema.
- **Repositorio de cuentas detrás de `RepositorioCuentas`.** El dominio y la aplicación siguen sin depender de la persistencia.
- **Unicidad de `identidad_externa_id` como garantía del alta única.** La restricción de la base resuelve las peticiones simultáneas; una comprobación previa en código deja una ventana de carrera. La detección de claves reutilizadas depende de la pregunta 4.
- **Migraciones separadas por dueño (ADR-004).** El componente de autenticación crea `auth_*`; FastAPI crea las tablas de negocio y la FK. Las pruebas del backend crean un `auth_users` mínimo de prueba.
- **`clientes.ubicacion_id` queda para el cambio de perfiles (propuesta).** La columna referencia `ubicaciones`, que está fuera de este alcance. El equipo tiene que aprobar esta entrega parcial de la tabla.
- **Condiciones vigentes (propuesta, sujeta a la pregunta 1).** El servidor configura el documento vigente con su UUID, tipo, versión, hash y referencia. La forma en que el cliente obtiene el UUID se agrega primero al contrato en `docs-hidden`.

## Risks / Trade-offs

- [FastAPI consulta la sesión desde una sola IP y el limitador por IP de Better Auth puede responder 429, que llega al usuario como 503] → El cambio de web configura ese límite y la prueba integrada lo comprueba.
- [La FK a `auth_users` obliga a desplegar primero el componente de autenticación] → Documentar el orden de migraciones.
- [El simulado puede diferir de Better Auth real] → La integración contra el componente real es una tarea de cierre.
