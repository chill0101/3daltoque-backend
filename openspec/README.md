# Cómo trabajamos con OpenSpec

Cada repositorio de código tiene su propio OpenSpec. El flujo de equipo descripto acá es una propuesta hasta que los tres integrantes lo aprueben.

## Qué guarda cada carpeta

| Ubicación | Contenido |
| --- | --- |
| `docs-hidden` | Qué hace el producto: funcionalidades, requisitos, modelo de datos y contrato de API. |
| `openspec/specs/` | Comportamiento ya implementado en este repositorio. Empieza vacía y crece al archivar cambios. |
| `openspec/changes/<nombre>/` | Un cambio en curso: `proposal.md`, `specs/`, `design.md` y `tasks.md`. |
| `openspec/changes/archive/` | Cambios terminados. |

## Preparación

Requiere Node 22.20.0 o superior. Usamos la versión 2.2.0 para que los tres tengamos el mismo comportamiento.

```powershell
npm install -g @fission-ai/openspec@2.2.0
```

La herramienta registra nombres de comandos y versión de forma anónima. Para desactivarlo:

```powershell
openspec config set telemetry.enabled false
```

El repositorio incluye las instrucciones para Claude Code (`.claude/skills/`) y la carpeta común `.agents/skills/`, que usan otras herramientas. Para sumar otra herramienta, ejecutar `openspec init --tools <id>` en la raíz.

Abrir la sesión de trabajo en este repositorio y dar acceso de lectura a la carpeta de `docs-hidden`.

## Flujo de un cambio

| Paso | Claude Code | Resultado |
| --- | --- | --- |
| 1. Explorar (opcional) | `/openspec-explore` | Dudas y alternativas aclaradas. |
| 2. Proponer | `/openspec-propose` | Carpeta del cambio con propuesta, requisitos, diseño y tareas. |
| 3. Revisar | Otra persona del equipo | Aprobación de la propuesta antes de programar. |
| 4. Implementar | `/openspec-apply-change` | Código y pruebas, marcando `tasks.md`. |
| 5. Integrar | Pull request revisado por otra persona | Código en la rama principal. |
| 6. Archivar | `/openspec-archive-change` | `openspec/specs/` actualizado y cambio movido al archivo. |

En otras herramientas cambia la forma de invocar cada paso. Ver [herramientas compatibles](https://github.com/Fission-AI/OpenSpec/blob/main/docs/supported-tools.md).

Para consultar el estado y comprobar el formato:

```powershell
openspec list
```

```powershell
openspec validate --all
```

## Acuerdos propuestos

- Nombre del cambio en minúsculas y con guiones, por ejemplo `registro-e-ingreso`.
- Un cambio es una parte entregable y pequeña de una funcionalidad.
- La rama usa el nombre del cambio: `feat/<nombre>` o `fix/<nombre>`.
- Si el cambio toca varios repositorios, usa el mismo nombre en todos. Cuando modifica el contrato, se actualiza primero `docs-hidden`, después backend y luego web y celular.
- Cada cambio tiene una persona responsable, indicada en `proposal.md`.
