package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.IOException;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Deque;
import java.util.List;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class DeviceLibraryRepositoryTest {
    static final String SERVER = "https://api.example";
    static final String ALBUM = "album:0b9f1c53-7d3e-4a8e-9a55-3f5e2b1c9d01";
    static final String TRACK_A = "track:6f1c2d3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f";

    // Answers queued responses in order and records every request.
    static final class ScriptedTransport implements DeviceApiClient.Transport {
        final List<DeviceApiClient.Request> requests = new ArrayList<>();
        final Deque<Object> answers = new ArrayDeque<>();

        ScriptedTransport answer(int status, String body) {
            answers.add(new DeviceApiClient.Response(status, body));
            return this;
        }

        ScriptedTransport answer(int status, String body, String etag) {
            answers.add(new DeviceApiClient.Response(status, body, etag));
            return this;
        }

        ScriptedTransport fail() {
            answers.add(new IOException("offline"));
            return this;
        }

        @Override
        public DeviceApiClient.Response execute(DeviceApiClient.Request request) throws IOException {
            requests.add(request);
            Object next = answers.isEmpty()
                ? new DeviceApiClient.Response(500, "")
                : answers.removeFirst();
            if (next instanceof IOException) throw (IOException) next;
            return (DeviceApiClient.Response) next;
        }

        DeviceApiClient.Request last() {
            return requests.get(requests.size() - 1);
        }
    }

    static String page(String node, String title, int from, int count, String nextCursor) throws Exception {
        JSONArray items = new JSONArray();
        for (int index = from; index < from + count; index++) {
            items.put(new JSONObject()
                .put("id", "album:" + index)
                .put("kind", "album")
                .put("title", "Album " + index)
                .put("subtitle", "Artist")
                .put("artwork_url", "/api/albums/" + index + "/cover?size=512")
                .put("playable", true)
                .put("browsable", true));
        }
        return new JSONObject()
            .put("node", node)
            .put("title", title)
            .put("items", items)
            .put("next_cursor", nextCursor == null ? JSONObject.NULL : nextCursor)
            .toString();
    }

    final ScriptedTransport transport = new ScriptedTransport();
    DeviceProfileStore store;
    DeviceLibraryRepository repository;
    long elapsed = 1_000L;
    boolean unmetered = true;

    @Before
    public void setUp() throws Exception {
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile(SERVER + "/", "crv_device"));
        repository = new DeviceLibraryRepository(
            store,
            new DeviceApiClient(store, transport, () -> 0L),
            () -> unmetered,
            () -> elapsed
        );
    }

    @Test
    public void mapsMediaPagesOntoApiCursors() throws Exception {
        transport
            .answer(200, page("albums", "Albums", 0, 100, "c1"))
            .answer(200, page("albums", "Albums", 100, 100, "c2"))
            .answer(200, page("albums", "Albums", 200, 30, null));

        DeviceLibraryRepository.Page second = repository.browse("albums", 1, 60);

        assertEquals(DeviceLibraryRepository.Status.OK, second.status);
        assertEquals("Albums", second.title);
        assertEquals(60, second.items.size());
        assertEquals("album:60", second.items.get(0).id);
        assertEquals("album:119", second.items.get(59).id);
        assertTrue(second.hasMore);
        assertEquals(2, transport.requests.size());
        assertEquals(SERVER + "/api/me/device/browse/albums?limit=100", transport.requests.get(0).url);
        assertEquals(
            SERVER + "/api/me/device/browse/albums?limit=100&cursor=c1",
            transport.requests.get(1).url
        );

        // The last page reuses the cached first two API pages.
        DeviceLibraryRepository.Page last = repository.browse("albums", 3, 60);
        assertEquals(50, last.items.size());
        assertEquals("album:180", last.items.get(0).id);
        assertFalse(last.hasMore);
        assertEquals(3, transport.requests.size());
        assertEquals(
            SERVER + "/api/me/device/browse/albums?limit=100&cursor=c2",
            transport.last().url
        );
    }

    @Test
    public void boundsAnUnpagedBrowserAtMaxChildren() throws Exception {
        for (int index = 0; index < 10; index++) {
            transport.answer(200, page("liked", "Liked", index * 100, 100, "c" + (index + 1)));
        }

        DeviceLibraryRepository.Page all = repository.browse("liked", 0, Integer.MAX_VALUE);

        assertEquals(DeviceLibraryRepository.MAX_CHILDREN, all.items.size());
        assertEquals(5, transport.requests.size());
        assertTrue(repository.browse("liked", 1, DeviceLibraryRepository.MAX_CHILDREN).items.isEmpty());
    }

    @Test
    public void servesFreshPagesFromMemoryAndRevalidatesWithTheEtag() throws Exception {
        transport
            .answer(200, page("home", "Home", 0, 3, null), "\"v1\"")
            .answer(304, "", "\"v1\"");

        assertEquals(3, repository.browse("home", 0, 20).items.size());
        assertEquals(3, repository.browse("home", 0, 20).items.size());
        assertEquals(1, transport.requests.size());
        assertNull(transport.requests.get(0).headers.get("If-None-Match"));

        elapsed += DeviceLibraryRepository.FRESH_MS;
        DeviceLibraryRepository.Page revalidated = repository.browse("home", 0, 20);

        assertEquals(3, revalidated.items.size());
        assertEquals(2, transport.requests.size());
        assertEquals("\"v1\"", transport.last().headers.get("If-None-Match"));
    }

    @Test
    public void servesTheStaleCopyWhenTheNetworkFails() throws Exception {
        transport.answer(200, page("home", "Home", 0, 2, null), "\"v1\"").fail();
        repository.browse("home", 0, 20);
        elapsed += DeviceLibraryRepository.FRESH_MS;

        DeviceLibraryRepository.Page stale = repository.browse("home", 0, 20);

        assertEquals(DeviceLibraryRepository.Status.OK, stale.status);
        assertEquals(2, stale.items.size());
        transport.fail();
        assertEquals(
            DeviceLibraryRepository.Status.UNAVAILABLE,
            repository.browse("radio", 0, 20).status
        );
    }

    @Test
    public void signedOutMakesNoRequest() {
        store.clear(DeviceProfileStore.ClearReason.CLEARED);

        assertFalse(repository.hasProfile());
        assertEquals(DeviceLibraryRepository.Status.SIGNED_OUT, repository.browse("root", 0, 4).status);
        assertEquals(DeviceLibraryRepository.Status.SIGNED_OUT, repository.search("abba").status);
        assertEquals(
            DeviceLibraryRepository.Status.SIGNED_OUT,
            repository.queue(DeviceLibraryRepository.QueueRequest.forNode(ALBUM, null)).status
        );
        assertTrue(transport.requests.isEmpty());
    }

    @Test
    public void unauthorizedClearsTheProfileAndSignsOut() {
        transport.answer(401, "{\"detail\":\"Not authenticated\"}");

        assertEquals(DeviceLibraryRepository.Status.SIGNED_OUT, repository.browse("root", 0, 4).status);
        assertNull(store.current());
        assertEquals(DeviceLibraryRepository.Status.SIGNED_OUT, repository.browse("root", 0, 4).status);
        assertEquals(1, transport.requests.size());
    }

    @Test
    public void anOldServerIsRememberedInsteadOfRetried() throws Exception {
        transport.answer(404, "{\"detail\":\"Not Found\"}");

        assertEquals(DeviceLibraryRepository.Status.UNSUPPORTED, repository.browse("root", 0, 4).status);
        assertEquals(DeviceLibraryRepository.Status.UNSUPPORTED, repository.browse("root", 0, 4).status);
        assertEquals(DeviceLibraryRepository.Status.UNSUPPORTED, repository.browse("home", 0, 4).status);
        assertEquals(1, transport.requests.size());

        elapsed += DeviceLibraryRepository.UNSUPPORTED_RETRY_MS;
        transport.answer(404, "{\"detail\":\"Not Found\"}");
        repository.browse("root", 0, 4);
        assertEquals(2, transport.requests.size());

        // A new profile (sign-in on the phone) clears the mark.
        repository.invalidate();
        transport.answer(200, page("root", "Crate", 0, 3, null));
        assertEquals(DeviceLibraryRepository.Status.OK, repository.browse("root", 0, 4).status);
    }

    @Test
    public void aMissingContainerIsNotAnOldServer() {
        transport
            .answer(404, "{\"detail\":\"Album not found\"}")
            .answer(400, "{\"detail\":\"Invalid cursor for this node\"}");

        assertEquals(DeviceLibraryRepository.Status.NOT_FOUND, repository.browse(ALBUM, 0, 20).status);
        assertEquals(DeviceLibraryRepository.Status.NOT_FOUND, repository.browse("albums", 0, 20).status);
        assertTrue(DeviceLibraryRepository.isMissingRoute("{\"detail\":\"Not Found\"}"));
        assertFalse(DeviceLibraryRepository.isMissingRoute("{\"detail\":\"Node not found\"}"));
    }

    @Test
    public void encodesNodesCursorsAndQueries() throws Exception {
        transport
            .answer(200, page(ALBUM, "Album", 0, 1, null))
            .answer(200, page("search", "ac..dc", 0, 2, null));

        repository.browse("station:artist:7", 0, 10);
        assertEquals(
            SERVER + "/api/me/device/browse/station:artist:7?limit=100",
            transport.requests.get(0).url
        );
        DeviceLibraryRepository.Page found = repository.search("  AC..DC / x ");
        assertEquals(DeviceLibraryRepository.Status.OK, found.status);
        assertEquals(
            SERVER + "/api/me/device/search?q=AC%2E%2EDC%20%2F%20x&limit=20",
            transport.last().url
        );
        assertNotNull(repository.knownItem("album:1"));
        // A one-character query never reaches the server.
        assertTrue(repository.search("a").items.isEmpty());
        assertEquals(2, transport.requests.size());
    }

    @Test
    public void resolvesAQueueWithAbsoluteUrlsAndTheDeliveryPreference() throws Exception {
        JSONArray tracks = new JSONArray()
            .put(new JSONObject()
                .put("id", "t1")
                .put("entityUid", "uid-1")
                .put("url", "/api/tracks/by-entity/uid-1/stream")
                .put("title", "One")
                .put("artist", "Artist")
                .put("album", JSONObject.NULL)
                .put("artwork", "/api/albums/by-entity/a/cover?size=512")
                .put("durationMs", 201_000))
            .put(new JSONObject()
                .put("id", "t2")
                .put("entityUid", "uid-2")
                .put("url", "")
                .put("title", "Unplayable"))
            .put(new JSONObject()
                .put("id", "t3")
                .put("entityUid", "uid-3")
                .put("url", "/api/tracks/by-entity/uid-3/stream?delivery=balanced")
                .put("title", "Three")
                .put("artist", "Artist")
                .put("durationMs", JSONObject.NULL));
        transport.answer(200, new JSONObject()
            .put("tracks", tracks)
            .put("start_index", 2)
            .put("continuation", new JSONObject().put("kind", "seeded_radio"))
            .toString());
        // The stored profile asks for balanced.
        DeviceLibraryRepository.Queue queue = repository.queue(
            DeviceLibraryRepository.QueueRequest.forNode(ALBUM, TRACK_A)
        );

        assertEquals(DeviceLibraryRepository.Status.OK, queue.status);
        assertEquals(2, queue.tracks.size());
        assertEquals(1, queue.startIndex);
        assertEquals(SERVER + "/api/tracks/by-entity/uid-1/stream", queue.tracks.get(0).url);
        assertEquals("uid-1", queue.tracks.get(0).entityUid);
        assertEquals("", queue.tracks.get(0).authorization);
        assertEquals("", queue.tracks.get(0).album);
        assertEquals(SERVER + "/api/albums/by-entity/a/cover?size=512", queue.tracks.get(0).artwork);
        assertEquals(201_000L, queue.tracks.get(0).durationMs);
        assertEquals(0L, queue.tracks.get(1).durationMs);
        assertNotNull(queue.continuation);

        DeviceApiClient.Request request = transport.last();
        assertEquals("POST", request.method);
        assertEquals(SERVER + "/api/me/device/queue", request.url);
        JSONObject body = new JSONObject(request.body);
        assertEquals(ALBUM, body.getString("node"));
        assertEquals(TRACK_A, body.getString("start_item_id"));
        assertEquals("balanced", body.getString("delivery"));
        assertFalse(body.has("item_ids"));
    }

    @Test
    public void sendsExplicitTrackIdsBoundedByTheQueueLimit() throws Exception {
        List<String> ids = new ArrayList<>();
        for (int index = 0; index < 600; index++) ids.add("track:" + index);
        transport.answer(200, "{\"tracks\":[],\"start_index\":0,\"continuation\":null}");

        DeviceLibraryRepository.Queue empty = repository.queue(
            DeviceLibraryRepository.QueueRequest.forItems(ids, "track:3")
        );

        assertEquals(DeviceLibraryRepository.Status.NOT_FOUND, empty.status);
        JSONObject body = new JSONObject(transport.last().body);
        assertEquals(DeviceLibraryRepository.QUEUE_LIMIT, body.getJSONArray("item_ids").length());
        assertEquals("track:3", body.getString("start_item_id"));
        assertFalse(body.has("node"));
    }

    @Test
    public void queueFailuresMapToStatuses() {
        transport
            .answer(404, "{\"detail\":\"Album not found\"}")
            .answer(409, "{\"detail\":\"Radio session is busy\"}")
            .answer(403, "{\"detail\":\"forbidden\"}")
            .fail();
        DeviceLibraryRepository.QueueRequest request =
            DeviceLibraryRepository.QueueRequest.forNode(ALBUM, null);

        assertEquals(DeviceLibraryRepository.Status.NOT_FOUND, repository.queue(request).status);
        assertEquals(DeviceLibraryRepository.Status.UNAVAILABLE, repository.queue(request).status);
        assertEquals(DeviceLibraryRepository.Status.UNSUPPORTED, repository.queue(request).status);
        assertEquals(DeviceLibraryRepository.Status.UNAVAILABLE, repository.queue(request).status);
    }

    @Test
    public void resolvesAutoDeliveryFromTheNetwork() {
        assertEquals("original", DeviceLibraryRepository.resolveDelivery("auto", true));
        assertEquals("balanced", DeviceLibraryRepository.resolveDelivery("auto", false));
        assertEquals("data_saver", DeviceLibraryRepository.resolveDelivery("data_saver", true));
        assertEquals("original", DeviceLibraryRepository.resolveDelivery("bogus", true));
    }

    @Test
    public void absoluteUrlsStayOnKnownSchemes() {
        assertEquals(SERVER + "/api/x", DeviceLibraryRepository.absoluteUrl(SERVER, "/api/x"));
        assertEquals("", DeviceLibraryRepository.absoluteUrl(SERVER, "//evil.example/x"));
        assertEquals("", DeviceLibraryRepository.absoluteUrl(SERVER, "javascript:alert(1)"));
        assertEquals("https://cdn.example/a", DeviceLibraryRepository.absoluteUrl(SERVER, "https://cdn.example/a"));
        assertEquals(
            Arrays.asList("%3A", "a:b"),
            Arrays.asList(
                DeviceLibraryRepository.encode(":", false),
                DeviceLibraryRepository.encode("a:b", true)
            )
        );
    }
}
