package app.cratemusic.crate;

import android.os.Bundle;

import androidx.annotation.Nullable;

import java.text.Normalizer;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

// Turns a voice request ("play <query>" from Android Auto or Assistant, AA4)
// into a device queue request, through the device search and browse API.
//
// Resolution order:
// 1. An empty query ("play music") plays the first playable item of Home
//    (a mix, a station, a recent album), else of Recently played, else Liked.
// 2. Otherwise /api/me/device/search runs on the query (or on the title,
//    album or artist the request names when it carries a media focus), and
//    the best match plays:
//    - a focus (song, album, artist) asks for that kind first;
//    - without a song or album focus, an artist named exactly the query
//      (case, accents and punctuation folded) wins over a track or album
//      with that title: "play Pendulum" is the artist's radio (AA6);
//    - an item whose title is the query plays before partial matches,
//      preferring the artist the request names;
//    - else the first track, else the first album, else the first artist.
// 3. A track plays alone; an album plays from its first track; an artist
//    plays their radio (station:artist:<uid>), or their top tracks on a
//    server older than AA4.
//
// Blocking (it calls the repository): run it on the library executor.
final class VoiceSearchResolver {
    // MediaStore.EXTRA_MEDIA_* and the focus content types; literal so the
    // pure logic does not need the framework classes.
    static final String EXTRA_FOCUS = "android.intent.extra.focus";
    static final String EXTRA_TITLE = "android.intent.extra.title";
    static final String EXTRA_ARTIST = "android.intent.extra.artist";
    static final String EXTRA_ALBUM = "android.intent.extra.album";
    static final String FOCUS_ARTIST = "vnd.android.cursor.item/artist";
    static final String FOCUS_ALBUM = "vnd.android.cursor.item/album";
    static final String FOCUS_AUDIO = "vnd.android.cursor.item/audio";
    static final String FOCUS_ANY = "vnd.android.cursor.item/*";
    static final int HOME_SCAN = 40;

    enum Focus {
        ANY,
        TRACK,
        ALBUM,
        ARTIST
    }

    static final class Match {
        final DeviceLibraryRepository.Status status;
        @Nullable
        final DeviceLibraryRepository.QueueRequest request;
        // Tried when the request finds nothing: an artist's top tracks when
        // the server has no artist radio by uid.
        @Nullable
        final DeviceLibraryRepository.QueueRequest fallback;

        private Match(
            DeviceLibraryRepository.Status status,
            @Nullable DeviceLibraryRepository.QueueRequest request,
            @Nullable DeviceLibraryRepository.QueueRequest fallback
        ) {
            this.status = status;
            this.request = request;
            this.fallback = fallback;
        }

        static Match failed(DeviceLibraryRepository.Status status) {
            return new Match(status, null, null);
        }

        static Match none() {
            return new Match(DeviceLibraryRepository.Status.NOT_FOUND, null, null);
        }
    }

    private VoiceSearchResolver() {}

    static Match resolve(
        DeviceLibraryRepository repository,
        @Nullable String query,
        @Nullable Bundle extras
    ) {
        Focus focus = focus(extras);
        String needle = searchText(query, extras, focus);
        if (needle.isEmpty()) return home(repository);
        DeviceLibraryRepository.Page results = repository.search(needle);
        if (results.status != DeviceLibraryRepository.Status.OK) {
            return Match.failed(results.status);
        }
        DeviceLibraryRepository.Item best = bestMatch(
            results.items,
            needle,
            focus,
            extras == null ? null : extras.getString(EXTRA_ARTIST)
        );
        return best == null ? Match.none() : matchFor(best);
    }

    // "Play music": something sensible from Home, else Recently played,
    // else the listener's liked songs.
    static Match home(DeviceLibraryRepository repository) {
        for (String node : Arrays.asList("home", "recent")) {
            DeviceLibraryRepository.Page page = repository.browse(node, 0, HOME_SCAN);
            if (page.status == DeviceLibraryRepository.Status.SIGNED_OUT ||
                page.status == DeviceLibraryRepository.Status.UNSUPPORTED) {
                return Match.failed(page.status);
            }
            if (page.status != DeviceLibraryRepository.Status.OK) continue;
            for (DeviceLibraryRepository.Item item : page.items) {
                if (item.playable && !"folder".equals(item.kind)) return matchFor(item);
            }
        }
        return new Match(
            DeviceLibraryRepository.Status.OK,
            DeviceLibraryRepository.QueueRequest.forNode("liked", null),
            null
        );
    }

