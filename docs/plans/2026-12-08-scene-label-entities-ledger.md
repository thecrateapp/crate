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

Ruling: La tarea 3 añade los CHECK con NOT VALID hasta que la tarea 4 migra las filas históricas y valida los CHECK - las escrituras nuevas deben respetar las restricciones y el commit intermedio debe conservar los datos antiguos - el estado intermedio conserva filas antiguas que la vista ya no muestra.

Ruling: Las pruebas de los escritores antiguos de escenas y sellos usan temporalmente el esquema 182 y el downgrade de 179 baja primero 183 - las tareas 7 y 9 cambian esos escritores después del cambio de esquema - estas pruebas siguen cubriendo el comportamiento anterior hasta que se sustituyan sus fixtures por entidades.

Ruling: La vista conserva un registro de sello del catálogo con su slug original si el MBID no tiene correspondencia - el plan mantiene la lectura histórica y la vista de entidades solo incluye identidades resueltas - un sello no resuelto puede aparecer como lectura compatible sin ficha de entidad.

Ruling: Los valores históricos de un tag sin entidad conocida se quedan como tags crudos y solo una pertenencia aprobada genera un stub - prevalece la sección 4 del diseño sobre el paso 1 de la tarea 4 - un valor que existía solo en la taxonomía de facetas puede requerir que se cree su entidad y se reponga el enlace.

Ruling: Los sellos con MBID nuevo reutilizan un slug o alias sin MBID si hay una única coincidencia y reciben un sufijo estable si ese nombre ya está ocupado - se conserva una entidad por MBID sin fusionar sellos homónimos - un nombre nuevo puede verse con un sufijo hasta que se revise.

Ruling: La fusión de sellos registra MBIDs secundarios en una tabla con FK al sello destino - las filas y el historial de crate-brain conservan el MBID recibido y una importación posterior sigue resolviendo al destino - una edición de la identidad del sello debe considerar también sus MBIDs secundarios.

Ruling: La fusión conserva la asignación del destino cuando el mismo artista ya pertenece a ambas entidades - la clave solo admite una pertenencia y el destino prevalece - se pierde la procedencia de la asignación duplicada del origen.

Ruling: Se retiró el alias ambiguo `uk hardcore` de `new-wave-of-british-hardcore` y `uk-crust-punk` en la copia versionada - el CSV lo asignaba a ambas y el diseño exige rechazar colisiones - una búsqueda por ese alias no propondrá ninguna de las dos.

Ruling: `genres.csv` incluye 52 referencias adicionales tomadas de la columna `genre` de las escenas - esas referencias no estaban ni entre las 36 filas originales ni en la taxonomía base y el vocabulario debe validar en una instalación limpia - una instalación sin esos géneros incorpora los nombres que la hoja de escenas ya referencia.

Ruling: El subcomando vive en `./crate` y delega a `python -m crate.entities_seed` - `crate/crate_cli.py` invoca el binario Rust de audio y no despacha comandos de administración - los despliegues con otro binario `crate` deben usar el script del repositorio o invocar el módulo Python en el contenedor.

Ruling: En revisión 182 el importador puede preparar las tablas y vistas auxiliares bajo el bloqueo de migración - el diseño pide sembrar antes de migrar las facetas y 182 todavía carece de tablas de entidades - un importador previo a 183 crea las tablas de destino, mientras la vista de facetas de 182 sigue mostrando los datos anteriores.

Ruling: Los enlaces de género de la semilla usan el origen `seed` de la vía existente `artist_genres` y conservan los anteriores - la importación es aditiva y no debe borrar el trabajo manual - los enlaces de la semilla no se pueden retirar quitando una fila del CSV.

Ruling: El registro de la tarea de importación se agrupa con el registro de los demás handlers en la tarea 11 - la orden CLI y el importador quedan disponibles en la tarea 6 - un operador que aplique solo el commit 6 debe usar la CLI.

Ruling: Los lectores de facetas comparten una vista de alias de facetas y entidades - la vista de asignaciones conserva los slugs canónicos, pero por sí sola no resolvía alias en rutas, reglas de playlist y radios - un despliegue que ejecute el código nuevo precisa migrar a 183 antes de servir esas lecturas.

Ruling: La política y el contrato HTTP de facetas de crate-brain limitan dimensiones a era, origen y sello; las pruebas genéricas que almacenaban escenas usan dimensiones vigentes - 183 impide esos registros y el diseño conserva solo las lecturas compatibles - un cliente anterior que envíe `scene` en la política recibirá 422.

Ruling: El admin solicita `GET /api/search?fields=entities` para recibir escenas y sellos junto con la búsqueda local - el read plane Go ya reenvía consultas con campos explícitos a FastAPI y el diseño reserva la búsqueda de entidades en Listen para fase 2 - un cliente nuevo debe pedir el campo explícito para obtener los resultados.

