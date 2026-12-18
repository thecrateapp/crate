# Spike del deck nativo de iOS (fase 1)

Informe de la fase 1 del plan `2026-12-11-listen-ios-native-playback-plan.md`. Mide la opción A del
diseño (§3: dos `AVPlayer` con `MTAudioProcessingTap`) contra los umbrales de simulador.

**Recomendación: A**, con las seis condiciones de §5. Los cuatro umbrales de simulador se cumplen,
pero dos solo con correcciones que el spike ha descubierto y validado. **Parada:** Diego confirma A
o B antes de la fase 3.

## 1. Entorno

| Elemento  | Valor                                                                                     |
| --------- | ----------------------------------------------------------------------------------------- |
| Mac       | MacBook Pro, Apple M4 Pro, 48 GB, macOS 27.2.1                                            |
| Xcode     | 27.2 (27B52)                                                                              |
| Simulador | Crate iPhone 13 iOS 18.2 (runtime 22C150)                                                 |
| Rama      | `spike/listen-ios-native-deck`, apilada sobre `fix/listen-ios-native-hardening` (PR #514) |
| Ejecución | `app/listen/scripts/test-ios.sh -only-testing:AppTests/NativeDeckSpikeTests`              |
| Duración  | 10 tests, unos 4 min (reproducen en tiempo real)                                          |

El código está en `app/listen/ios/App/AppTests/`:

- `SpikeHTTPServer.swift`: servidor HTTP local con `Network.framework` que exige `Authorization` y responde rangos con 206.
- `SpikeResourceLoader.swift`: esquema `crate-spike://` que añade el token y reenvía los rangos.
- `SpikeDeck.swift`: tap con ganancia, envolvente equal-power, biquad low-shelf y grabador preasignado; arranque programado.
- `SpikeAnalysis.swift` y `NativeDeckSpikeTests.swift`: mediciones.

Para regenerar las pistas: `brew install lame` y luego `python3 AppTests/Fixtures/make-click-tracks.py`. Las pistas van a `Fixtures/generated/`, que está ignorado por git. Sin ellas, los tests se saltan, también en CI. Los resultados quedan en `Fixtures/generated/results/*.json`.

## 2. Método

Las pistas son sintéticas, en FLAC, MP3 320 y AAC 192 en m4a:

- Clics a 120 y 126 BPM.
- Tonos de 220 Hz con la fase continua de una pista a la siguiente, para el gapless.
- Un tono de 20 s para el crossfade.
- 60 Hz + 1 kHz para comprobar la ganancia y el low-shelf.

Dos hallazgos del propio spike obligaron a cambiar la forma de medir:

- **El tap corre después del time-pitch.** Los frames que recibe son de salida: a rate 0,94 llegan un 6,4 % más frames que tiempo de item.
- **El `timeRange` del tap es el rango de entrada consumido.** Tiene un jitter de ±6 ms y bloques con rango inválido al cebar y al vaciar.

Por eso todas las medidas de tiempo se basan en el contenido. Clics y bordes de sonido se detectan en la captura y se sitúan en tiempo de reloj con una regresión de la hora de cada callback frente a su posición en frames de salida. El reloj de salida da pendiente 1,000 y el residuo es de ~3 ms de desviación típica.

Lo que se mide es cuándo el tap entrega el audio, no cuándo suena en el altavoz. La latencia de salida es común a todos los decks, así que no afecta a las diferencias entre decks, que es lo que fijan los umbrales.

## 3. Resultados frente a los umbrales

| Umbral (diseño §3)                                                | Resultado                                                                                                                                  | Estado                       |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------- |
| Gapless ≤ 10 ms sin ceros ni discontinuidad                       | Dos decks con relevo por `atHostTime`: 0,11 ms (FLAC), 0,11 ms (MP3), 7,2 ms (m4a). `AVQueuePlayer`: 272 ms                                | Cumple con dos decks         |
| Fase en arranque `atHostTime` con beatmatch ≤ 10 ms               | 120 → 126 a ratio 0,952 con 40 ms de offset: mediana −5,2 ms y máximo 9,6 ms (`.timeDomain`); mediana 5,4 ms y máximo 7,1 ms (`.spectral`) | Cumple con corrección (§4.3) |
| El tap aplica ganancia y biquad en FLAC y MP3 por HTTP progresivo | Error ≤ 0,001 dB a 60 Hz y 1 kHz en FLAC, MP3 y AAC; 6 peticiones, todas con token y rango                                                 | Cumple                       |
| Mezcla de 30 s a rate 0,94–1,06: deriva ≤ 10 ms                   | −0,4 ms (0,94) y 1,7 ms (1,06)                                                                                                             | Cumple                       |

Medidas adicionales:

- **Crossfade equal-power de 8 s a rate 1.** Error de arranque entre decks de 0,31 ms. La potencia combinada se desvía como máximo 0,001 dB. La envolvente de cada deck se aleja ≤ 0,45 dB de la teórica, medido con ventanas de 100 ms.
- **Formato del tap.** Float32 no entrelazado a 44,1 kHz, con 3.779 frames por callback (máximo 4.096).
- **Autorización.** Un `AVURLAsset` con `http://` directo y sin token falla, así que el resource loader es imprescindible.

Variación entre ejecuciones: en cada pasada completa, un formato distinto del gapless con dos decks sale con unos 7 ms de hueco o de solape. En una fue FLAC con −7,1 ms; en otra, m4a con 7,2 ms. Los otros dos formatos quedan en 0,1 ms. Sigue dentro del umbral, pero es el margen más justo.

## 4. Hallazgos que condicionan el diseño

### 4.1 `AVQueuePlayer` no sirve para el gapless con taps

Entre dos items que llevan tap deja 272 ms de hueco en los tres formatos: el segundo item arranca con 116 ms de silencio más la espera de la cola. El relevo entre dos decks programado con `setRate(_:time:atHostTime:)` sí es gapless. El motor debe usar dos decks también para el gapless, no una cola.

### 4.2 La duración necesita `AVURLAssetPreferPreciseDurationAndTimingKey`

Sin esa opción, `asset.duration` devuelve una estimación: 6,060 s en FLAC y 6,034 s en MP3 frente a los 6,000 s reales. Eso producía huecos de 60 y 41 ms en el relevo. Con la opción, los tres formatos dan 6,000 s. El decodificador ya recorta correctamente el cebado y el relleno de MP3 y AAC: el audio que llega al tap dura exactamente 6,000 s.

### 4.3 `setRate(_:time:atHostTime:)` falla con rate ≠ 1

Con rate 1 el arranque es exacto. Con rate ≠ 1, AVPlayer aplica la escala del rate también a la espera hasta el arranque. El arranque real cae en:

```
now + c + (pedido − now − c) / rate        c ≈ 0,24 s
```

El ajuste de c da entre 0,238 y 0,243 s con rates 0,952 y 1,06 y antelaciones de 0,5 y 2 s. Sin corregir, 0,952 con 2 s de antelación llega 80 ms tarde, y 1,06 con 2 s llega 107 ms antes.

La corrección consiste en pedir `now + c + rate × (objetivo − now − c)`. Con ella, la diferencia frente a un deck a rate 1 baja a:

- 0,1 ms con 0,94 y 4 s de antelación.
- 2,4 ms con 0,952 y 2 s.
- 0,3 ms con 1,06 y 2 s.

El `timebase` del item refleja el error real con ±0,5 ms (contenido = timebase − 8 ms), pero solo después del arranque: antes no está disponible. Sirve para verificar el arranque y corregir la fase en bucle cerrado, pero no para reprogramarlo de antemano.

c es una constante empírica del simulador y puede ser distinta en el dispositivo (D-12).

### 4.4 Latencia y jitter del time-stretch

`.timeDomain` se salta el time-stretch a rate 1. A rate ≠ 1 añade:

- **Latencia:** 8 ms constantes, que la corrección de §4.3 compensa.
- **Jitter por clic:** unos 10–12 ms de pico a pico. Es el salto del algoritmo; la mediana es estable.

`.spectral` procesa también a rate 1, así que su latencia es igual en todos los decks y su jitter baja a 2,9 ms de pico a pico. En el beatmatch da un máximo de 7,1 ms frente a 9,6 ms.

El coste de CPU de `.spectral` en un iPhone 13 está sin medir (D-05).

### 4.5 La política de `delivery` y los formatos

`app/crate/streaming/policy.py` define tres casos:

- **`original`:** sirve el fichero tal cual.
- **`balanced` y `data_saver`:** transcodifican a AAC en m4a con `+faststart` (`streaming/transcode.py`), salvo que la fuente ya sea `aac`, `m4a` o `mp3` dentro del bitrate.
- **Formatos con pérdida que no son de móvil (Ogg Vorbis, Opus) a bitrate bajo:** pasan sin transcodificar (`lossy_source_not_larger_than_target`).

El spike confirma FLAC, MP3 y AAC en m4a con el tap. Riesgo pendiente: Ogg y Opus en `original` o en ese paso directo. AVFoundation no reproduce el contenedor Ogg y el spike no lo ha comprobado. La fase 3 debe pedir un `delivery` que garantice un formato reproducible, o el servidor debe transcodificar esos casos para el cliente nativo de iOS.

## 5. Condiciones de la recomendación A

1. **Dos decks.** Las transiciones y el gapless se hacen entre dos `NativeDeck` con relevo por `atHostTime`; nada de `AVQueuePlayer`.
2. **Duración precisa.** `AVURLAssetPreferPreciseDurationAndTimingKey` siempre activo.
3. **Envolvente por item interpolado.** La envolvente se calcula sobre el tiempo de item interpolado dentro del bloque (`duration / frames`), porque el tap trabaja en frames de salida.
4. **Arranque corregido.** Con rate ≠ 1 se aplica la corrección de §4.3 y se verifica con el `timebase` tras arrancar. Si el error residual supera el umbral, la fase 6 lo corrige con un ajuste breve del rate. Ese bucle cerrado es lo que protege frente a que c cambie en el dispositivo.
5. **Algoritmo de time-stretch.** `.spectral` en los decks que pueden hacer beatmatch, si D-05 confirma que la CPU lo aguanta; si no, `.timeDomain` con el jitter de §4.4.
6. **Parámetros del tap sin carreras.** El spike los escribe antes de reproducir y los lee sin sincronizar. Con el deployment target 16.4 no hay `Synchronization`, así que la fase 3 usará atómicos de `swift-atomics` o un puente C, nunca locks en el tap.

## 6. Limitaciones del simulador

- **Audio del Mac.** El simulador usa el audio del Mac (bloques de 3.779 frames). En el dispositivo cambian el tamaño de bloque, la latencia de salida y posiblemente c (D-12).
- **CPU sin medir.** La CPU es la del M4 Pro, así que no se ha medido nada de CPU (D-05).
- **Clics audibles sin comprobar.** El spike no ha escuchado clics audibles en hardware real; la captura del tap no muestra discontinuidades en el gapless de FLAC y MP3 (D-05).
- **WAV no implementado.** El plan pedía volcar la captura a WAV; el análisis se hace directamente sobre la captura en memoria y los resultados se guardan en JSON.

## 7. Pendientes de dispositivo nuevos

| ID   | Comprobación                                                                                     | Procedimiento                                                               |
| ---- | ------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------- |
| D-05 | Además de lo ya previsto: CPU de dos decks con `.spectral` frente a `.timeDomain`                | Instruments durante la batería de beatmatch con cada algoritmo              |
| D-12 | Constante c de `setRate(_:time:atHostTime:)` y latencia de 8 ms de `.timeDomain` en el iPhone 13 | `testScheduledStartLeadByRate` y `testStartLatencyByRate` en el dispositivo |
