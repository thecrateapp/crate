package app.cratemusic.crate;

import androidx.annotation.Nullable;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

// The device library API (/api/me/device/*) for the media library service
// (Android Auto phase AA1): browse pages, search and queue resolution, through
// DeviceApiClient and the device token, without the WebView.
//
// Media3 asks for children by page and page size; the API pages by opaque
// cursor. The repository always fetches API pages of API_PAGE_LIMIT items and
// follows next_cursor until it holds the requested slice, so the cache keys
// do not depend on the browser's page size. Each API page is cached in memory
// with its ETag: within FRESH_MS it is served without a request, after that a
// conditional GET answers 304 and the copy is reused. A server without the
// device API (404 on the route) is remembered for UNSUPPORTED_RETRY_MS per
// profile, so a car that keeps browsing does not hammer an old server.
//
// Every method blocks on the network: call it from a background executor.
final class DeviceLibraryRepository {
    static final int API_PAGE_LIMIT = 100;
    // A browser that does not page (legacy clients ask for page 0 with an
    // unbounded size) gets at most this many children of one node.
    static final int MAX_CHILDREN = 500;
    static final int SEARCH_LIMIT = 20;
    static final int MIN_SEARCH_LENGTH = 2;
    static final long FRESH_MS = 30_000L;
    static final long UNSUPPORTED_RETRY_MS = 10 * 60_000L;
    static final int CACHE_ENTRIES = 64;
    static final int KNOWN_ITEMS = 1_000;
    static final int QUEUE_LIMIT = 500;
    static final String BROWSE_PATH = "/api/me/device/browse/";
    static final String SEARCH_PATH = "/api/me/device/search";
    static final String QUEUE_PATH = "/api/me/device/queue";

    enum Status {
        OK,
        // No device profile, an expired one, or the server refused the token.
        SIGNED_OUT,
        // The server has no device API, or refuses it for this account.
        UNSUPPORTED,
        // The node or container does not exist (any more).
        NOT_FOUND,
        // Network failure or a server error with nothing cached.
        UNAVAILABLE
    }

    interface NetworkState {
        boolean isUnmetered();
    }

    interface Clock {
        long nowElapsedMs();
    }

    static final class Item {
        final String id;
        final String kind;
        final String title;
        final String subtitle;
        final String artworkUrl;
        final boolean playable;
        final boolean browsable;
        final long durationMs;
        final String group;

        Item(
            String id,
            String kind,
            String title,
            String subtitle,
            String artworkUrl,
            boolean playable,
            boolean browsable,
            long durationMs,
            String group
        ) {
            this.id = id;
            this.kind = kind;
            this.title = title;
            this.subtitle = subtitle;
            this.artworkUrl = artworkUrl;
            this.playable = playable;
            this.browsable = browsable;
            this.durationMs = Math.max(0L, durationMs);
            this.group = group;
        }

        boolean isTrack() {
            return "track".equals(kind);
        }

        @Nullable
        static Item fromJson(@Nullable JSONObject json) {
            if (json == null) return null;
            String id = json.optString("id", "");
            if (id.isEmpty()) return null;
            return new Item(
                id,
                json.optString("kind", ""),
                stringOrEmpty(json, "title"),
                stringOrEmpty(json, "subtitle"),
                stringOrEmpty(json, "artwork_url"),
                json.optBoolean("playable", false),
                json.optBoolean("browsable", false),
                json.optLong("duration_ms", 0L),
                stringOrEmpty(json, "group")
            );
        }
    }

    static final class Page {
        final Status status;
        final String title;
        final List<Item> items;
        // More children exist after this page (bounded by MAX_CHILDREN).
        final boolean hasMore;

        Page(Status status, String title, List<Item> items, boolean hasMore) {
            this.status = status;
            this.title = title == null ? "" : title;
            this.items = Collections.unmodifiableList(new ArrayList<>(items));
            this.hasMore = hasMore;
        }

        static Page failed(Status status) {
            return new Page(status, "", Collections.emptyList(), false);
        }
    }

    static final class QueueRequest {
        @Nullable
        final String node;
        final List<String> itemIds;
        @Nullable
        final String startItemId;
        final boolean shuffle;

