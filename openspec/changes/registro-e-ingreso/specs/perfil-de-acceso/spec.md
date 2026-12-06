# Spec Delta

## Purpose

Vincular una identidad de acceso con su cuenta de negocio, con el perfil Cliente y la aceptación de condiciones, y permitir consultar ese estado.

## ADDED Requirements

### Requirement: Alta del perfil Cliente
`POST /api/v1/identidad/perfil` SHALL crear en una sola transacción el usuario, el rol Cliente, el perfil Cliente y la aceptación de condiciones de la identidad de la sesión.

#### Scenario: Alta nueva
- **WHEN** una identidad sin perfil envía una versión de condiciones vigente y una clave de operación
- **THEN** el backend crea los cuatro registros y responde 201 con el perfil de acceso

#### Scenario: Falla durante el alta
- **WHEN** falla la creación de cualquiera de los registros
- **THEN** el backend conserva el estado anterior, sin cuenta parcial

#### Scenario: Condiciones no vigentes
- **WHEN** la versión enviada no corresponde a las condiciones vigentes
- **THEN** el backend informa el campo a corregir y no crea registros

### Requirement: Rol asignado por el servidor
El alta pública MUST asignar solamente el rol Cliente.

#### Scenario: Intento de elegir un rol
- **WHEN** la petición agrega un campo con el rol maker o administrador
- **THEN** el backend la rechaza y no concede ningún rol

### Requirement: Alta repetible
El alta SHALL conservar una sola cuenta de negocio por identidad ante repeticiones y peticiones simultáneas.

#### Scenario: Reintento después de una interrupción
- **WHEN** una identidad que ya tiene perfil repite el alta
- **THEN** el backend responde 200 con el perfil existente

#### Scenario: Peticiones simultáneas
- **WHEN** llegan dos altas simultáneas de la misma identidad
- **THEN** existe un solo usuario, un rol Cliente, un perfil y una aceptación

#### Scenario: Clave reutilizada con otro contenido
- **WHEN** se reutiliza una clave de operación con un contenido distinto
- **THEN** el backend responde 409 `idempotency_conflict` y conserva el primer resultado

#### Scenario: Falta la clave de operación
- **WHEN** el alta llega sin `Idempotency-Key`
- **THEN** el backend rechaza la petición como inválida y no crea registros

### Requirement: Consulta del perfil de acceso
`GET /api/v1/identidad/perfil` SHALL devolver el identificador de negocio, los roles, las acciones permitidas, el estado del correo y el vencimiento de la sesión.

#### Scenario: Perfil existente
- **WHEN** un usuario con sesión vigente y cuenta habilitada consulta su perfil
- **THEN** recibe 200 con sus propios datos de acceso, incluido el estado de verificación del correo

#### Scenario: Alta pendiente
- **WHEN** una identidad con sesión vigente y sin perfil consulta
- **THEN** recibe 409 `profile_setup_required`
