# Plan de actualización del website y el blog de Crate

**Fecha:** 8 de diciembre de 2026  
**Estado:** planificación; no autoriza por sí solo un despliegue.  
**Objetivo:** que el sitio describa las capacidades, requisitos y límites actuales de Crate y que el blog explique los problemas de ingeniería que aún faltan.

**Base de la auditoría:** sitio público consultado el 8 de diciembre y checkout `ba390c466`, con notas hasta v3.8.1. El estado desplegado, los flags y los cambios posteriores deben verificarse al ejecutar el plan. Diego confirma que Crate Brain está desplegado y funcionando; que Federation sigue sin terminar; y que el receptor propio de Google Cast está terminado pero aún no se ha probado.

## Alcance y reglas editoriales

- El sitio está en `app/web`, usa Astro y contenido en inglés. Seguir sus convenciones visuales y de contenido; no rediseñar la identidad.
- Las páginas de producto explican beneficios, requisitos, disponibilidad y límites; los artículos cuentan problemas y decisiones de ingeniería con código y evidencia.
- Diferenciar implementado, disponible para usuarios, preview, en desarrollo y pendiente de pruebas. No convertir la presencia de código en prueba de despliegue, registro o validación en dispositivos.
- Federation va a **Developers → Working on** como **In development**. Corregir el resto de menciones para que no parezca acabada. **No escribir, programar ni añadir al calendario un nuevo artículo de federación.**
- El receptor propio de Cast está implementado y pendiente de pruebas. No atribuirle el funcionamiento ni la disponibilidad del receptor predeterminado de Google.
- Los backups gestionados por Admin cubren PostgreSQL, no los archivos de música, `.env` ni los secretos. El kit de recuperación no sustituye todas las copias ni todas las credenciales.
- El artículo de Brain debe describir el sistema real, no el estado anterior del borrador; no inventar cifras ni el grado de integración con Crate.
- Mantener los borradores como tales hasta que pasen revisión editorial y técnica. La publicación y el despliegue requieren la decisión y el proceso de release correspondientes.

## Fuentes y archivos

| Área | Archivos y fuentes principales | Responsabilidad |
| --- | --- | --- |
| Inicio y apps | `app/web/src/pages/index.astro`, `app/web/src/content/apps/en.ts`, componentes de portada, `app/web/e2e/apps.spec.ts` | Mensajes y enlaces por plataforma |
| Listen | `app/web/src/content/listen/en.ts`, `app/web/src/pages/listen.astro`, componentes de `app/web/src/components/listen/` | Funciones de escucha, dispositivos, Cast y Federation |
| Admin | `app/web/src/content/admin/en.ts`, `app/web/src/pages/admin.astro`, `app/web/src/content/admin/en.test.ts` | Facets, backups, dashboard y Health |
| Developers | `app/web/src/content/developers/en.ts`, `app/web/src/components/developers/Roadmap.astro`, `app/web/src/content/developers/en.test.ts` | Estado y enlaces del roadmap |
| Blog | `app/web/src/content/blog/`, `app/web/src/data/blog-calendar.ts`, `app/web/src/data/engineering-timeline.ts`, `docs/technical/engineering-blog.md` | Artículos, calendario y cronología |
| Evidencia | `docs/releases/v3.4.0.md`, `docs/releases/v3.7.0.md`, `docs/releases/v3.8.0.md`, `docs/technical/android-auto.md`, `docs/technical/admin-backups.md` | Comportamiento, requisitos y límites; verificar versiones posteriores |

Los archivos concretos de portada, visualizaciones o pruebas se confirman al iniciar cada tarea; no crear un sistema paralelo de contenido si ya existe uno. Antes de editar, leer las instrucciones de ámbito aplicables y comprobar el estado del worktree.

## Fase 0 · Matriz de realidad

**Entrega:** inventario revisable dentro de la implementación, antes de redactar copys definitivos.

- [ ] Registrar para cada capacidad: producto, plataformas, versión mínima de servidor y app cuando aplique, flags, estado, límites, fuente y páginas/artículos afectados.
- [ ] Contrastar las releases disponibles, implementación, documentación y, cuando sea necesario, estado real del despliegue. Diferenciar explícitamente evidencia local de despliegue confirmado.
- [ ] Investigar el repositorio y despliegue de Brain: fuentes y licencias de datos, construcción del catálogo, API, actualización, escala medida y relación efectiva con Crate. Registrar qué información es pública y qué métricas tienen evidencia.
- [ ] Confirmar el estado del receptor Cast, su registro y configuración, y qué receptor usa cada cliente. Anotar las pruebas pendientes sin hacer pasar su implementación por una integración validada.
- [ ] Verificar el inventario real de comprobaciones de Health, el estado del dashboard y los requisitos de instalación de Android Auto e iOS.