        private QueueRequest(
            @Nullable String node,
            List<String> itemIds,
            @Nullable String startItemId,
            boolean shuffle
        ) {
            this.node = node;
            this.itemIds = Collections.unmodifiableList(new ArrayList<>(itemIds));
            this.startItemId = startItemId;
            this.shuffle = shuffle;
        }

        static QueueRequest forNode(String node, @Nullable String startItemId) {
            return new QueueRequest(node, Collections.emptyList(), startItemId, false);
        }

        // The whole container in random order (the queue endpoint shuffles).
        static QueueRequest forNodeShuffled(String node) {
            return new QueueRequest(node, Collections.emptyList(), null, true);
        }

        static QueueRequest forItems(List<String> itemIds, @Nullable String startItemId) {
            List<String> bounded = itemIds.size() > QUEUE_LIMIT
                ? itemIds.subList(0, QUEUE_LIMIT)
                : itemIds;
            return new QueueRequest(null, bounded, startItemId, false);
        }

        JSONObject toJson(String delivery) throws JSONException {
            JSONObject body = new JSONObject();
            if (node != null) {
                body.put("node", node);
            } else {
                body.put("item_ids", new JSONArray(itemIds));
            }
            if (startItemId != null && !startItemId.isEmpty()) {
                body.put("start_item_id", startItemId);
            }
            if (shuffle) body.put("shuffle", true);
            body.put("delivery", delivery);
            return body;
        }
    }

    static final class Queue {
        final Status status;
        final List<NativeTrack> tracks;
        final int startIndex;
        // The seeded_radio descriptor of a radio or mix, kept for the native
        // refill of phase AA4; null for finite containers.
        @Nullable
        final JSONObject continuation;

        Queue(
            Status status,
            List<NativeTrack> tracks,
            int startIndex,
            @Nullable JSONObject continuation
        ) {
            this.status = status;
            this.tracks = Collections.unmodifiableList(new ArrayList<>(tracks));
            this.startIndex = startIndex;
            this.continuation = continuation;
        }

        static Queue failed(Status status) {
            return new Queue(status, Collections.emptyList(), 0, null);
        }

        boolean isPlayable() {
            return status == Status.OK && !tracks.isEmpty();
        }
    }

    private static final class CachedPage {
        final String title;
        final List<Item> items;
        @Nullable
        final String nextCursor;
        @Nullable
        final String etag;
        long fetchedAtMs;

        CachedPage(
            String title,
            List<Item> items,
            @Nullable String nextCursor,
            @Nullable String etag,
            long fetchedAtMs
        ) {
            this.title = title;
            this.items = items;
            this.nextCursor = nextCursor;
            this.etag = etag;
            this.fetchedAtMs = fetchedAtMs;
        }
    }

    private static final class Fetch {
        final Status status;
        @Nullable
        final CachedPage page;

        Fetch(Status status, @Nullable CachedPage page) {
            this.status = status;
            this.page = page;
        }
    }