    static Focus focus(@Nullable Bundle extras) {
        String value = extras == null ? null : extras.getString(EXTRA_FOCUS);
        if (value == null) return Focus.ANY;
        switch (value) {
            case FOCUS_AUDIO:
                return Focus.TRACK;
            case FOCUS_ALBUM:
                return Focus.ALBUM;
            case FOCUS_ARTIST:
                return Focus.ARTIST;
            case FOCUS_ANY:
            default:
                return Focus.ANY;
        }
    }

    // The text to search: the structured title, album or artist a focused
    // request names, else the spoken query.
    static String searchText(@Nullable String query, @Nullable Bundle extras, Focus focus) {
        String structured = null;
        if (extras != null) {
            switch (focus) {
                case TRACK:
                    structured = extras.getString(EXTRA_TITLE);
                    break;
                case ALBUM:
                    structured = extras.getString(EXTRA_ALBUM);
                    break;
                case ARTIST:
                    structured = extras.getString(EXTRA_ARTIST);
                    break;
                default:
                    break;
            }
        }
        String text = structured != null && !structured.trim().isEmpty() ? structured : query;
        return text == null ? "" : text.trim();
    }

    @Nullable
    static DeviceLibraryRepository.Item bestMatch(
        List<DeviceLibraryRepository.Item> items,
        String needle,
        Focus focus,
        @Nullable String artistHint
    ) {
        List<String> order = kindOrder(focus);
        String wanted = normalized(needle);
        String artist = artistHint == null ? "" : normalized(artistHint);
        // "Play Pendulum" without a song or album focus means the artist when
        // one is named exactly that, even if a track or album shares the
        // title. A request naming another artist ("Pendulum by X") keeps the
        // title match below.
        if (focus == Focus.ANY && (artist.isEmpty() || artist.equals(wanted))) {
            for (DeviceLibraryRepository.Item item : items) {
                if (isCandidate(item, "artist") && normalized(item.title).equals(wanted)) {
                    return item;
                }
            }
        }
        // Exact titles first, by the artist named when there is one.
        if (!artist.isEmpty()) {
            for (String kind : order) {
                for (DeviceLibraryRepository.Item item : items) {
                    if (isCandidate(item, kind) &&
                        normalized(item.title).equals(wanted) &&
                        normalized(item.subtitle).equals(artist)) {
                        return item;
                    }
                }
            }
        }
        for (String kind : order) {
            for (DeviceLibraryRepository.Item item : items) {
                if (isCandidate(item, kind) && normalized(item.title).equals(wanted)) return item;
            }
        }
        for (String kind : order) {
            for (DeviceLibraryRepository.Item item : items) {
                if (isCandidate(item, kind)) return item;
            }
        }
        // A focus with nothing of its kind still plays the best other match.
        return focus == Focus.ANY ? null : bestMatch(items, needle, Focus.ANY, artistHint);
    }

    static List<String> kindOrder(Focus focus) {
        switch (focus) {
            case TRACK:
                return Collections.singletonList("track");
            case ALBUM:
                return Collections.singletonList("album");
            case ARTIST:
                return Collections.singletonList("artist");
            case ANY:
            default:
                return Arrays.asList("track", "album", "artist");
        }
    }

    private static boolean isCandidate(DeviceLibraryRepository.Item item, String kind) {
        return item.playable && kind.equals(item.kind);
    }

    // The queue request that plays an item: tracks alone, containers from
    // their first track, artists as their radio (top tracks as fallback).
    static Match matchFor(DeviceLibraryRepository.Item item) {
        DeviceLibraryRepository.Status ok = DeviceLibraryRepository.Status.OK;
        if (item.isTrack()) {
            return new Match(
                ok,
                DeviceLibraryRepository.QueueRequest.forItems(
                    Collections.singletonList(item.id),
                    item.id
                ),
                null
            );
        }
        if ("artist".equals(item.kind) && item.id.startsWith("artist:")) {
            return new Match(
                ok,
                DeviceLibraryRepository.QueueRequest.forNode(
                    "station:" + item.id,
                    null
                ),
                DeviceLibraryRepository.QueueRequest.forNode(item.id, null)
            );
        }
        return new Match(ok, DeviceLibraryRepository.QueueRequest.forNode(item.id, null), null);
    }

    // Lower case, no accents, punctuation folded to single spaces: "Beyoncé"
    // matches "beyonce", "AC/DC" matches "ac dc".
    static String normalized(@Nullable String value) {
        if (value == null) return "";
        String folded = Normalizer.normalize(value, Normalizer.Form.NFD)
            .replaceAll("\\p{M}+", "")
            .toLowerCase(Locale.ROOT)
            .replaceAll("[^\\p{L}\\p{N}]+", " ");
        return folded.trim();
    }
}
