# Spec Delta

## Purpose

Reconocer en el backend la sesión emitida por el componente de autenticación y aplicar las comprobaciones de cuenta y rol antes de operar.

## ADDED Requirements

### Requirement: Sesión vigente
El backend SHALL exigir en cada recurso protegido una sesión vigente según el componente de autenticación, consultada sin caché.

#### Scenario: Sesión ausente, vencida o revocada
- **WHEN** llega una petición sin sesión, con una sesión vencida o con una sesión revocada
- **THEN** el backend responde 401 `authentication_required` y conserva los datos

#### Scenario: Componente de autenticación no disponible
- **WHEN** el backend no obtiene una respuesta válida del componente de autenticación
- **THEN** responde 503 `integration_unavailable`, niega el acceso y conserva los datos

### Requirement: Renovación y secretos de sesión
El backend SHALL entregar al cliente la renovación de su sesión y MUST excluir los secretos de sesión de logs y cuerpos de respuesta.

#### Scenario: Sesión renovada
- **WHEN** el componente renueva la sesión durante una consulta
- **THEN** la respuesta del backend incluye la credencial renovada del mismo usuario

#### Scenario: Consultas de dos usuarios
- **WHEN** el backend consulta la sesión de un usuario después de la de otro
- **THEN** cada consulta usa solamente la credencial de su petición

### Requirement: Mutaciones con cookie
El backend MUST rechazar una mutación autenticada con cookie cuyo origen esté fuera de la lista permitida. El mecanismo adicional contra CSRF está pendiente de definición.

#### Scenario: Origen no permitido
- **WHEN** una mutación con cookie llega sin origen o desde un origen no permitido
- **THEN** el backend responde 403 `action_forbidden` y conserva los datos

### Requirement: Cuenta y rol
El backend SHALL comprobar el estado de la cuenta y los roles guardados en el servidor antes de ejecutar una operación que los exige.

#### Scenario: Identidad sin perfil de negocio
- **WHEN** una identidad con sesión vigente usa un recurso que exige perfil y todavía no lo tiene
- **THEN** el backend responde 409 `profile_setup_required`

#### Scenario: Cuenta sin permiso
- **WHEN** la cuenta está inhabilitada o carece del rol exigido, aunque la petición declare ese rol
- **THEN** el backend responde 403 `action_forbidden` y conserva el recurso