    private final DeviceProfileStore store;
    private final DeviceApiClient client;
    private final NetworkState network;
    private final Clock clock;
    private final Map<String, CachedPage> pages = new LinkedHashMap<String, CachedPage>(
        16,
        0.75f,
        true
    ) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, CachedPage> eldest) {
            return size() > CACHE_ENTRIES;
        }
    };
    private final Map<String, Item> knownItems = new LinkedHashMap<String, Item>(
        64,
        0.75f,
        true
    ) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, Item> eldest) {
            return size() > KNOWN_ITEMS;
        }
    };
    @Nullable
    private String unsupportedProfile;
    private long unsupportedUntilMs;

    DeviceLibraryRepository(
        DeviceProfileStore store,
        DeviceApiClient client,
        NetworkState network,
        Clock clock
    ) {
        this.store = store;
        this.client = client;
        this.network = network;
        this.clock = clock;
    }

    // True when a usable device profile exists; no request is made.
    boolean hasProfile() {
        return currentProfile() != null;
    }

    // Children [page * pageSize, (page + 1) * pageSize) of node, bounded by
    // MAX_CHILDREN. A failure after the first API page returns what loaded.
    Page browse(String node, int page, int pageSize) {
        if (page < 0 || pageSize < 1) return Page.failed(Status.NOT_FOUND);
        return browseRange(node, (long) page * (long) pageSize, pageSize);
    }

    // Children [start, start + count) of node, bounded by MAX_CHILDREN, for
    // callers that list rows of their own before the node's children.
    Page browseRange(String node, long start, int count) {
        if (node == null || node.isEmpty() || start < 0 || count < 1) {
            return Page.failed(Status.NOT_FOUND);
        }
        if (start >= MAX_CHILDREN) {
            return new Page(Status.OK, "", Collections.emptyList(), false);
        }
        int end = (int) Math.min(start + (long) count, MAX_CHILDREN);
        List<Item> loaded = new ArrayList<>();
        String title = "";
        String cursor = null;
        boolean more = false;
        int maxSteps = MAX_CHILDREN / API_PAGE_LIMIT + 1;
        for (int step = 0; step < maxSteps; step++) {
            Fetch fetched = fetch(browsePath(node, cursor), step == 0);
            if (fetched.status != Status.OK || fetched.page == null) {
                if (step == 0) return Page.failed(fetched.status);
                more = false;
                break;
            }
            if (step == 0) title = fetched.page.title;
            loaded.addAll(fetched.page.items);
            cursor = fetched.page.nextCursor;
            more = cursor != null;
            if (loaded.size() >= end || cursor == null) break;
        }
        remember(loaded);
        int from = (int) Math.min(start, loaded.size());
        int to = Math.min(end, loaded.size());
        boolean hasMore = to < loaded.size() || (more && to < MAX_CHILDREN);
        return new Page(Status.OK, title, loaded.subList(from, to), hasMore);
    }

    // Local artists, albums and tracks matching query (SEARCH_LIMIT per kind).
    Page search(String query) {
        String trimmed = query == null ? "" : query.trim();
        if (trimmed.length() < MIN_SEARCH_LENGTH) {
            return new Page(Status.OK, trimmed, Collections.emptyList(), false);
        }
        Fetch fetched = fetch(
            SEARCH_PATH + "?q=" + encode(trimmed, false) + "&limit=" + SEARCH_LIMIT,
            false
        );
        if (fetched.status != Status.OK || fetched.page == null) {
            return Page.failed(fetched.status);
        }
        remember(fetched.page.items);
        return new Page(Status.OK, trimmed, fetched.page.items, false);
    }

    // Resolves a container or explicit track ids into native-ready tracks with
    // absolute stream URLs on the profile's server. The stream requests carry
    // the device token (NativeStreamAuthorization), so they need no JS.
    Queue queue(QueueRequest request) {
        DeviceProfileStore.Profile profile = currentProfile();
        if (profile == null) return Queue.failed(Status.SIGNED_OUT);
        if (isMarkedUnsupported(profile)) return Queue.failed(Status.UNSUPPORTED);
        JSONObject body;
        try {
            body = request.toJson(resolveDelivery(profile.deliveryPolicy, network.isUnmetered()));
        } catch (JSONException error) {
            return Queue.failed(Status.NOT_FOUND);
        }
        DeviceApiClient.Result result = client.post(QUEUE_PATH, body);
        Status failure = failureStatus(result, profile, false);
        if (failure != null) return Queue.failed(failure);
        JSONObject json = result.json();
        if (json == null) return Queue.failed(Status.UNAVAILABLE);
        JSONArray rawTracks = json.optJSONArray("tracks");
        int serverStart = json.optInt("start_index", 0);
        List<NativeTrack> tracks = new ArrayList<>();
        int startIndex = 0;
        if (rawTracks != null) {
            for (int index = 0; index < rawTracks.length(); index++) {
                NativeTrack track = queueTrack(rawTracks.optJSONObject(index), profile.serverUrl);
                if (track == null) continue;
                if (index == serverStart) startIndex = tracks.size();
                tracks.add(track);
            }
        }
        if (tracks.isEmpty()) return Queue.failed(Status.NOT_FOUND);
        return new Queue(Status.OK, tracks, startIndex, json.optJSONObject("continuation"));
    }

    // An item this repository listed recently (browse or search), or null.
    @Nullable
    synchronized Item knownItem(String id) {
        return id == null ? null : knownItems.get(id);
    }

    // Drops cached pages and the unsupported-server mark, after a profile
    // change (sign-in, server switch, sign-out).
    synchronized void invalidate() {
        pages.clear();
        knownItems.clear();
        unsupportedProfile = null;
        unsupportedUntilMs = 0L;
    }

    // `auto` resolves on the device, like JS with navigator.connection:
    // original on unmetered networks, balanced on metered ones.
    static String resolveDelivery(@Nullable String policy, boolean unmetered) {
        String normalized = DeviceProfileStore.normalizedDelivery(policy);
        if (!"auto".equals(normalized)) return normalized;
        return unmetered ? "original" : "balanced";
    }

    // An API path or same-server URL made absolute on serverUrl; other hosts
    // keep their URL (the device token is only ever sent to the profile's
    // origin) and anything else is dropped.
    static String absoluteUrl(String serverUrl, @Nullable String url) {
        if (url == null || url.isEmpty()) return "";
        if (url.startsWith("/") && !url.startsWith("//")) return serverUrl + url;
        if (url.startsWith("https://") || url.startsWith("http://")) return url;
        return "";
    }

    static String browsePath(String node, @Nullable String cursor) {
        StringBuilder path = new StringBuilder(BROWSE_PATH)
            .append(encode(node, true))
            .append("?limit=")
            .append(API_PAGE_LIMIT);
        if (cursor != null && !cursor.isEmpty()) {
            path.append("&cursor=").append(encode(cursor, false));
        }
        return path.toString();
    }

    // Percent-encodes everything but unreserved characters (and ':' in node
    // ids). Dots are encoded too, so a query such as "AC..DC" never looks
    // like a path traversal to DeviceApiClient.
    static String encode(String value, boolean keepColon) {
        StringBuilder encoded = new StringBuilder();
        for (byte raw : value.getBytes(StandardCharsets.UTF_8)) {
            int character = raw & 0xFF;
            boolean unreserved =
                (character >= 'A' && character <= 'Z') ||
                (character >= 'a' && character <= 'z') ||
                (character >= '0' && character <= '9') ||
                character == '-' ||
                character == '_' ||
                character == '~' ||
                (keepColon && character == ':');
            if (unreserved) {
                encoded.append((char) character);
            } else {
                encoded.append('%');
                encoded.append(Character.toUpperCase(Character.forDigit(character >> 4, 16)));
                encoded.append(Character.toUpperCase(Character.forDigit(character & 0xF, 16)));
            }
        }
        return encoded.toString();
    }

    @Nullable
    private DeviceProfileStore.Profile currentProfile() {
        DeviceProfileStore.Profile profile = store.current();
        if (profile == null) return null;
        // The device token's expiry is wall-clock time.
        if (profile.isExpired(System.currentTimeMillis())) return null;
        return profile;
    }

    private static String profileKey(DeviceProfileStore.Profile profile) {
        return profile.serverUrl + "#" + profile.tokenId;
    }

    private synchronized boolean isMarkedUnsupported(DeviceProfileStore.Profile profile) {
        return profileKey(profile).equals(unsupportedProfile) &&
            clock.nowElapsedMs() < unsupportedUntilMs;
    }

    private synchronized void markUnsupported(DeviceProfileStore.Profile profile) {
        unsupportedProfile = profileKey(profile);
        unsupportedUntilMs = clock.nowElapsedMs() + UNSUPPORTED_RETRY_MS;
        pages.clear();
    }

    private synchronized void remember(List<Item> items) {
        for (Item item : items) knownItems.put(item.id, item);
    }

    @Nullable
    private synchronized CachedPage cached(String key) {
        return pages.get(key);
    }

    private synchronized void store(String key, CachedPage page) {
        pages.put(key, page);
    }

    private synchronized void dropCache() {
        pages.clear();
        knownItems.clear();
    }

    private Fetch fetch(String path, boolean isEntryPoint) {
        DeviceProfileStore.Profile profile = currentProfile();
        if (profile == null) return new Fetch(Status.SIGNED_OUT, null);
        if (isMarkedUnsupported(profile)) return new Fetch(Status.UNSUPPORTED, null);
        String key = profileKey(profile) + " " + path;
        CachedPage cached = cached(key);
        long now = clock.nowElapsedMs();
        if (cached != null && now - cached.fetchedAtMs < FRESH_MS) {
            return new Fetch(Status.OK, cached);
        }
        DeviceApiClient.Result result = client.get(path, cached == null ? null : cached.etag);
        if (result.outcome == DeviceApiClient.Outcome.NOT_MODIFIED) {
            if (cached == null) return new Fetch(Status.UNAVAILABLE, null);
            synchronized (this) {
                cached.fetchedAtMs = now;
            }
            return new Fetch(Status.OK, cached);
        }
        Status failure = failureStatus(result, profile, isEntryPoint && path.startsWith(BROWSE_PATH + "root?"));
        if (failure != null) {
            // A network or server failure serves the last copy, if any.
            if (cached != null && failure == Status.UNAVAILABLE) {
                return new Fetch(Status.OK, cached);
            }
            return new Fetch(failure, null);
        }
        CachedPage page = parsePage(result, now);
        if (page == null) {
            return cached != null ? new Fetch(Status.OK, cached) : new Fetch(Status.UNAVAILABLE, null);
        }
        store(key, page);
        return new Fetch(Status.OK, page);
    }

    // Null when the result is a usable 2xx answer, else the status it means.
    @Nullable
    private Status failureStatus(
        DeviceApiClient.Result result,
        DeviceProfileStore.Profile profile,
        boolean isRoot
    ) {
        switch (result.outcome) {
            case OK:
                return null;
            case NO_PROFILE:
                return Status.SIGNED_OUT;
            case UNAUTHORIZED:
                // DeviceApiClient already cleared the profile.
                dropCache();
                return Status.SIGNED_OUT;
            case FORBIDDEN:
                // Not a device token, or not a Crate account: the listener has
                // to sign in again on the phone.
                return Status.UNSUPPORTED;
            case HTTP_ERROR:
                if (result.status == 404) {
                    if (isRoot || isMissingRoute(result.body)) {
                        markUnsupported(profile);
                        return Status.UNSUPPORTED;
                    }
                    return Status.NOT_FOUND;
                }
                if (result.status == 400 || result.status == 422) return Status.NOT_FOUND;
                return Status.UNAVAILABLE;
            case NOT_MODIFIED:
            case NETWORK_ERROR:
            default:
                return Status.UNAVAILABLE;
        }
    }

    // FastAPI's own 404 for a route it does not have ({"detail":"Not Found"}),
    // as opposed to the device API's "Node not found" or "Album not found".
    static boolean isMissingRoute(@Nullable String body) {
        if (body == null || body.isEmpty()) return true;
        try {
            return "Not Found".equals(new JSONObject(body).optString("detail", ""));
        } catch (JSONException error) {
            return true;
        }
    }

    @Nullable
    private static CachedPage parsePage(DeviceApiClient.Result result, long now) {
        JSONObject json = result.json();
        if (json == null) return null;
        JSONArray rawItems = json.optJSONArray("items");
        List<Item> items = new ArrayList<>();
        if (rawItems != null) {
            for (int index = 0; index < rawItems.length(); index++) {
                Item item = Item.fromJson(rawItems.optJSONObject(index));
                if (item != null) items.add(item);
            }
        }
        String next = json.isNull("next_cursor") ? null : json.optString("next_cursor", "");
        return new CachedPage(
            json.optString("title", ""),
            Collections.unmodifiableList(items),
            next == null || next.isEmpty() ? null : next,
            result.etag,
            now
        );
    }

    @Nullable
    private static NativeTrack queueTrack(@Nullable JSONObject raw, String serverUrl) {
        if (raw == null) return null;
        String url = absoluteUrl(serverUrl, raw.optString("url", ""));
        if (url.isEmpty()) return null;
        return new NativeTrack(
            raw.optString("id", ""),
            raw.optString("entityUid", ""),
            url,
            "",
            stringOrEmpty(raw, "title"),
            stringOrEmpty(raw, "artist"),
            stringOrEmpty(raw, "album"),
            absoluteUrl(serverUrl, stringOrEmpty(raw, "artwork")),
            "",
            raw.isNull("durationMs") ? 0L : raw.optLong("durationMs", 0L),
            null
        );
    }

    private static String stringOrEmpty(JSONObject json, String key) {
        if (!json.has(key) || json.isNull(key)) return "";
        return json.optString(key, "");
    }
}