**Aceptación:** cada afirmación nueva tiene una fuente identificable; los puntos aún no confirmados quedan fuera de los copys definitivos o expresados como pendientes. No se bloquea el trabajo independiente de Brain.

## Fase 1 · Website: correcciones de estado y plataformas

### 1. Federation en Developers

**Archivos:** contenido y componente de Developers; menciones de Federation en Listen y otras páginas localizadas por búsqueda; pruebas de contenido y navegación.

- [ ] Añadir **Federation — In development** a Working on, junto a Jams y Decks; actualizar recuento y texto introductorio desde el mismo conjunto de datos cuando sea posible.
- [ ] Explicar brevemente el objetivo de conectar bibliotecas de servidores y que el trabajo aún no está acabado. Enlazar a documentación técnica si corresponde.
- [ ] Revisar el apartado existente de Listen y los demás mensajes públicos, incluida la portada, para identificar su estado sin prometer que el sistema completo está terminado.
- [ ] Comprobar que la página y la navegación funcionan en móvil y escritorio y que el estado es coherente en todas las menciones editadas.

**Aceptación:** aparece en Working on como In development; ninguna mención editada afirma que Federation está terminada. No se crea ni programa artículo nuevo de Federation.

### 2. Android Auto

**Archivos:** Listen, Apps y sus pruebas; guía técnica existente `docs/technical/android-auto.md`.

- [ ] Añadir Android Auto en Listen y la página Apps, con enlace visible entre ellas y a una guía accesible.
- [ ] Explicar la navegación por biblioteca, búsqueda y voz, reproducción, continuidad de radios/mixes e historial conforme a la versión verificada.
- [ ] Identificarlo como **preview**, indicar versiones necesarias y explicar la instalación del APK y la activación de Unknown sources en Android Auto mientras siga siendo necesaria.
- [ ] Mencionar límites relevantes verificados, como ausencia de pestaña Downloads, y distinguir las pruebas con Desktop Head Unit de pruebas en un coche real.
- [ ] Añadir pruebas que comprueben presencia del estado, instrucciones y enlaces; comprobar los recorridos y legibilidad en móvil.

**Aceptación:** alguien puede saber qué obtiene, cómo empezar y cuáles son las limitaciones sin deducir que está en Play Store o que se han probado todos los vehículos.

### 3. iOS y matriz de dispositivos

**Archivos:** portada, Listen, Apps y pruebas correspondientes.

- [ ] Corregir portada y Listen para mostrar la app iOS mediante SideStore y la opción PWA, enlazando a Apps para requisitos y renovación.
- [ ] Comparar el texto por plataforma para Android, iOS, desktop y web con las capacidades verificadas; no extender Smart Mix ni otras funciones a plataformas donde no correspondan.
- [ ] Mantener requisitos, distribución y advertencias en una fuente coherente; comprobar que los enlaces de instalación funcionan.

**Aceptación:** portada, Listen y Apps no se contradicen y diferencian app nativa y PWA.

### 4. Google Cast

**Archivos:** sección Cast de Listen, contenido de Apps si corresponde y artículo `giving-the-cast-receiver-the-queue.md`.

- [ ] Revisar la descripción de Cast existente y diferenciar transmisión con el receptor actualmente utilizado del receptor propio de Crate.
- [ ] Describir el receptor propio como **implementado, pendiente de pruebas** únicamente donde ayude a entender el estado; no anunciarlo como disponible ni validado.
- [ ] Revisar el artículo existente para que distinga relato histórico, estado actual comprobado y pruebas aún pendientes. No inventar resultados de dispositivos o registro.
- [ ] Comprobar con pruebas de contenido que no aparece como validado ni disponible antes de completar las pruebas y habilitación necesarias.

**Aceptación:** la capacidad Cast ya disponible conserva su descripción correcta y el estado del receptor propio es inequívoco.

## Fase 2 · Website: gestión, descubrimiento y operación

### 5. Facets y géneros

**Archivos:** contenido de Admin y Listen; `docs/releases/v3.8.0.md`; pruebas de contenido.

- [ ] En Admin, explicar taxonomía, tags originales y los facets origin, scene, era y label con un ejemplo de separación de género y época.
- [ ] Mostrar la inferencia como propuesta revisada por un curador; los valores no se crean automáticamente al actualizar.
- [ ] En Listen, incorporar su uso en perfiles de artista, Radio, Paths, playlists inteligentes y mixes de Home en las superficies correspondientes.
- [ ] Verificar la necesidad de actualizar las apps y comprobar que el texto no confunde facets con géneros ni promete clasificación total.

