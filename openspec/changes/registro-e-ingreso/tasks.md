# Tasks

## 0. Antes de programar

- [ ] 0.1 Obtener la aprobación de otra persona sobre esta propuesta; queda registrada con nombre y fecha en `proposal.md`.
- [x] 0.2 Responder las preguntas 1 a 5 en `docs-hidden`; se verifica con las fuentes actualizadas y, si cambia el contrato, con la nueva copia en `contrato/openapi.json`.
- [x] 0.3 Integrar la base del backend en la rama (merge de `feat/base-backend` con pruebas automáticas aprobadas).
- [ ] 0.4 Ajustar los requisitos, el diseño y las tareas a las respuestas; `openspec validate registro-e-ingreso --strict` pasa.

## 1. Cuenta de negocio

- [x] 1.1 Crear la migración de `usuarios`, `usuario_roles`, `clientes`, `condiciones_versiones`, `operaciones_idempotentes` y `aceptaciones_condiciones` con sus restricciones; se aplica y revierte en una base vacía.
- [x] 1.2 Implementar el repositorio de cuentas; sus pruebas cubren cuenta habilitada, inhabilitada, sin perfil y rol revocado.

## 2. Rutas de perfil

- [x] 2.1 Implementar el alta transaccional; las pruebas cubren alta nueva, falla intermedia, condiciones no vigentes e intento de elegir rol.
- [x] 2.2 Hacer el alta repetible; las pruebas cubren reintento, peticiones simultáneas, clave reutilizada y clave ausente.
- [x] 2.3 Implementar la consulta del perfil; las pruebas cubren 200, 401, 403 y 409.
- [x] 2.4 Conectar las dependencias de identidad a la aplicación; la prueba de contrato pasa con las dos rutas y las pruebas de sesión siguen aprobadas.

## 3. Integración con el componente real

- [ ] 3.1 Probar contra el componente de autenticación del cambio de web: sesión vigente, revocada, renovada y componente caído; registrar versión, entorno, fecha y resultado.
- [ ] 3.2 Documentar en `README.md` la configuración y el orden de migraciones; se verifica siguiendo los pasos sobre una base vacía.
