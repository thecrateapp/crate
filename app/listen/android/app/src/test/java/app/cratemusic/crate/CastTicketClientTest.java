package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;

import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class CastTicketClientTest {
    private static final String ENTITY = "0b6f6a4e-3b1c-4c55-9a43-2f1e5d0c7a11";
    private static final String TICKET_JSON =
        "{\"stream_url\":\"https://cast.example/api/cast/stream/t1\","
            + "\"metadata_url\":\"https://api.example/api/cast/media/t1\","
            + "\"expires_at\":\"2030-01-01T00:00:00Z\",\"delivery_policy\":\"receiver_safe\"}";
    private static final String MEDIA_JSON =
        "{\"stream_url\":\"https://cast.example/api/cast/stream/t1\",\"title\":\"Server Title\","
            + "\"artist\":\"Server Artist\",\"album\":\"Server Album\",\"duration_ms\":185000,"
            + "\"content_type\":\"audio/mp4\"}";

    private final List<DeviceApiClient.Request> apiRequests = new ArrayList<>();
    private final List<String> metadataUrls = new ArrayList<>();
    private DeviceApiClient.Response apiResponse = new DeviceApiClient.Response(200, TICKET_JSON);
    private DeviceApiClient.Response metadataResponse = new DeviceApiClient.Response(200, MEDIA_JSON);
    private IOException apiFailure;
    private DeviceProfileStore store;
    private CastTicketClient client;

    private static NativeTrack track(String entityUid, String url) {
        return new NativeTrack(
            "queue-id",
            entityUid,
            url,
            "",
            "Local Title",
            "Local Artist",
            "Local Album",
            "",
            "",
            200_000L,
            null
        );
    }

    @Before
    public void setUp() throws Exception {
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile("https://api.example", "crv_device"));
        DeviceApiClient api = new DeviceApiClient(
            store,
            request -> {
                apiRequests.add(request);
                if (apiFailure != null) throw apiFailure;
                return apiResponse;
            },
            () -> 0L
        );
        client = new CastTicketClient(
            api,
            url -> {
                metadataUrls.add(url);
                return metadataResponse;
            },
            () -> 1_000L
        );
    }

    @Test
    public void buildsAnHourLongTicketRequestFromTheBestLibraryReference() throws Exception {
        JSONObject byEntity = CastTicketClient.buildRequestBody(
            track(ENTITY, "https://api.example/api/tracks/9/stream")
        );
        assertEquals(ENTITY, byEntity.getString("track_entity_uid"));
        assertFalse(byEntity.has("track_id"));
        assertEquals(3600, byEntity.getInt("expires_in_seconds"));
        assertEquals("google_cast", byEntity.getString("purpose"));
        assertEquals("google-cast:default", byEntity.getString("target_device_id"));
        assertEquals("auto", byEntity.getString("delivery"));
        assertEquals("mp3", byEntity.getJSONObject("receiver_capabilities").getJSONArray("formats").getString(0));

        JSONObject byId = CastTicketClient.buildRequestBody(
            track("", "https://api.example/api/tracks/9/stream?delivery=balanced")
        );
        assertEquals(9, byId.getLong("track_id"));

        JSONObject byEntityUrl = CastTicketClient.buildRequestBody(
            track("", "https://api.example/api/tracks/by-entity/" + ENTITY + "/stream")
        );
        assertEquals(ENTITY, byEntityUrl.getString("track_entity_uid"));

        JSONObject byPath = CastTicketClient.buildRequestBody(
            track("", "https://api.example/api/stream/Artist/Album%20One/01%20Song.flac")
        );
        assertEquals("Artist/Album One/01 Song.flac", byPath.getString("track_path"));
    }

    @Test
    public void refusesTracksWithoutAServerReference() {
        assertNull(CastTicketClient.buildRequestBody(track("", "")));
        assertNull(CastTicketClient.buildRequestBody(track("", "file:///data/offline/song.flac")));
        assertNull(
            CastTicketClient.buildRequestBody(
                track("", "https://api.example/api/catalog/tracks/global-1/stream")
            )
        );
        assertNull(CastTicketClient.buildRequestBody(track("not-a-uuid", "")));
    }

    @Test
    public void requestsTheTicketWithTheDeviceTokenAndReadsMetadataWithoutIt() throws Exception {
        CastTicketClient.Result result = client.request(
            track(ENTITY, "https://api.example/api/tracks/9/stream")
        );

        assertEquals(CastTicketClient.Outcome.OK, result.outcome);
        assertEquals(1, apiRequests.size());
        DeviceApiClient.Request ticketRequest = apiRequests.get(0);
        assertEquals("POST", ticketRequest.method);
        assertEquals("https://api.example/api/me/cast/tickets", ticketRequest.url);
        assertEquals("Bearer crv_device", ticketRequest.headers.get("Authorization"));
        assertEquals(3600, new JSONObject(ticketRequest.body).getInt("expires_in_seconds"));
        assertEquals(1, metadataUrls.size());
        assertEquals("https://api.example/api/cast/media/t1", metadataUrls.get(0));

        CastTicketClient.Media media = result.media;
        assertNotNull(media);
        assertEquals("https://cast.example/api/cast/stream/t1", media.streamUrl);
        assertEquals("audio/mp4", media.contentType);
        assertEquals("Server Title", media.title);
        assertEquals(185_000L, media.durationMs);
        assertEquals(1_000L + 3_600_000L, media.expiresAtMs);
    }

    @Test
    public void keepsTheDeviceTokenOutOfTheMetadataRequest() throws Exception {
        List<DeviceApiClient.Request> sent = new ArrayList<>();
        CastTicketClient.MetadataTransport transport = CastTicketClient.httpMetadataTransport(request -> {
            sent.add(request);
            return new DeviceApiClient.Response(200, MEDIA_JSON);
        });

        transport.get("https://api.example/api/cast/media/t1");

        assertEquals("GET", sent.get(0).method);
        assertFalse(sent.get(0).headers.containsKey("Authorization"));
        assertEquals("application/json", sent.get(0).headers.get("Accept"));
    }

    @Test
    public void fallsBackToLocalMetadataWhenTheServerOmitsIt() {
        metadataResponse = new DeviceApiClient.Response(200, "{\"stream_url\":\"\"}");

        CastTicketClient.Media media = client.request(track(ENTITY, "")).media;

        assertEquals("https://cast.example/api/cast/stream/t1", media.streamUrl);
        assertEquals("audio/mpeg", media.contentType);
        assertEquals("Local Title", media.title);
        assertEquals("Local Album", media.album);
        assertEquals(200_000L, media.durationMs);
    }

    @Test
    public void clearsTheProfileAndStopsOn401() {
        apiResponse = new DeviceApiClient.Response(401, "{\"detail\":\"Not authenticated\"}");

        assertEquals(CastTicketClient.Outcome.NO_PROFILE, client.request(track(ENTITY, "")).outcome);
        assertNull(store.current());
        assertEquals(CastTicketClient.Outcome.NO_PROFILE, client.request(track(ENTITY, "")).outcome);
        assertEquals(1, apiRequests.size());
        assertTrue(metadataUrls.isEmpty());
    }

    @Test
    public void classifiesRetryableAndPermanentFailures() {
        NativeTrack castable = track(ENTITY, "");

        apiFailure = new IOException("offline");
        assertEquals(CastTicketClient.Outcome.RETRY, client.request(castable).outcome);
        apiFailure = null;

        apiResponse = new DeviceApiClient.Response(503, "");
        assertEquals(CastTicketClient.Outcome.RETRY, client.request(castable).outcome);

        apiResponse = new DeviceApiClient.Response(404, "{\"detail\":\"Track not found\"}");
        assertEquals(CastTicketClient.Outcome.UNAVAILABLE, client.request(castable).outcome);

        apiResponse = new DeviceApiClient.Response(403, "");
        assertEquals(CastTicketClient.Outcome.UNAVAILABLE, client.request(castable).outcome);

        apiResponse = new DeviceApiClient.Response(200, "{\"stream_url\":\"/relative\"}");
        assertEquals(CastTicketClient.Outcome.RETRY, client.request(castable).outcome);

        apiResponse = new DeviceApiClient.Response(200, TICKET_JSON);
        metadataResponse = new DeviceApiClient.Response(425, "");
        assertEquals(CastTicketClient.Outcome.PREPARING, client.request(castable).outcome);

        assertEquals(CastTicketClient.Outcome.UNAVAILABLE, client.request(track("", "")).outcome);
        assertNotNull(store.current());
    }
}