**Aceptación:** el recorrido desde la curación hasta el descubrimiento se entiende y se corresponde con la release verificada.

### 6. Backups de Admin

**Archivos:** contenido y componentes de Admin; `docs/technical/admin-backups.md`; `docs/releases/v3.4.0.md`; pruebas de contenido.

- [ ] Añadir una sección navegable de Backups con destinos locales y externos, políticas y retención, historial, alertas, verificaciones y simulacros de restauración.
- [ ] Explicar el kit de recuperación cifrado y la necesidad de guardarlo fuera del servidor; enlazar la documentación operativa.
- [ ] Destacar que el backup cubre PostgreSQL y que música, `.env` y secretos requieren copias separadas. Aclarar que un simulacro restaura en una base temporal, no que Admin restaure automáticamente el servidor completo.
- [ ] Contrastar los proveedores disponibles antes de enumerarlos y comprobar los enlaces y el texto en móvil.

**Aceptación:** un operador entiende qué protege Crate, qué debe proteger por separado y cómo verificar una recuperación.

### 7. Dashboard y Health

**Archivos:** contenido y visualizaciones de Admin; `docs/releases/v3.7.0.md`; pruebas de Admin.

- [ ] Actualizar la descripción del dashboard con estado de subsistemas, incidencias, antigüedad de señales, estado sin señal y silencios/escaladas, según la implementación actual.
- [ ] Resolver la contradicción de 17 frente a 19 comprobaciones de Health contrastando el registro real. Cuando sea práctico, compartir la misma fuente para la lista y la cifra; si no, evitar una cifra que se duplique sin control.
- [ ] Comprobar que datos sintéticos y cifras de demostración se reconocen como tales y que ninguna ausencia de datos se representa como estado saludable.

**Aceptación:** dashboard y Health describen el sistema actual, con contadores coherentes y sin confundir ejemplos con telemetría real.

## Fase 3 · Blog de ingeniería

**Reglas comunes:** artículos en inglés siguiendo `docs/technical/engineering-blog.md`: problema concreto, implementación, fuentes reales, pruebas, límites y resultados medidos con su contexto. Revisar la guía de figuras del proyecto antes de añadir o modificar una figura. Respetar calendario, frontmatter, enlaces, RSS y fechas reales de publicación.

### 8. Revisar y terminar el borrador de facets

**Archivo:** `app/web/src/content/blog/when-one-tag-carries-a-genre-and-an-era.md`.

- [ ] Contrastar mapeo de tags, preservación del original, revisión humana, alias y uso en Radio, Paths, playlists y Home con el código y pruebas vigentes.
- [ ] Añadir código, evidencia y límites donde aporten al relato; revisar que el texto no afirme que se crean facets automáticamente.
- [ ] Ajustar fuentes, figura si procede, calendario y estado editorial. Mantener `draft` hasta su revisión.

**Aceptación:** el artículo explica el problema y la solución actual sin atribuir automatización o cobertura inexistentes.

### 9. Reescribir el borrador de Crate Brain

**Archivo:** `app/web/src/content/blog/from-a-model-to-a-catalogue.md`.

- [ ] Sustituir la afirmación obsoleta de que el catálogo no existe por un relato basado en el Brain desplegado, contrastado en la fase 0.
- [ ] Conservar el cambio de enfoque desde el modelo pequeño al catálogo precalculado y explicar fuentes, ingesta, resolución de identidad, almacenamiento, API, despliegue y límites solo cuando estén respaldados.
- [ ] Indicar qué usa Crate realmente, qué es independiente y qué sigue pendiente; atribuir datos y contextualizar cualquier medición.
- [ ] Actualizar fuentes, fecha y calendario según la política del blog; mantener borrador hasta revisión.

**Aceptación:** ya no contradice el estado operativo confirmado por Diego; cada dato específico tiene evidencia y no se presume integración no verificada.

### 10. Nuevo artículo: Android Auto sin depender de la WebView

**Archivo propuesto:** `app/web/src/content/blog/android-auto-without-the-webview.md`.

- [ ] Abrir con el problema de navegar y reproducir con la interfaz web suspendida o ausente.
- [ ] Explicar MediaLibraryService, acceso limitado de dispositivo, biblioteca y búsqueda, voz, propiedad de la cola, continuidad, restauración del proceso y reporte de reproducciones sin duplicados.
- [ ] Incluir pruebas automatizadas y Desktop Head Unit según evidencia; indicar preview, requisito de Unknown sources y límites de las pruebas físicas.
- [ ] Añadir fuentes, metadatos, calendario y figura si ayuda, y enlazar el artículo existente de Android sin repetirlo.