Ruling: La aprobación admite declarar los conjuntos que reemplaza con `entity_dimensions` y `replace_stored_facets` y conserva los conjuntos ajenos a la operación - la revisión pide que una aprobación no borre el otro tipo y un conjunto vacío necesita un alcance explícito - un cliente anterior que omita un tipo conserva ese tipo, y debe declarar su alcance para vaciarlo.

Ruling: Una propuesta de entidad nueva debe coincidir con una tarea de inferencia completada del artista además de pasar ambas capacidades - se conserva una procedencia de IA verificable y se impide alterar la propuesta bajo el mismo identificador - una corrección manual de un borrador requiere crear la entidad en el editor o revisar una nueva propuesta.

Ruling: Una inferencia general con respuesta de crate-brain pide escenas y sellos al modelo y conserva las facetas de catálogo; una revisión limitada a era u origen omite el modelo si todas sus dimensiones están cubiertas - así se concilian el catálogo primero y el caso de prueba de refinado de la tarea 10 - el refinado exclusivo de era u origen no fuerza una segunda opinión cuando el catálogo ya cubre la petición.

Ruling: Los candidatos inválidos se devuelven en `unsupported` con tipo, valor y motivo, fuera del conjunto aprobable - evita que un cliente antiguo los seleccione como candidatos de IA - los clientes que quieran mostrarlos necesitan consumir ese bloque.

Ruling: La revisión 183 amplía también los CHECK del registro de acciones de IA y el downgrade conserva el historial como en 174 - sin admitir los dos IDs en SQL, los perfiles y el presupuesto rechazan sus llamadas - al bajar de versión se retiran los vínculos a los perfiles de las acciones nuevas.

Ruling: El barrido manual tiene una tarea coordinadora acotada que encola una tarea `ai_bulk` deduplicada por artista sin pertenencias de escena ni sello - evita un recorrido y un lote de despachos síncronos dentro de la petición HTTP - el resultado del barrido informa del encolado y el trabajo de inferencia termina por artista.

Ruling: La inferencia automática desde contenido nuevo se activa cuando el artista no existía antes de sincronizar o el importador lo indica explícitamente - añadir un álbum a un artista conocido no debe disparar otra llamada - las altas antiguas o ya sincronizadas sin esa señal se cubren con el barrido manual.

Ruling: El guardado con ID de borrador de IA conserva la procedencia solo si el texto coincide con la tarea completada de esa entidad - la edición humana debe registrarse como manual - una edición de un borrador debe guardar sin su ID de tarea.

## Tareas terminadas

