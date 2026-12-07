# Registro de ejecución — 2026-12-08-scene-label-entities-plan.md

## Interfaces entre tareas

| Tareas | Interfaz comprobada |
|---|---|
| 1 → 5, 6, 10 | Validación común de identidad, alias, tipo y fechas. |
| 2 → 3, 4, 5 | Tablas de entidades, asignaciones y enlaces de tags creadas antes de vistas, migración de datos y repositorio. |
| 3 → 4, 5, 7, 9 | Vista compatible y dimensiones permitidas después de migrar las filas antiguas. |
| 4 ↔ 6 | Los datos del vocabulario deben estar disponibles antes del traslado de las filas antiguas. |
| 5 → 6, 7, 8, 9, 10, 11, 13 | Repositorio y consultas de entidades compartidos por importación, catálogo, API y enriquecimiento. |
| 7 → 9, 13 | Dimensiones de escritura separadas de los nombres de lectura compatibles. |
| 8 → 11, 12, 13 | Rutas y contratos para edición, descripción, asignación y tags. |
| 9 → 10, 11, 13 | Propuestas, aprobación y datos de entidades en el perfil del artista. |
| 10 → 11, 13 | Validación de candidatos y conservación de `unsupported`. |
| 11 → 12, 13 | Generación de borradores y propuestas pendientes a partir de tareas. |
| 12 → 13 | El panel de entidades incorpora enlaces de tags en la tarea 13. |
| 1–13 → 14 | Verificación conjunta y documentación del comportamiento entregado. |

Ruling: La fila final de cada commit identifica al commit que la contiene por su asunto y el siguiente commit rellena su hash - el contenido del commit forma parte del cálculo de su propio hash - la última fila requiere consultar el historial o el informe de entrega para resolver el hash.

## Tareas terminadas

- Tarea 1 · `c40c6465e` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_rules.py -q` · RED por módulo ausente, GREEN 8 passed.
- Tarea 2 · commit que contiene esta fila (`feat: add the scene and label entity tables (migration 183)`) · `cd app && ../.venv/bin/python -m pytest tests/test_entities_migration.py tests/test_crate_schema_definition.py -q` · RED 8 failed, 16 passed por falta de 183 y sus tablas, GREEN 24 passed (PostgreSQL 15 local, 0 omitidas).
