package app.cratemusic.crate;

import android.content.ContentResolver;
import android.content.Context;
import android.content.res.Resources;
import android.net.Uri;

import androidx.annotation.Nullable;

import java.util.Collections;
import java.util.HashMap;
import java.util.Map;
import java.util.regex.Pattern;

// Artwork URIs for the browse and search items Android Auto shows (AA6).
//
// Car hosts open artwork as local URIs (content:// or android.resource://)
// and cannot send the device token the canonical artwork routes need, so:
// - an item with server artwork gets a content:// URI on CrateArtworkProvider,
//   which fetches the image with the device token and caches it;
// - an item without artwork, and the Play all / Shuffle rows, get a bundled
//   monochrome vector icon per kind, so the car never draws its "image
//   missing" triangle.
final class CarArtwork {
    // Only the artwork paths the device API emits (album covers and artist
    // photos by id or entity uid); anything else is never fetched.
    private static final Pattern ARTWORK_PATH = Pattern.compile(
        "^/api/(?:albums/\\d{1,18}/cover" +
            "|albums/by-entity/[0-9a-fA-F-]{36}/cover" +
            "|artists/\\d{1,18}/photo" +
            "|artists/by-entity/[0-9a-fA-F-]{36}/photo)$"
    );
    private static final Pattern SIZE = Pattern.compile("^[0-9]{2,4}$");
    static final int MAX_SIZE = 1024;
    static final String ICON_ALBUM = "album";
    static final String ICON_ARTIST = "artist";
    static final String ICON_PLAYLIST = "playlist";
    static final String ICON_TRACK = "track";
    static final String ICON_RADIO = "radio";
    static final String ICON_HOME = "home";
    static final String ICON_LIBRARY = "library";
    static final String ICON_RECENT = "recent";
    static final String ICON_LIKED = "liked";
    static final String ICON_PLAY = "play";
    static final String ICON_SHUFFLE = "shuffle";

    // A bundled icon's URI by name (ICON_*), or null when there is none.
    interface Icons {
        @Nullable
        Uri icon(String name);
    }

    // No artwork at all: what tests and hosts without resources use.
    static final CarArtwork NONE = new CarArtwork(null, name -> null);

    @Nullable
    private final String authority;
    private final Icons icons;

    CarArtwork(@Nullable String authority, Icons icons) {
        this.authority = authority;
        this.icons = icons;
    }

    static CarArtwork forContext(Context context) {
        Resources resources = context.getResources();
        Map<String, Uri> uris = new HashMap<>();
        // Resource ids, not names, so the release resource shrinker keeps them.
        put(uris, resources, ICON_ALBUM, R.drawable.ic_car_album);
        put(uris, resources, ICON_ARTIST, R.drawable.ic_car_artist);
        put(uris, resources, ICON_PLAYLIST, R.drawable.ic_car_playlist);
        put(uris, resources, ICON_TRACK, R.drawable.ic_car_track);
        put(uris, resources, ICON_RADIO, R.drawable.ic_car_radio);
        put(uris, resources, ICON_HOME, R.drawable.ic_car_home);
        put(uris, resources, ICON_LIBRARY, R.drawable.ic_car_library);
        put(uris, resources, ICON_RECENT, R.drawable.ic_car_recent);
        put(uris, resources, ICON_LIKED, R.drawable.ic_car_liked);
        put(uris, resources, ICON_PLAY, R.drawable.ic_car_play);
        put(uris, resources, ICON_SHUFFLE, R.drawable.ic_car_shuffle);
        Map<String, Uri> fixed = Collections.unmodifiableMap(uris);
        return new CarArtwork(CrateArtworkProvider.authority(context), fixed::get);
    }

    private static void put(Map<String, Uri> uris, Resources resources, String name, int id) {
        uris.put(
            name,
            new Uri.Builder()
                .scheme(ContentResolver.SCHEME_ANDROID_RESOURCE)
                .authority(resources.getResourcePackageName(id))
                .appendPath(resources.getResourceTypeName(id))
                .appendPath(resources.getResourceEntryName(id))
                .build()
        );
    }

    // The artwork of a browse or search item: its server image through the
    // provider, else the icon of its kind.
    @Nullable
    Uri forItem(DeviceLibraryRepository.Item item) {
        Uri remote = authority == null ? null : contentUri(authority, item.artworkUrl);
        return remote != null ? remote : icons.icon(iconName(item));
    }

    @Nullable
    Uri icon(String name) {
        return icons.icon(name);
    }

    static String iconName(DeviceLibraryRepository.Item item) {
        switch (item.kind) {
            case "album":
                return ICON_ALBUM;
            case "artist":
                return ICON_ARTIST;
            case "playlist":
            case "mix":
                return ICON_PLAYLIST;
            case "station":
                return ICON_RADIO;
            case "track":
                return ICON_TRACK;
            case "folder":
                return folderIcon(item.id);
            default:
                return ICON_LIBRARY;
        }
    }

    private static String folderIcon(String node) {
        switch (node) {
            case "home":
                return ICON_HOME;
            case "radio":
                return ICON_RADIO;
            case "recent":
                return ICON_RECENT;
            case "playlists":
                return ICON_PLAYLIST;
            case "liked":
                return ICON_LIKED;
            case "albums":
                return ICON_ALBUM;
            case "artists":
                return ICON_ARTIST;
            case "library":
            default:
                return ICON_LIBRARY;
        }
    }

    // content://<authority>/api/albums/by-entity/<uid>/cover?size=512 for a
    // device API artwork path, or null for anything else (absolute URLs,
    // other routes, odd sizes).
    @Nullable
    static Uri contentUri(String authority, @Nullable String artworkUrl) {
        String apiPath = apiPathOf(artworkUrl);
        if (apiPath == null) return null;
        int query = apiPath.indexOf('?');
        Uri.Builder builder = new Uri.Builder()
            .scheme(ContentResolver.SCHEME_CONTENT)
            .authority(authority)
            .encodedPath(query < 0 ? apiPath : apiPath.substring(0, query));
        if (query >= 0) builder.encodedQuery(apiPath.substring(query + 1));
        return builder.build();
    }

    // The API path (with its size) a provider URI stands for, or null when
    // the URI is not one CarArtwork made.
    @Nullable
    static String apiPath(Uri uri, String authority) {
        if (!ContentResolver.SCHEME_CONTENT.equals(uri.getScheme()) ||
            !authority.equals(uri.getAuthority())) {
            return null;
        }
        String query = uri.getEncodedQuery();
        return apiPathOf(uri.getEncodedPath() + (query == null ? "" : "?" + query));
    }

    // A validated device API artwork path, keeping only a sane size query.
    @Nullable
    static String apiPathOf(@Nullable String url) {
        if (url == null || url.isEmpty() || !url.startsWith("/api/")) return null;
        int query = url.indexOf('?');
        String path = query < 0 ? url : url.substring(0, query);
        if (!ARTWORK_PATH.matcher(path).matches() || !NativeStreamAuthorization.deviceTokenCoversArtwork(path)) {
            return null;
        }
        String size = null;
        if (query >= 0) {
            for (String pair : url.substring(query + 1).split("&")) {
                if (pair.startsWith("size=")) size = pair.substring("size=".length());
            }
        }
        if (size == null || !SIZE.matcher(size).matches()) return path;
        return path + "?size=" + Math.min(MAX_SIZE, Integer.parseInt(size));
    }
}
