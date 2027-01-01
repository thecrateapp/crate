# Discografía completa de un artista por Soulseek

Fecha: 2026-12-30. Estado: aprobado por Diego el 2026-12-30.

## Intención

Poder descargar la discografía de un artista sin ir disco a disco: Crate localiza
los discos del artista, encuentra para cada uno una carpeta en Soulseek que cumpla
una calidad mínima y descarga todo repartiendo entre varios peers.

El objetivo de fondo es que Soulseek sea una fuente de adquisición masiva fiable,
hasta el punto de poder prescindir de Tidal. Tidal se queda tal cual: no se quita ni
se toca en este trabajo. La cuenta de Tidal que usa Crate está bloqueada por abuso
desde el 2026-12-30, y ahora mismo la búsqueda de artistas de Acquisition (que sale
de Tidal) no devuelve nada.

## Objetivos

- Desde Acquisition: buscar un artista y tener la acción «Descargar artista completo
  (Soulseek)», aunque Tidal no esté disponible.
- Desde la página del artista en el admin: la misma acción, «Buscar discografía en
  Soulseek».
- La lista de discos sale de MusicBrainz y marca los que ya están en la biblioteca.
- Para cada disco que falta, Crate busca en Soulseek y elige la mejor carpeta que
  cumpla la calidad mínima configurada y tenga el número de pistas esperado.
- Diego revisa la lista (encontrado, dudoso, no encontrado), desmarca lo que no
  quiera y lanza la descarga.
- Cada disco se descarga con los mecanismos que ya existen (`soulseek_download`), con
  un límite de descargas simultáneas. Si un peer falla, se prueba el siguiente
  candidato del mismo disco antes de recurrir a la búsqueda pista a pista.

## No objetivos

- Quitar Tidal o cambiar su flujo.
- Descargas totalmente automáticas sin revisión (puede venir después; el diseño no
  lo impide).
- Discografías de varios artistas a la vez, o seguir a un artista para descargar sus
  lanzamientos nuevos automáticamente.
- Cambiar cómo se importa, etiqueta o analiza un disco una vez descargado.
- Listen: esto es solo para el admin.

## Antiobjetivos

- Que lo descargado sea de otro artista con el mismo nombre, un recopilatorio o un
  disco incompleto y se importe sin aviso.
- Saturar Soulseek o MusicBrainz y acabar bloqueados, como ha pasado con Tidal.
- Que un lote grande vuelva a llenar las colas y bloquee las descargas manuales.

## Cómo funciona hoy (lo que se reutiliza)

- `crate/soulseek.py`: cliente de slskd. `start_search` / `get_search_results`
  agrupan los ficheros de cada peer por carpeta (`_group_files_by_album`), filtran por
  la calidad del ajuste `soulseek_quality` (`flac`, `flac_320`, `any`) y
  `soulseek_min_bitrate`, y ordenan por calidad (`_quality_score`) y velocidad.
- `soulseek_download` (`worker_handlers/acquisition.py`, `_handle_soulseek_download`):
  descarga una carpeta de un peer, espera a que termine, reintenta pista a pista con
  otros peers (`find_alternate`, `_search_alternate_peers`) e importa. Los parámetros
  se construyen con `build_soulseek_download_params` (`acquisition_tasks.py`).
- Semáforo de descargas en Redis (`actors.py`): como mucho 1 o 2 descargas a la vez
  según la RAM del servidor.
- MusicBrainz: `musicbrainz_ext.get_artist_releases(mbid)` ya pagina los release
  groups de un artista con tipo y tipos secundarios, y los guarda en caché.
  `missing.py` compara discografía y biblioteca (`compare_missing_albums`). Desde el
  hotfix #541, todas las llamadas comparten el límite de 1 petición por segundo y
  fallan al momento (`MusicBrainzUnavailable`) cuando MusicBrainz está saturado.
- Acquisition (`app/ui/src/pages/Download.tsx`): pestañas Tidal y Soulseek; los
  artistas y su navegador de discografía (`TidalArtistBrowser`) vienen de Tidal.

## Enfoques considerados

1. **MusicBrainz como fuente de la discografía (elegido).** Se busca el artista en
   MusicBrainz, se listan sus release groups y se cruza con la biblioteca. Funciona
   para cualquier artista y no depende de Tidal. Coste: 1 petición por segundo y
   MusicBrainz a veces saturado; se compensa con caché y aplazando cuando no
   responde.
2. Tidal cuando hay sesión y MusicBrainz si no. Se descartó: dos caminos que
   mantener y Tidal no está disponible.
3. Solo Soulseek, agrupando las carpetas que salen al buscar el nombre. Se descartó:
   no hay una lista real de discos y mezcla recopilatorios y homónimos.

Diego eligió el 1.

## Diseño

### Flujo

1. **Elegir artista.**
   - Acquisition: la búsqueda gana una sección de artistas de MusicBrainz (nombre,
     desambiguación, país, años de actividad) independiente de Tidal. Si Tidal
     responde, su pestaña sigue igual.
   - Página del artista: se usa el MBID que ya tiene el artista en la biblioteca; si
     no tiene, se busca por nombre y se pide confirmar el candidato. Al confirmarlo,
     el MBID se guarda en el artista solo si no tenía ninguno (decisión propia), para
     no tener que confirmarlo cada vez; un MBID existente nunca se sobrescribe.
