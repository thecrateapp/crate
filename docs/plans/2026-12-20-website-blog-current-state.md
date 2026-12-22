# Plan de actualización del website y el blog de Crate

**Fecha:** 20 de diciembre de 2026  
**Estado:** planificación; no autoriza por sí solo un despliegue.  
**Sustituye a:** `docs/plans/2026-12-08-website-blog-current-state.md`, que se conserva como histórico.  
**Objetivo:** que el sitio describa las capacidades, requisitos y límites actuales de Crate y que el blog explique los problemas de ingeniería que aún faltan.

**Base de la auditoría:** `origin/main` a 20 de diciembre (554 commits sobre `ba390c466`) y notas de release hasta v3.8.6. Producción corre `4f890a5` (v3.8.6-221), 25 commits por detrás de `main`, con `COMPOSE_PROFILES=brain`, `CRATE_BRAIN_URL` definido y `CRATE_CAST_CUSTOM_RECEIVER_ENABLED=false`. Los 25 commits pendientes de desplegar no se han revisado para ver si tocan la web.

**Decisiones de Diego vigentes:**

- **Decks se marca como beta.** En Developers ya figura como `Public beta` (#498). Hay que mantener ese estado en todas las menciones.
- Crate Brain está desplegado y funcionando.
- El receptor propio de Google Cast está terminado pero sin probar, y sigue apagado en producción.
- Federation: la última indicación de Diego (8 de diciembre) es que no está terminada. Se mantiene como estado por defecto hasta que él decida otra cosa (ver "Decisiones abiertas").

## Estado de ejecución (22 de diciembre)

Hecho en la rama `feat/website-current-state`, con pruebas Vitest y Playwright:

- Ítem 1: Decks aparece como beta en Listen (Smart Mix y For DJs) y en Developers, con enlace a sus releases.
- Ítem 2: Federation pasa a Working on y a "In development" en Listen y en la portada (opción (a) de las decisiones abiertas).
- Ítem 3: iOS pasa a app nativa con SideStore en Listen, y Smart Mix en iOS deja de figurar como planeado.
- Ítem 4: Android Auto figura como preview en Apps y en Listen.
- Ítem 5: Cast distingue el receptor predeterminado de Google, cuyas reproducciones cuenta Android, del receptor propio, aún sin probar en un dispositivo.
- Ítem 7: Admin describe facets, scenes y labels y los facets de catálogo de Brain; Listen describe las páginas de género, scene y label, y Your map.
- Ítem 8: Admin tiene Backups y Recovery kit, con el alcance limitado a PostgreSQL.
- Ítem 9, solo la cifra: el número de comprobaciones de Health sale de `HEALTH_CHECKS` (19), no de un número escrito a mano.

Pendiente: el resto del ítem 9 (dashboard y estado sin señal), el ítem 6 (privacidad y soporte tras #495), el ítem 10, la fase 0 de Brain y el blog entero (ítems 11 a 17).

## Qué cambió respecto al plan del 8 de diciembre

| Tema | Estado a 20 de diciembre |
| --- | --- |
| Decks | Tarjeta `Public beta` en Developers con enlace a releases. Queda revisar el resto de menciones. |
| iOS | SideStore ya está en `/apps` y en el home (#496, #498). Desde 3.8.6 la app tiene motor nativo. Sigue desfasado el texto de Listen que ofrece la PWA como vía principal en iPhone. |
| Brain | El repositorio `thecrateapp/crate-brain` es público. Forma parte del stack desde 3.8.4 como perfil opcional. |
| Facets | Scenes y labels son entidades gestionables (3.8.4), hay facetas de catálogo con revisión, inferencia solo desde catálogo (3.8.5) y páginas de facetas, mapa y escucha en Listen (#520, #522, #525). |
| Privacidad y soporte | Páginas publicadas (#494). #495 (borrado de cuenta) estaba abierta el 6 de diciembre. |
| Actualizadores | Android y escritorio se actualizan desde la app (3.8.3). |
| Cast | 3.8.2 cuenta en Android las reproducciones del receptor predeterminado de Google. iOS y web no las reportan. |
| Blog | Los dos borradores siguen en `draft: true`. El de facetas figura con fecha 2026-12-08, ya pasada, y el de Brain con 2026-12-22. |
| Federation | #511 integró la rama el 16 de diciembre y #524 corrigió el emparejamiento. Listen ya la presenta como función. |

## Alcance y reglas editoriales

- El sitio está en `app/web`, usa Astro y contenido en inglés. Seguir sus convenciones visuales y de contenido; no rediseñar la identidad.
- Las páginas de producto explican beneficios, requisitos, disponibilidad y límites; los artículos cuentan problemas y decisiones de ingeniería con código y evidencia.
- Diferenciar implementado, disponible para usuarios, beta, preview, en desarrollo y pendiente de pruebas. No convertir la presencia de código en prueba de despliegue, registro o validación en dispositivos.
- **Decks es beta**, no producto final ni "en desarrollo". Jams sigue en desarrollo.
- El receptor propio de Cast está implementado y pendiente de pruebas. No atribuirle el funcionamiento ni la disponibilidad del receptor predeterminado de Google.
- Los backups gestionados por Admin cubren PostgreSQL, no los archivos de música, `.env` ni los secretos. El kit de recuperación no sustituye todas las copias ni todas las credenciales.
- El artículo de Brain describe el sistema real y público; no inventar cifras ni el grado de integración con Crate.
- Mantener los borradores como tales hasta que pasen revisión editorial y técnica. La publicación y el despliegue requieren la decisión y el proceso de release correspondientes.
- No mostrar marcas de servicios de streaming en material de Crate.
- Sin emojis en el texto de la interfaz.

## Decisiones abiertas

1. **Federation.** Opciones: (a) "In development" en Working on y corregir Listen, que hoy la vende como función con emparejamiento y relay; (b) "disponible" con sus límites. Hasta que Diego elija, este plan aplica (a), por ser su última indicación explícita.
2. **Fecha del borrador de Brain.** Está programado para el 22 de diciembre. El plan no lo mueve ni lo publica sin su visto bueno; tiene que acabar la fase 0 y la reescritura antes de esa fecha.
3. **Privacidad y soporte tras #495.** Reescribir esas páginas solo cuando #495 esté desplegado. Confirmar si ya lo está.

## Fuentes y archivos

| Área | Archivos y fuentes principales | Responsabilidad |
| --- | --- | --- |
| Inicio y apps | `app/web/src/pages/index.astro`, `app/web/src/content/apps/en.ts`, `app/web/src/lib/downloads`, `app/web/e2e/apps.spec.ts` | Mensajes y enlaces por plataforma |
| Listen | `app/web/src/content/listen/en.ts`, `app/web/src/pages/listen.astro`, `app/web/src/components/listen/` | Funciones de escucha, dispositivos, Cast y Federation |
| Admin | `app/web/src/content/admin/en.ts`, `app/web/src/content/admin/viz.ts`, `app/web/src/pages/admin.astro` | Facets, entidades, backups, dashboard y Health |
| Developers | `app/web/src/content/developers/en.ts`, `app/web/src/components/developers/Roadmap.astro` | Estado y enlaces del roadmap; Decks beta, Jams |
| Decks | `app/decks`, `https://decks.cratemusic.app/releases` | Estado beta y enlaces |
| Blog | `app/web/src/content/blog/`, `app/web/src/data/blog-calendar.ts`, `app/web/src/data/engineering-timeline.ts`, `docs/technical/engineering-blog.md` | Artículos, calendario y cronología |
| Evidencia | `docs/releases/v3.4.0.md`, `v3.7.0.md`, `v3.8.0.md` a `v3.8.6.md`, `docs/technical/android-auto.md`, `docs/technical/admin-backups.md`, `docs/technical/ios-release-and-cast.md` | Comportamiento, requisitos y límites |

Los archivos concretos de portada, visualizaciones o pruebas se confirman al iniciar cada tarea; no crear un sistema paralelo de contenido si ya existe uno. Antes de editar, leer las instrucciones de ámbito aplicables (`app/web` y `app/decks` no son workspaces de npm: usar `npm ci --prefix app/<name>`) y comprobar el estado del worktree. Trabajar en un worktree propio sobre `main` actualizado, no en el checkout principal.

## Fase 0 · Matriz de realidad

**Entrega:** inventario revisable dentro de la implementación, antes de redactar copys definitivos.

- [ ] Registrar para cada capacidad: producto, plataformas, versión mínima de servidor y app cuando aplique, flags, estado, límites, fuente y páginas o artículos afectados.
- [ ] Revisar si los 25 commits entre producción (`4f890a5`) y `main` cambian algo relevante para la web, para decidir el orden de despliegue.
- [ ] Contrastar releases, implementación, documentación y estado real del despliegue. Diferenciar evidencia local de despliegue confirmado.
- [ ] Brain: leer el repositorio público y registrar fuentes y licencias de datos, construcción del catálogo, API, actualización, escala medida, perfil de Compose y relación efectiva con Crate (catalog facets, revisión, supresiones). Anotar qué métricas tienen evidencia.
- [ ] Cast: confirmar qué receptor usa cada cliente, el registro (Dev y producción) y que el flag sigue apagado. Anotar las pruebas pendientes; Diego no dispone de dispositivo Cast.
- [ ] Health: contar el registro real de comprobaciones y comparar con "17 checks" en `admin/en.ts`.
- [ ] Android Auto: versiones necesarias, instalación y límites en `docs/technical/android-auto.md`.
- [ ] iOS: requisitos y límites tras 3.8.6 (iOS 16.4+, caducidad a 7 días con Apple ID gratuito, `CRATE_IOS_BEATMATCH_ENABLED` apagado por defecto).
- [ ] Decks: versión beta publicada y qué páginas la mencionan.

**Aceptación:** cada afirmación nueva tiene una fuente identificable; los puntos no confirmados quedan fuera de los copys definitivos o expresados como pendientes.

## Fase 1 · Website: estado y plataformas

### 1. Decks beta y Working on

**Archivos:** `Roadmap.astro`, contenido de Developers, portada, Listen, Apps y pruebas de contenido.

- [ ] Verificar que toda mención pública de Decks diga **beta** y enlace a `decks.cratemusic.app` o a su página de releases. Corregir las que lo presenten como "en desarrollo" o como producto estable.
- [ ] Confirmar que el recuento y el texto de Working on salen del mismo conjunto de datos que las tarjetas.
- [ ] Mantener Jams como "In development" en Listen y en el roadmap.
- [ ] Añadir o ajustar una prueba que fije Decks en `beta` y Jams en `in-development`.

**Aceptación:** Decks aparece como beta en todas las páginas, sin contradicciones.

### 2. Federation

**Depende de la decisión abierta 1.** Con la opción por defecto (a):

- [ ] Añadir **Federation — In development** a Working on, junto a Jams y Decks; actualizar recuento y texto desde el mismo conjunto de datos.
- [ ] Reescribir "Together" en Listen para que no la presente como terminada, o retirar solo las frases que lo prometan.
- [ ] Enlazar a la documentación técnica, que ya existe en Developers (Federation protocol).
- [ ] **No escribir, programar ni añadir al calendario un artículo nuevo de federación.** El artículo existente `letting-another-crate-into-the-catalogue` queda como relato histórico.

Con la opción (b), sustituir el primer punto por una descripción de disponibilidad, requisitos y límites, sin tocar el calendario.

**Aceptación:** ninguna mención editada contradice el estado decidido.

### 3. iOS y matriz de dispositivos

**Archivos:** portada, Listen (`Everywhere`, Smart Mix por plataforma), Apps y pruebas.

- [ ] Sustituir "Listen installs as a PWA, including on iPhone from Safari" por la app nativa vía SideStore, con la PWA como alternativa, enlazando a `/apps` para requisitos y renovación.
- [ ] Reflejar 3.8.6: motor nativo, crossfades y Smart Mix, ecualizador, caché y descargas en segundo plano. Beatmatch y bass handoff dependen de `CRATE_IOS_BEATMATCH_ENABLED`; no prometerlos sin esa condición.
- [ ] Comparar el texto por plataforma (Android, iOS, escritorio, web) con las capacidades verificadas; no extender Smart Mix a plataformas donde no corresponda.
- [ ] Mencionar los actualizadores integrados de Android y escritorio, y que iOS y web no los tienen.
- [ ] Mantener requisitos y advertencias en una fuente coherente; comprobar enlaces de instalación.

**Aceptación:** portada, Listen y Apps no se contradicen y diferencian app nativa y PWA.

### 4. Android Auto

**Archivos:** Listen, Apps y sus pruebas; `docs/technical/android-auto.md`.

- [ ] Añadir Android Auto en Listen y Apps, con enlace visible entre ellas y a una guía accesible.
- [ ] Explicar navegación por biblioteca, búsqueda y voz, reproducción, continuidad de radios y mixes e historial, según la versión verificada.
- [ ] Identificarlo como **preview**, con versiones necesarias, instalación del APK y activación de Unknown sources en Android Auto mientras siga siendo necesaria.
- [ ] Mencionar límites verificados, como la ausencia de pestaña Downloads, y distinguir pruebas con Desktop Head Unit de pruebas en un coche real.
- [ ] Pruebas que comprueben estado, instrucciones y enlaces; revisar móvil.

**Aceptación:** se sabe qué se obtiene, cómo empezar y qué límites hay, sin deducir que está en Play Store ni probado en todos los vehículos.

### 5. Google Cast

**Archivos:** sección Cast de Listen, Apps si corresponde y `giving-the-cast-receiver-the-queue.md`.

- [ ] Diferenciar la transmisión con el receptor predeterminado de Google, que está disponible, del receptor propio de Crate.
- [ ] Reflejar 3.8.2: en Android se cuentan las reproducciones del receptor predeterminado, con dispositivo `cast`; iOS y web no las reportan.
- [ ] Describir el receptor propio como **implementado, pendiente de pruebas** solo donde ayude a entender el estado.
- [ ] Revisar el artículo existente para separar relato histórico, estado comprobado y pruebas pendientes. No inventar resultados.
- [ ] Prueba de contenido que impida presentarlo como disponible o validado antes de habilitarlo.

**Aceptación:** la capacidad Cast disponible conserva su descripción correcta y el estado del receptor propio es inequívoco.

### 6. Privacidad y soporte

- [ ] Comprobar el estado de #495. Si está desplegado, reescribir `privacy.md` y `support.md` según el borrado de cuenta y los controles de privacidad.
- [ ] Si no lo está, dejarlo anotado como dependencia y no tocar esas páginas.

## Fase 2 · Website: gestión, descubrimiento y operación

### 7. Facets, scenes, labels y géneros

**Archivos:** contenido de Admin y Listen; `docs/releases/v3.8.0.md`, `v3.8.4.md`, `v3.8.5.md`; pruebas de contenido.

- [ ] En Admin, explicar taxonomía, tags originales y los facets origin, scene, era y label, con un ejemplo de separación de género y época.
- [ ] Describir scenes y labels como entidades gestionables (alias, descripción, país, anclas) con pestañas bajo Genres, y el modo de aplicación `entities.ai_apply_mode` (`review` por defecto).
- [ ] Describir los facets de catálogo desde Brain con revisión, deshacer por lote y supresiones. Aclarar que Brain es opcional y está desactivado por defecto.
- [ ] Presentar la inferencia como propuesta revisada por un curador. "Infer facets" solo lee el catálogo; el modelo solo se llama con "Refine with AI" o "Ask AI".
- [ ] En Listen, reflejar las páginas de facetas, el mapa y la escucha por faceta, además de perfiles de artista, Radio, Paths, playlists inteligentes y mixes de Home.
- [ ] Verificar versiones mínimas de app y servidor; no confundir facets con géneros ni prometer clasificación total.

**Aceptación:** el recorrido desde la curación hasta el descubrimiento se entiende y coincide con las releases verificadas.

### 8. Backups de Admin

**Archivos:** contenido y componentes de Admin; `docs/technical/admin-backups.md`; `docs/releases/v3.4.0.md`.

- [ ] Sección navegable de Backups con destinos locales y externos, políticas y retención, historial, alertas, verificaciones y simulacros de restauración.
- [ ] Kit de recuperación cifrado y necesidad de guardarlo fuera del servidor; enlazar la documentación operativa.
- [ ] Destacar que cubre PostgreSQL y que música, `.env` y secretos requieren copias aparte. El simulacro restaura en una base temporal; Admin no restaura el servidor completo.
- [ ] Contrastar los proveedores disponibles antes de enumerarlos.

**Aceptación:** un operador entiende qué protege Crate, qué debe proteger por separado y cómo verificar una recuperación.

### 9. Dashboard y Health

**Archivos:** contenido y visualizaciones de Admin; `docs/releases/v3.7.0.md`.

- [ ] Actualizar el dashboard con estado de subsistemas, incidencias, antigüedad de señales, estado sin señal y silencios o escaladas, según la implementación actual.
- [ ] Resolver la cifra de comprobaciones de Health ("17 checks" en el contenido) contra el registro real; compartir fuente entre lista y cifra cuando sea práctico, o no duplicar la cifra.
- [ ] Comprobar que los datos de demostración se reconocen como tales y que la ausencia de datos nunca se representa como estado saludable.

**Aceptación:** dashboard y Health describen el sistema actual, con contadores coherentes.

### 10. Otras novedades a reflejar

- [ ] Presets de EQ por álbum (3.8.5), portadas de entidades (#513) y actualizadores integrados (3.8.3), donde encajen en Listen, sin crear secciones nuevas si no hace falta.

## Fase 3 · Blog de ingeniería

**Reglas comunes:** artículos en inglés siguiendo `docs/technical/engineering-blog.md`: problema concreto, implementación, fuentes reales, pruebas, límites y mediciones con su contexto. Revisar `.agents/skills/crate-blog-figures/SKILL.md` antes de añadir o modificar una figura. Respetar calendario, frontmatter, enlaces, RSS y fechas reales.

### 11. Revisar y terminar el borrador de facets

**Archivo:** `app/web/src/content/blog/when-one-tag-carries-a-genre-and-an-era.md` (hoy `draft: true`, fecha 2026-12-08 ya vencida).

- [ ] Contrastar mapeo de tags, preservación del original, revisión humana, alias y uso en Radio, Paths, playlists y Home con el código y las pruebas vigentes.
- [ ] Decidir si incorpora las entidades de scenes y labels y los facets de catálogo, o si se queda en el problema original de género y época y esas piezas pasan a otro artículo.
- [ ] Añadir código, evidencia y límites; no afirmar que los facets se crean automáticamente.
- [ ] Reasignar la fecha de calendario y mantener `draft` hasta su revisión.

**Aceptación:** explica el problema y la solución actual sin atribuir automatización o cobertura inexistentes.

### 12. Reescribir el borrador de Crate Brain

**Archivo:** `app/web/src/content/blog/from-a-model-to-a-catalogue.md` (hoy `draft: true`, calendario 2026-12-22, `drafting`).

- [ ] Basarlo en el repositorio público y en el Brain desplegado, contrastados en la fase 0.
- [ ] Conservar el giro del modelo pequeño al catálogo precalculado y explicar fuentes, ingesta, resolución de identidad, almacenamiento, API, despliegue y límites solo cuando estén respaldados.
- [ ] Indicar qué usa Crate realmente (facets de catálogo con revisión), qué es independiente y qué falta. Atribuir los datos y contextualizar cualquier medición.
- [ ] Actualizar fuentes y calendario; mantener borrador hasta revisión. La fecha del 22 de diciembre depende de la decisión abierta 2.

**Aceptación:** cada dato específico tiene evidencia y no se presume integración no verificada.

### 13. Nuevo artículo: Android Auto sin depender de la WebView

**Archivo propuesto:** `app/web/src/content/blog/android-auto-without-the-webview.md`.

- [ ] Abrir con el problema de navegar y reproducir con la interfaz web suspendida o ausente.
- [ ] Explicar `MediaLibraryService`, acceso limitado de dispositivo, biblioteca y búsqueda, voz, propiedad de la cola, continuidad, restauración del proceso y reporte de reproducciones sin duplicados.
- [ ] Incluir pruebas automatizadas y Desktop Head Unit según evidencia; indicar preview, Unknown sources y límites de las pruebas físicas.
- [ ] Fuentes, metadatos, calendario y figura si ayuda; enlazar `keeping-the-music-playing-on-android` sin repetirlo.

**Aceptación:** cuenta un problema distinto del artículo de Android existente y no exagera el alcance de las pruebas.

### 14. Nuevo artículo: backups que se pueden recuperar

**Archivo propuesto:** `app/web/src/content/blog/testing-a-backup-by-restoring-it.md`.

- [ ] Diseño de dumps, copia y retención por destino, verificación, simulacro sobre base temporal y alertas.
- [ ] Kit cifrado, separación de credenciales, qué ocurre si se pierde el servidor y qué queda fuera de la copia de PostgreSQL.
- [ ] Fundamentar decisiones y fallos en código, tests y documentación; enlazar el artículo de recuperación en despliegues (`deploying-a-version-we-can-identify-and-recover`) sin duplicar su argumento.

**Aceptación:** distingue copia, verificación y restauración de prueba; no promete recuperación integral de la biblioteca de audio.

### 15. Nuevo artículo: estado del sistema sin fingir certeza

**Archivo propuesto:** `app/web/src/content/blog/when-the-dashboard-has-no-signal.md`.

- [ ] Evaluación periódica, señales obsoletas, No signal, falsas alarmas durante despliegues y silencio con escalada, contrastando código y pruebas.
- [ ] Enlazar `observing-a-home-server` y explicar el paso de métricas a diagnóstico sin repetirlo.

**Aceptación:** los límites de la evaluación y sus consecuencias para el operador se entienden con ejemplos verificables.

### 16. Artículo opcional: acelerar emisoras de artista

**Archivo propuesto:** `app/web/src/content/blog/faster-artist-radio-for-the-car.md`.

- [ ] Confirmar evidencia independiente suficiente; si no, integrar el caso en el de Android Auto.
- [ ] Si se escribe, describir la consulta anterior y el índice vectorial por semilla. Citar 1,2 s a 20 ms solo como medición de la consulta y la biblioteca de prueba documentadas, no como latencia universal.

**Aceptación:** cada cifra incluye operación, condiciones y límites.

### 17. Índice, cronología y calendario

- [ ] Revisar el calendario antes de asignar fechas: no sobrescribir entradas ni comprometer publicaciones no revisadas. Los nuevos artículos siguen la política de martes y fechas reales.
- [ ] Incorporar hitos posteriores a noviembre cuando estén sustentados: SideStore, actualizadores, motor nativo de iOS, entidades de scenes y labels, Brain público. Sin presentar trabajo en curso como terminado.
- [ ] Un hito de Decks beta solo si hay evidencia pública (`decks-v1.0.0-beta`, `beta.2`).
- [ ] Enlaces cruzados entre website, documentación y artículos; verificar que los borradores no aparecen como publicados ni en RSS.

**Aceptación:** índice, fechas, estados, cronología y RSS concuerdan con los artículos reales.

## Fase 4 · Verificación y entrega

- [ ] Para cada cambio, añadir o actualizar pruebas Vitest y Playwright de comportamiento y contenido: Decks beta, estado de Federation y Cast, límites de backups, coherencia de Health, rutas de Android Auto e iOS, y exclusión de borradores del RSS.
- [ ] Durante el desarrollo, ejecutar solo las pruebas afectadas: `npm --prefix app/web test -- <archivo>` y `npm --prefix app/web run test:e2e -- <spec>`. Si el puerto del servidor de Playwright está ocupado, usar un puerto propio en lugar de reutilizar el servidor de otra sesión.
- [ ] Al cerrar la fase estable, ejecutar una vez `npm --prefix app/web test`, `npm --prefix app/web run build`, la suite E2E pertinente y `npm --prefix app/web run budget`. Restaurar `app/web/src/data/scale.json` si el prebuild lo reescribe.
- [ ] Revisar visualmente móvil y escritorio, navegación por teclado, enlaces y estados de las páginas modificadas.
- [ ] Revisar exactitud técnica y editorial, fechas, fuentes y enlaces; ninguna afirmación depende de un despliegue no comprobado.
- [ ] Preparar cambios para revisión. PR y merge a `main` (que exige bypass de administrador por las comprobaciones `factory/*` no reportadas) y el despliegue siguen el proceso de release del proyecto y se hacen solo cuando Diego lo pida.

## Orden y dependencias

1. Fase 0, incluida la lectura del repositorio público de Brain, que condiciona la fecha del 22 de diciembre.
2. Decks beta y Federation (con la decisión abierta resuelta), después iOS, Cast y Android Auto. Publicar juntas las páginas relacionadas evita contradicciones.
3. Facets, backups y dashboard.
4. Brain y facets en el blog; después Android Auto, backups y dashboard. No hay artículo nuevo de Federation en este plan.
5. Calendario y cronología cuando las piezas estén revisadas; validación final y entrega.