- Tarea 1 · `c40c6465e` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_rules.py -q` · RED por módulo ausente, GREEN 8 passed.
- Tarea 2 · `12946c4fd` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_migration.py tests/test_crate_schema_definition.py -q` · RED 8 failed, 16 passed por falta de 183 y sus tablas, GREEN 24 passed (PostgreSQL 15 local, 0 omitidas).
- Tarea 3 · `e27626b51` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_migration.py tests/test_artist_facets.py tests/test_catalog_facets_migration.py -q` · RED 5 failed, 8 passed en migración (el downgrade aún no tenía vistas nuevas que quitar), GREEN 67 passed (PostgreSQL 15 local, 0 omitidas).
- Tarea 4 · `abf3c29ed` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_migration.py tests/test_crate_schema_definition.py tests/test_artist_facets.py tests/test_catalog_facets_migration.py -q` · RED 10 failed, 13 passed en migración (colisión de alias reproducida también tras corregir su fixture), GREEN 94 passed (PostgreSQL 15 local, 0 omitidas).
- Tarea 5 · `460c21970` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_db.py tests/test_entities_migration.py tests/test_db_access_boundaries.py tests/test_db_facade_exports.py -q` · RED por módulo ausente y una regresión de escena padre reproducida, GREEN 42 passed (PostgreSQL 15 local, 0 omitidas).
- Tarea 6 · `6ec66b6f9` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_seed.py tests/test_entities_migration.py tests/test_db_access_boundaries.py -q` · RED por módulo ausente y presembrado que ocultaba facetas, GREEN 38 passed (PostgreSQL 15 local, 0 omitidas). `./crate entities import-seed --help` salió 0. Se importaron las 163 escenas y 23 sellos versionados en una base de pruebas.
- Tarea 7 · `44fa5522e` · `cd app && ../.venv/bin/python -m pytest tests/test_entity_facet_write_paths.py tests/test_artist_facets.py tests/test_catalog_facets_{policy,api,repository,merge,aliases}.py tests/test_genre_taxonomy_facets.py tests/test_entities_migration.py -q` · RED en los escritores, mapeo, MBID y resolución de alias, GREEN 170 passed. `pytest tests/test_catalog_suppressions_migration.py tests/test_db_access_boundaries.py tests/test_db_facade_exports.py -q` · 11 passed. Ambas series con PostgreSQL 15 local y 0 omitidas.
- Tarea 8 · `cac6c190a` · `cd app && ../.venv/bin/python -m pytest tests/test_entities_api.py tests/test_openapi_contract.py::test_openapi_exposes_authenticated_scene_and_label_entities tests/test_db_access_boundaries.py -q --disable-warnings` · RED 11 failed, 49 passed en API y OpenAPI antes de implementar, GREEN 16 passed y 49 advertencias de OpenAPI (PostgreSQL 15 local, 0 omitidas). Repetición completa con `pytest tests/test_entities_api.py tests/test_openapi_contract.py tests/test_entities_db.py tests/test_entities_seed.py tests/test_db_access_boundaries.py tests/test_api_security.py -q`: 90 passed, 2499 avisos previos de OpenAPI y 0 omitidas.
- Tarea 9 · `7c1dd8116` · `cd app && ../.venv/bin/python -m pytest tests/test_browse_artist_api.py tests/test_artist_facets.py tests/test_entities_db.py -q --tb=short` · RED 7 failed, 71 passed antes de añadir entidades al perfil y la aprobación, GREEN 93 passed (PostgreSQL 15 local, 0 omitidas).
- Tarea 10 · `ff290e0ee` · `cd app && ../.venv/bin/python -m pytest tests/test_artist_facet_inference.py tests/test_artist_facets.py tests/test_db_access_boundaries.py -q --tb=short` · RED 8 failed, 2 passed en pruebas de inferencia, GREEN 68 passed (PostgreSQL 15 local, 0 omitidas, proveedor simulado).
- Tarea 11 · `64117ea39` · `cd app && ../.venv/bin/python -m pytest tests/test_entity_enrichment.py tests/test_ai_actions.py tests/test_task_runtime_contract.py tests/test_actor_config.py tests/test_catalog_facets_tasks.py -q --tb=short` · RED 9 failed, 1 passed en enriquecimiento, GREEN 90 passed (PostgreSQL 15 local, 0 omitidas, proveedor simulado). Las pruebas de migración incluidas en la ejecución anterior pasaron. Se instalaron NumPy, SciPy y SoundFile en la venv local para importar los handlers al comprobar las colas.
- Tarea 12 · `fbfa546f7` · `npm run --workspace=app/ui test -- entities Genres.test CommandPalette.test` · RED 2 pruebas fallidas y componentes pendientes, GREEN 63 passed. `npm run --workspace=app/ui typecheck` y `npm run design-system:showcase:check` pasaron.
- Tarea 13 · `fe4fa2179` · `npm run --workspace=app/ui test -- artist RawTagFacetDialog CrateBrain.test GenreFacetsPane SuppressValueDialog entities` · RED 5 failed, GREEN 296 passed. Repetición posterior de `-- entities GenreFacetsPane` · 9 passed. Typecheck y lint de Admin pasaron. `cd app && ../.venv/bin/python -m pytest tests/test_entities_api.py tests/test_artist_facets.py tests/test_genre_taxonomy_facets.py tests/test_artist_facet_inference.py tests/test_db_access_boundaries.py tests/test_entity_enrichment.py -q --tb=short` · RED por ruta ausente (1 failed de 11); regresión ampliada detectó 8 fallos de aprobación y separación de capas, GREEN 94 passed con PostgreSQL 15 local. `pytest tests/test_entity_enrichment.py::test_approval_clears_completed_artist_suggestion` · 1 passed con PostgreSQL, 0 omitidas.

Ruling: El panel de facetas solicita `include_entities=false` y la API mantiene el resultado histórico por defecto - así la paginación del panel excluye escenas y sellos antes de contar y los lectores de compatibilidad conservan su contrato - un cliente nuevo debe pedir el filtro para ofrecer únicamente facetas editables.

Ruling: El editor enlaza solo tags ya clasificados como híbridos y la lista desactiva la retirada directa de pertenencias derivadas de tags o catálogo - la tabla de enlaces conserva el género canónico y las asignaciones derivadas se controlan en su origen - para retirar una asignación derivada se cambia el enlace al tag o la política del catálogo.

Ruling: La revisión arranca con los borradores de entidad apagados y el alta exige ambas capacidades; los valores manuales de escena y sello se eligen con el selector de entidades - hace explícita el alta en el vocabulario y conserva la selección de entidades canónicas - los curadores deben marcar el borrador deliberadamente o buscar la entidad existente en la ficha.

Ruling: Las pruebas de los cuatro componentes de administración comparten `EntityManagement.test.tsx` - reutilizan el montaje de permisos, datos y tareas simuladas con los casos del plan - los tests de un componente se localizan por su bloque dentro del fichero común.