2. **Discografía.** Crate lista los release groups del artista. Por defecto marca
   álbumes y EPs; recopilatorios, directos, singles y demás tipos secundarios
   aparecen con casilla desmarcada. Los que ya están en la biblioteca salen marcados
   como «ya lo tienes» y no se buscan, salvo que se elija «buscar mejor calidad».
   En ese caso solo se propone un candidato si es estrictamente mejor que lo que hay
   (MP3 → FLAC, FLAC 16 bits → FLAC 24 bits), y la descarga reutiliza
   `upgrade_album_id`, que deja el disco actual en cuarentena (reversible) antes de
   reemplazarlo (decisión propia).
3. **Búsqueda en Soulseek.** Un trabajo en segundo plano busca cada disco marcado,
   de uno en uno y con pausa entre búsquedas, y guarda los candidatos. El progreso se
   ve en vivo.
4. **Revisión.** Lista por disco con su estado:
   - Encontrado: carpeta que cumple calidad mínima y número de pistas.
   - Dudoso: cumple calidad pero el número de pistas o el nombre no cuadran del
     todo; se ve el candidato y se puede aceptar.
   - No encontrado.

   Se puede desmarcar discos o cambiar de candidato.
5. **Descarga.** «Descargar N discos» crea un `soulseek_download` por disco con la
   lista ordenada de candidatos. Las descargas respetan el semáforo existente.

### Emparejar un disco con una carpeta de Soulseek

- Consulta: `"<artista> <título>"` normalizado (sin paréntesis de edición, sin
  caracteres especiales). Si no hay resultados, una segunda consulta con solo el
  título y el filtro de artista en la ruta.
- Una carpeta es candidata si:
  - cumple la calidad mínima del ajuste (`soulseek_quality`);
  - la ruta contiene el artista y el título (comparación difusa, la misma que usa
    `missing.py`);
  - el número de pistas de audio coincide con el de alguna edición del release group
    (margen de ±1 para pistas extra; más allá, dudoso);
  - descarta carpetas con varios discos de artistas distintos o nombres de
    recopilatorio.
- Orden de candidatos: calidad, coincidencia de pistas, peer con hueco libre y
  velocidad.
- Se guardan hasta 5 candidatos por disco para poder cambiar de peer.

### Varios peers

- Cada disco se baja entero de un peer (la carpeta completa), que es lo más fiable
  en Soulseek.
- Si el peer rechaza, se queda en cola demasiado tiempo o falla la mayoría de
  pistas, se pasa al siguiente candidato del mismo disco.
- Si fallan solo algunas pistas, se mantiene el comportamiento actual de buscar esas
  pistas en otros peers.
- Los discos de un mismo lote se reparten entre peers distintos cuando hay
  candidatos equivalentes, para no depender de uno solo.
- Disco incompleto (decisión de Diego): si tras todos los candidatos y la búsqueda
  pista a pista sigue faltando alguna pista respecto a la edición elegida, no se
  importa. Queda como «fallido» en el lote y los ficheros se apartan para poder
  reintentarlo. Esto obliga a tocar el final de `soulseek_download` solo para las
  descargas que vienen de un lote; las descargas manuales siguen como hoy.

### Límites para no saturar

- MusicBrainz: el limitador compartido ya existente; la discografía se cachea.
  Mientras MusicBrainz no responde, la pantalla lo dice y permite reintentar.
- Soulseek: búsquedas secuenciales con pausa (por defecto una cada 10 s) y un
  máximo de discos por lote configurable (por defecto 50).
- Descargas: el semáforo actual (1 o 2 a la vez). El lote no encola más descargas
  de las que caben; el resto espera en el lote, no en Dramatiq.
- Descargas manuales primero (decisión propia): con 2 huecos, el lote usa como
  mucho 1 y el otro queda para descargas manuales. Con 1 hueco, el lote suelta el
  hueco entre disco y disco y no coge el siguiente si hay una descarga manual
  esperando.
- Varios lotes a la vez (decisión propia): se permiten, pero la pausa entre
  búsquedas de Soulseek es global, con un limitador compartido en Redis como el de
  MusicBrainz, y los lotes se turnan.

### Datos y tareas

- Un lote de discografía (`soulseek_discography`): artista, MBID, discos elegidos,
  candidatos por disco y estado. Vive en base de datos para sobrevivir a reinicios y
  para la pantalla de revisión.
- Tareas nuevas: una de búsqueda del lote (cola `maintenance` o `default`, por
  lotes acotados como `check_new_releases`) y la descarga reutiliza
  `soulseek_download` ampliada con la lista de candidatos.
- Sin cambios en la importación, salvo la regla de disco incompleto para descargas de
  un lote.

### Interfaz (admin)

- Acquisition: sección de artistas de MusicBrainz en los resultados, con botón
  «Descargar artista completo (Soulseek)» que abre la pantalla del lote.
- Página del artista: botón «Buscar discografía en Soulseek» que abre la misma
  pantalla.
- Pantalla del lote: lista de discos con casillas, estado, candidato elegido
  (peer, calidad, pistas) y progreso de búsqueda y descarga.
- Sigue la identidad visual V3 y los componentes existentes del admin; cualquier
  componente nuevo compartido pasa por el showcase.

## Lo que queda al constructor

- El esquema exacto de la tabla del lote y sus migraciones.
- Los nombres de endpoints y el reparto entre API y tareas.
- Los umbrales finos de emparejamiento (comparación difusa, margen de pistas), a
  ajustar con resultados reales de Soulseek.
- Cómo se ve exactamente la pantalla del lote, a validar con Diego contra la maqueta
  V3 antes de implementarla.