**Aceptación:** cuenta un problema distinto del artículo Android existente y no exagera el alcance de las pruebas.

### 11. Nuevo artículo: backups que se pueden recuperar

**Archivo propuesto:** `app/web/src/content/blog/testing-a-backup-by-restoring-it.md`.

- [ ] Contar el diseño de dumps, copia y retención por destino, verificación, simulacro sobre base temporal y alertas.
- [ ] Explicar el kit cifrado, separación de credenciales, qué ocurre si se pierde el servidor y qué elementos quedan fuera de la copia de PostgreSQL.
- [ ] Fundamentar decisiones y fallos en código, tests y documentación; enlazar el artículo de recuperación en despliegues sin duplicar su argumento.

**Aceptación:** distingue una copia existente, una verificación y una restauración de prueba; no promete recuperación integral de la biblioteca de audio.

### 12. Nuevo artículo: estado del sistema sin fingir certeza

**Archivo propuesto:** `app/web/src/content/blog/when-the-dashboard-has-no-signal.md`.

- [ ] Explicar evaluación periódica, señales obsoletas, No signal, falsas alarmas durante despliegues y silencio con escalada, contrastando código y pruebas.
- [ ] Enlazar el artículo existente de observabilidad y explicar el paso de métricas a diagnóstico, evitando repetirlo.

**Aceptación:** los límites de la evaluación y sus consecuencias para el operador se entienden con ejemplos verificables.

### 13. Artículo opcional: acelerar emisoras de artista

**Archivo propuesto:** `app/web/src/content/blog/faster-artist-radio-for-the-car.md`.

- [ ] Confirmar que existe suficiente evidencia independiente para justificar una pieza propia; si no, integrar el caso en Android Auto y no crear un artículo superficial.
- [ ] Si se escribe, describir la consulta anterior y el índice vectorial por semilla. Citar 1,2 s → 20 ms solo como medición de la consulta y biblioteca de prueba documentadas, no como latencia universal.

**Aceptación:** cada cifra incluye operación, condiciones y límites; no se confunde tiempo de consulta con tiempo total de inicio.

### 14. Índice, cronología y calendario

- [ ] Revisar el calendario existente antes de asignar fechas: no sobrescribir entradas ni comprometer publicaciones no revisadas. Los nuevos artículos siguen la política de martes y fechas reales.
- [ ] Incorporar hitos posteriores a noviembre cuando estén sustentados, sin presentar trabajo en curso como terminado y sin añadir un artículo nuevo de Federation.
- [ ] Actualizar enlaces cruzados entre website, documentación y artículos publicados; verificar que borradores no aparecen como publicados ni en RSS.

**Aceptación:** índice, fechas, estados, cronología y RSS concuerdan con los artículos reales.

## Fase 4 · Verificación y entrega

- [ ] Para cada cambio, añadir o actualizar pruebas Vitest/Playwright de comportamiento y contenido: estados de Federation y Cast, límites de backups, coherencia de Health, rutas de Android Auto y iOS, y exclusión de borradores del RSS.
- [ ] Ejecutar durante desarrollo las pruebas afectadas. Comandos base: `npm --prefix app/web test -- <archivo>` y `npm --prefix app/web run test:e2e -- <spec>`; verificar la configuración local de Playwright antes de ejecutarlos.
- [ ] Al terminar la fase estable, ejecutar una vez `npm --prefix app/web test`, `npm --prefix app/web run build`, la suite E2E pertinente y `npm --prefix app/web run budget`; revisar fallos y justificar cualquier limitación.
- [ ] Revisar visualmente móvil y escritorio, navegación por teclado, enlaces y estados de contenido de las páginas modificadas; contrastar que los ejemplos no parezcan datos reales.
- [ ] Revisar exactitud técnica y editorial, fechas, fuentes y enlaces; verificar que ninguna afirmación depende de un despliegue no comprobado.
- [ ] Preparar cambios para revisión. Publicación de artículos y despliegue siguen el proceso de release del proyecto y se realizan solo cuando correspondan.

## Orden y dependencias

1. Fase 0 en paralelo lógico con el trabajo que no dependa de Brain: fijar evidencia, versión y flags.
2. Corregir Federation, dispositivos y Cast; después facets, backups y dashboard. Cada tarea puede revisarse por separado, pero publicar páginas relacionadas juntas evita contradicciones.
3. Terminar facets y Brain; escribir Android Auto, backups y dashboard; decidir si radio rápida merece pieza propia. No hay artículo nuevo de Federation en este plan.
4. Ajustar calendario y cronología cuando las piezas estén revisadas; hacer la validación final y preparar la entrega.
