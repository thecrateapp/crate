package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import com.google.android.gms.cast.MediaMetadata;
import com.google.android.gms.cast.MediaQueueItem;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Map;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class CastArtworkClientTest {
    private static final String SERVER = "https://api.example";
    private static final String ENTITY = "0b6f6a4e-3b1c-4c55-9a43-2f1e5d0c7a11";

    private final List<DeviceApiClient.Request> apiRequests = new ArrayList<>();
    private DeviceApiClient.Response apiResponse;
    private IOException apiFailure;
    private DeviceProfileStore store;
    private CastArtworkClient client;

    @Before
    public void setUp() throws Exception {
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile(SERVER, "crv_device"));
        apiResponse = null;
        DeviceApiClient api = new DeviceApiClient(
            store,
            request -> {
                apiRequests.add(request);
                if (apiFailure != null) throw apiFailure;
                return apiResponse == null ? echoTickets(request) : apiResponse;
            },
            () -> 0L
        );
        client = new CastArtworkClient(api);
    }

    // Answers like the server: one ticket per target, "t:<path>".
    private static DeviceApiClient.Response echoTickets(DeviceApiClient.Request request) {
        try {
            JSONArray targets = new JSONObject(request.body).getJSONArray("targets");
            JSONArray tickets = new JSONArray();
            for (int index = 0; index < targets.length(); index++) {
                JSONObject target = targets.getJSONObject(index);
                tickets.put(
                    new JSONObject()
                        .put("audience", target.getString("audience"))
                        .put("path", target.getString("path"))
                        .put("ticket", "t:" + target.getString("path"))
                        .put("expires_at", "2030-01-01T00:00:00Z")
                );
            }
            return new DeviceApiClient.Response(200, new JSONObject().put("tickets", tickets).toString());
        } catch (Exception error) {
            throw new AssertionError(error);
        }
    }

    @Test
    public void acceptsOnlyTheDeviceTokensArtworkRoutesOnItsServer() {
        assertEquals("/api/albums/12/cover", CastArtworkClient.artworkPath(SERVER + "/api/albums/12/cover?size=512", SERVER));
        assertEquals(
            "/api/albums/by-entity/" + ENTITY + "/cover",
            CastArtworkClient.artworkPath(SERVER + "/api/albums/by-entity/" + ENTITY + "/cover", SERVER)
        );
        assertEquals(
            "/api/catalog/albums/global-album-1/cover",
            CastArtworkClient.artworkPath(SERVER + "/api/catalog/albums/global-album-1/cover", SERVER)
        );
        assertEquals("/api/artists/7/photo", CastArtworkClient.artworkPath(SERVER + "/api/artists/7/photo", SERVER));
        assertEquals(
            "/api/albums/12/cover",
            CastArtworkClient.artworkPath("HTTPS://API.example:443/api/albums/12/cover", SERVER)
        );

        // Another origin, or a route the device token cannot open.
        assertNull(CastArtworkClient.artworkPath("https://cdn.example/api/albums/12/cover", SERVER));
        assertNull(CastArtworkClient.artworkPath("http://api.example/api/albums/12/cover", SERVER));
        assertNull(CastArtworkClient.artworkPath(SERVER + ":8443/api/albums/12/cover", SERVER));
        assertNull(CastArtworkClient.artworkPath(SERVER + "/api/users/7/avatar", SERVER));
        assertNull(CastArtworkClient.artworkPath(SERVER + "/api/albums/12/cover/extra", SERVER));
        assertNull(CastArtworkClient.artworkPath(SERVER + "/api/albums/by-entity/../cover", SERVER));
        assertNull(CastArtworkClient.artworkPath(SERVER + "/api/albums/by-entity/a%3Fb/cover", SERVER));
        assertNull(CastArtworkClient.artworkPath("file:///data/cover.jpg", SERVER));
        assertNull(CastArtworkClient.artworkPath("", SERVER));
        assertNull(CastArtworkClient.artworkPath(SERVER + "/api/albums/12/cover", null));
    }

    @Test
    public void mintsEveryCoverInOneRequestWithTheDeviceToken() throws Exception {
        String first = SERVER + "/api/albums/1/cover?size=512";
        String sameCover = SERVER + "/api/albums/1/cover?size=256";
        String second = SERVER + "/api/albums/by-entity/" + ENTITY + "/cover";
        String foreign = "https://cdn.example/cover.jpg";

        Map<String, String> tickets = client.request(Arrays.asList(first, sameCover, second, foreign, first));

        assertEquals(1, apiRequests.size());
        DeviceApiClient.Request request = apiRequests.get(0);
        assertEquals("POST", request.method);
        assertEquals(SERVER + "/api/auth/media-access", request.url);
        assertEquals("Bearer crv_device", request.headers.get("Authorization"));
        JSONArray targets = new JSONObject(request.body).getJSONArray("targets");
        assertEquals(2, targets.length());
        assertEquals("artwork", targets.getJSONObject(0).getString("audience"));
        assertEquals("/api/albums/1/cover", targets.getJSONObject(0).getString("path"));
        assertEquals("/api/albums/by-entity/" + ENTITY + "/cover", targets.getJSONObject(1).getString("path"));

        assertEquals("t:/api/albums/1/cover", tickets.get(first));
        assertEquals("t:/api/albums/1/cover", tickets.get(sameCover));
        assertEquals("t:/api/albums/by-entity/" + ENTITY + "/cover", tickets.get(second));
        assertNull(tickets.get(foreign));
    }

    @Test
    public void staysWithinTheServersTargetLimit() throws Exception {
        List<String> urls = new ArrayList<>();
        for (int album = 1; album <= CastArtworkClient.MAX_TARGETS + 10; album++) {
            urls.add(SERVER + "/api/albums/" + album + "/cover");
        }

        Map<String, String> tickets = client.request(urls);

        JSONArray targets = new JSONObject(apiRequests.get(0).body).getJSONArray("targets");
        assertEquals(CastArtworkClient.MAX_TARGETS, targets.length());
        assertEquals(CastArtworkClient.MAX_TARGETS, tickets.size());
        assertNull(tickets.get(urls.get(urls.size() - 1)));
    }

    @Test
    public void skipsTheNetworkWhenNothingCanBeTicketed() {
        assertTrue(client.request(Arrays.asList("https://cdn.example/a.jpg", "")).isEmpty());
        assertTrue(client.request(Collections.emptyList()).isEmpty());
        assertTrue(apiRequests.isEmpty());
    }

    @Test
    public void answersWithoutTicketsOnAnyFailure() {
        List<String> urls = Collections.singletonList(SERVER + "/api/albums/1/cover");

        apiFailure = new IOException("offline");
        assertTrue(client.request(urls).isEmpty());

        apiFailure = null;
        apiResponse = new DeviceApiClient.Response(403, "{\"detail\":\"no\"}");
        assertTrue(client.request(urls).isEmpty());

        apiResponse = new DeviceApiClient.Response(503, "");
        assertTrue(client.request(urls).isEmpty());

        apiResponse = new DeviceApiClient.Response(200, "not json");
        assertTrue(client.request(urls).isEmpty());

        // A ticket for another audience or path is never used.
        apiResponse = new DeviceApiClient.Response(
            200,
            "{\"tickets\":[{\"audience\":\"stream\",\"path\":\"/api/albums/1/cover\",\"ticket\":\"x\"},"
                + "{\"audience\":\"artwork\",\"path\":\"/api/albums/2/cover\",\"ticket\":\"y\"}]}"
        );
        assertTrue(client.request(urls).isEmpty());
    }

    @Test
    public void asksNothingWithoutADeviceProfile() {
        store.clearIfToken("crv_device", DeviceProfileStore.ClearReason.UNAUTHORIZED);

        assertTrue(client.request(Collections.singletonList(SERVER + "/api/albums/1/cover")).isEmpty());
        assertTrue(apiRequests.isEmpty());
    }

    @Test
    public void buildsTheReceiverUrlOnTheStreamOriginWithTheTicket() {
        assertEquals(
            "https://cast.example/api/albums/1/cover?size=512&media_ticket=abc",
            CastArtworkClient.receiverUrl(
                SERVER + "/api/albums/1/cover?size=512&media_ticket=old&token=jwt",
                "https://cast.example/api/cast/stream/t1",
                "abc"
            )
        );
        // Without a usable stream URL the artwork keeps its own origin.
        assertEquals(
            SERVER + "/api/albums/1/cover?media_ticket=abc",
            CastArtworkClient.receiverUrl(SERVER + "/api/albums/1/cover", "", "abc")
        );
        assertNull(CastArtworkClient.receiverUrl(SERVER + "/api/albums/1/cover", "", ""));
        assertNull(CastArtworkClient.receiverUrl("file:///cover.jpg", "", "abc"));
    }

    @Test
    public void receiverItemsCarryTheirArtwork() {
        CastQueueWindowPlanner.Target target = new CastQueueWindowPlanner.Target(1, "b");
        CastTicketClient.Media media = new CastTicketClient.Media(
            "https://cast.example/api/cast/stream/t1",
            "audio/mpeg",
            "Title",
            "Artist",
            "Album",
            180_000L,
            3_600_000L
        );
        String artworkUrl = "https://cast.example/api/albums/1/cover?media_ticket=abc";

        MediaQueueItem withArtwork = RemoteCastReceiverQueue.buildItem(
            new CastQueueRefill.WindowEntry(target, media, "r1", artworkUrl)
        );
        MediaQueueItem withoutArtwork = RemoteCastReceiverQueue.buildItem(
            new CastQueueRefill.WindowEntry(target, media, "r1")
        );

        MediaMetadata metadata = withArtwork.getMedia().getMetadata();
        assertEquals(1, metadata.getImages().size());
        assertEquals(artworkUrl, metadata.getImages().get(0).getUrl().toString());
        assertTrue(withoutArtwork.getMedia().getMetadata().getImages().isEmpty());
    }
}
