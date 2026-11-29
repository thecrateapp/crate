package app.cratemusic.crate;

import android.net.Uri;

import androidx.annotation.Nullable;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

// Mints artwork media-access tickets for the Cast queue refill with the device
// token (POST /api/auth/media-access, on the device token allowlist), so the
// default receiver can fetch each queued item's cover without a bearer. One
// request carries every artwork path of a window, up to the server's limit.
// Any failure answers with no tickets: artwork is optional and never holds up
// the queue. Blocking: call it off the main thread. Tickets are credentials for
// their lifetime, so neither they nor the device token are ever logged.
final class CastArtworkClient {
    static final String MEDIA_ACCESS_PATH = "/api/auth/media-access";
    // The server's per-request limit.
    static final int MAX_TARGETS = 128;
    // The server keeps device token tickets for 12 hours; reuse them for half
    // of that so clock drift and a long wait before playback stay covered.
    static final long TICKET_LIFETIME_MS = 6 * 60 * 60_000L;

    // The artwork routes on the device token allowlist: a ticket resolves back
    // to the device token, so other paths would be refused on use (and the
    // server refuses to mint them, which would fail the whole batch).
    private static final String SEGMENT = "[^/?#%\\s]+";
    private static final Pattern ARTWORK_ROUTE = Pattern.compile(
        "^/api/(?:"
            + "albums/\\d+/cover"
            + "|albums/by-entity/" + SEGMENT + "/cover"
            + "|catalog/albums/" + SEGMENT + "/cover"
            + "|artists/\\d+/(?:photo|background)"
            + "|artists/by-entity/" + SEGMENT + "/(?:photo|background)"
            + "|catalog/artists/" + SEGMENT + "/(?:photo|background)"
            + ")$"
    );

    private final DeviceApiClient apiClient;

    CastArtworkClient(DeviceApiClient apiClient) {
        this.apiClient = apiClient;
    }

    // Tickets for the artwork URLs the receiver can fetch with one, keyed by
    // the URL as given. URLs without a ticket (another origin, a route the
    // device token cannot open, or any failure) are left out.
    Map<String, String> request(List<String> artworkUrls) {
        String serverUrl = apiClient.serverUrl();
        Map<String, List<String>> urlsByPath = new LinkedHashMap<>();
        for (String url : artworkUrls) {
            String path = artworkPath(url, serverUrl);
            if (path == null) continue;
            List<String> urls = urlsByPath.get(path);
            if (urls == null) {
                if (urlsByPath.size() >= MAX_TARGETS) continue;
                urls = new ArrayList<>();
                urlsByPath.put(path, urls);
            }
            if (!urls.contains(url)) urls.add(url);
        }
        if (urlsByPath.isEmpty()) return Collections.emptyMap();

        JSONObject body = new JSONObject();
        try {
            JSONArray targets = new JSONArray();
            for (String path : urlsByPath.keySet()) {
                targets.put(new JSONObject().put("audience", "artwork").put("path", path));
            }
            body.put("targets", targets);
        } catch (JSONException error) {
            return Collections.emptyMap();
        }
        DeviceApiClient.Result result = apiClient.post(MEDIA_ACCESS_PATH, body);
        JSONObject json = result.json();
        JSONArray tickets = json == null ? null : json.optJSONArray("tickets");
        if (tickets == null) return Collections.emptyMap();

        Map<String, String> byUrl = new HashMap<>();
        for (int index = 0; index < tickets.length(); index++) {
            JSONObject item = tickets.optJSONObject(index);
            if (item == null || !"artwork".equals(item.optString("audience", ""))) continue;
            String ticket = item.optString("ticket", "");
            List<String> urls = urlsByPath.get(item.optString("path", ""));
            if (ticket.isEmpty() || urls == null) continue;
            for (String url : urls) byUrl.put(url, ticket);
        }
        return byUrl;
    }

    // The API path to mint an artwork ticket for, or null when url is not an
    // artwork route of the device profile's server.
    @Nullable
    static String artworkPath(@Nullable String url, @Nullable String serverUrl) {
        if (url == null || url.isEmpty() || serverUrl == null || serverUrl.isEmpty()) return null;
        Uri parsed = Uri.parse(url);
        String origin = origin(parsed);
        if (origin == null || !origin.equals(origin(Uri.parse(serverUrl)))) return null;
        String path = parsed.getPath();
        if (path == null || path.length() > 2048 || !ARTWORK_ROUTE.matcher(path).matches()) return null;
        for (String segment : path.split("/")) {
            if (segment.equals(".") || segment.equals("..")) return null;
        }
        return path;
    }

    // The URL the receiver fetches: artworkUrl's path and query (minus any
    // older credential) on the stream URL's origin, the way the web sender
    // builds the first item, with the ticket appended.
    @Nullable
    static String receiverUrl(String artworkUrl, String streamUrl, String ticket) {
        if (ticket == null || ticket.isEmpty()) return null;
        Uri artwork = Uri.parse(artworkUrl);
        Uri base = CastTicketClient.isReceiverUrl(streamUrl) ? Uri.parse(streamUrl) : artwork;
        if (origin(artwork) == null || origin(base) == null) return null;
        Uri.Builder builder = new Uri.Builder()
            .scheme(base.getScheme())
            .encodedAuthority(base.getEncodedAuthority())
            .encodedPath(artwork.getEncodedPath());
        for (String name : artwork.getQueryParameterNames()) {
            if ("token".equals(name) || "media_ticket".equals(name)) continue;
            for (String value : artwork.getQueryParameters(name)) builder.appendQueryParameter(name, value);
        }
        builder.appendQueryParameter("media_ticket", ticket);
        return builder.build().toString();
    }

    // scheme://host[:port] with the scheme's default port left out, or null
    // for anything but http(s).
    @Nullable
    private static String origin(Uri uri) {
        String scheme = uri.getScheme();
        String host = uri.getHost();
        if (scheme == null || host == null || host.isEmpty()) return null;
        scheme = scheme.toLowerCase(Locale.ROOT);
        if (!scheme.equals("https") && !scheme.equals("http")) return null;
        int port = uri.getPort();
        boolean defaultPort = port == -1
            || (scheme.equals("https") && port == 443)
            || (scheme.equals("http") && port == 80);
        return scheme + "://" + host.toLowerCase(Locale.ROOT) + (defaultPort ? "" : ":" + port);
    }
}