Ruling: Las correcciones de la revisión final se incluyen en la tarea 14 - los 13 commits de implementación y los cuatro commits iniciales se conservan - el commit de documentación también contiene las correcciones y sus regresiones.

Ruling: El tope combinado de 12 se aplica a nuevas asignaciones directas manuales o de IA; la importación y la migración conservan los datos históricos - ambos requisitos prevalecen para sus respectivas vías y la curación puede mantener o retirar pertenencias existentes - un artista importado por encima del tope requiere reducir sus asignaciones antes de añadir otra manualmente o con IA.

Ruling: Los barridos priorizan artistas sin intentos y luego los que llevan más tiempo sin revisarse - con el límite por pasada, revisar los mismos primeros IDs impedía llegar al resto de la biblioteca - el orden de barrido cambia y las reejecuciones pueden revisar artistas anteriores cuando ya hayan pasado los nuevos.

Ruling: Las pruebas de diseño de Admin y el control compartido de selectores se actualizan para los nuevos componentes - los registros declaran usos concretos y los filtros cortos de escenas reutilizan chips - cualquier cambio futuro del control o su ubicación requiere actualizar esa comprobación.

Ruling: Las pruebas y la prueba de humo usaron servicios locales aislados de los proyectos `crate-dev` y `crate-test` existentes - el Makefile usa nombres fijos y podría desmontar contenedores de otro checkout - la prueba de humo arrancó Admin, FastAPI, PostgreSQL y Redis y no ejecutó la topología completa de workers y servicios desplegados.

Ruling: El subpanel Catalog registry conserva su contrato de lectura y toma el uso local de las entidades y los enlaces híbridos nuevos - las tablas de facetas antiguas ya no contienen esas pertenencias - el campo histórico `facets_href` lleva al editor local cuando el valor ya tiene entidad.

Ruling: Tras el reinicio se reanudó pytest con las pruebas pendientes, los fallos por reproducir y los archivos cuyas aserciones se actualizaron - el terminal original dejó un progreso parcial y se conservaron solo los resultados atribuibles a un prefijo inequívoco de la colección - las cifras de la suite ampliada combinan ese prefijo con una segunda ejecución local, con identificadores de resultados persistentes.

Final: corregidos los siete hallazgos del revisor con nueve casos RED→GREEN. Incluye vaciado de escenas por alcance, tope directo y automático, avance del barrido, reimportación con alias, normalización de MBID, informe de asignaciones históricas que colisionan y aprobación del sello correcto por MBID. Conjunto de regresión de entidades con PostgreSQL 15 local, 238 passed y 0 omitidas.

Final: corregida la lectura de uso y tags del registro histórico. Las cuatro pruebas de registro reprodujeron el fallo antes del cambio. La suite ampliada de registro, facetas de catálogo, taxonomía, acciones de IA y audio pasó 194 pruebas con PostgreSQL local y 0 omitidas. Las pruebas de migraciones históricas mantienen sus listas de acciones correspondientes a su revisión. La prueba de la interfaz del registro pasó 11 casos.

Final: registradas las rutas de entidades en el catálogo de métricas y los cuatro handlers en el catálogo de tareas. Las pruebas `test_catalogue_covers_documented_http_route_templates` y `test_every_handler_type_has_a_catalog_entry` reprodujeron el fallo. Las repeticiones de API, OpenAPI y métricas pasaron 16 casos. Las de tareas, métricas y enriquecimiento pasaron 22.

- Tarea 14 · commit que contiene esta fila (`docs: document scenes and labels as entities`) · `make dev-test DC_DEV=false DC_TEST=false` se detuvo en el error preexistente de Pyright `crate/llm/prompts/error_triage.py:213`. `ruff check app/crate app/tests` reportó 3.953 hallazgos con Ruff 0.17.6 frente a 3.984 en `bab20babe`. `ruff check --select E4,E7,E9,F app/crate app/tests` pasó y `ruff format --check app/crate app/tests` señaló los mismos dos AGENTS.md que en la base. Pytest separado con la selección del Makefile, ocho grupos locales reanudados y repeticiones con dependencias locales y el binario Rust incluido · 18.713 passed, 77 skipped, 0 fallos pendientes de 18.790 casos. `npm run --workspace=app/ui test -- --maxWorkers=4` · 2.838 passed. `npm run --workspace=app/listen test -- --maxWorkers=4` · 4.560 passed, 4 skipped. Typecheck y lint de Admin, showcase, `go test -p 2 ./...` y `go vet -p 2 ./...` pasaron. El importador registró 163 escenas, 23 sellos y 88 referencias de género. Playwright verificó la ficha del artista sembrado y la fusión en Genres que conservó el alias y la pertenencia. Rust y builds completos de `make dev-test` quedaron sin ejecutar por su parada en Pyright. El informe local `/tmp/crate-entities-t14-verification.md` enumera las pruebas fallidas inicialmente y las omitidas.
