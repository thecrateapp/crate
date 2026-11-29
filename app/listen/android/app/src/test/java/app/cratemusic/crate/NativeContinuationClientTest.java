package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.IOException;
import java.util.Arrays;
import java.util.List;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

public class NativeContinuationClientTest {
    private static final NativeContinuationClient.Config CONFIG =
        new NativeContinuationClient.Config(
            "https://api.example/",
            "crv_continuation",
            2_000_000L,
            "playlist",
            12_000L,
            false
        );

    private final List<NativeTrack> tracks = Arrays.asList(
        track("runtime-1", "uid-1"),
        track("runtime-2", "uid-2"),
        track("runtime-3", ""),
        track("runtime-4", "uid-4"),
        track("runtime-5", "uid-5")
    );

    private static final class RecordingTransport implements NativeContinuationClient.Transport {
        String url;
        String token;
        String body;
        NativeContinuationClient.Response response;
        IOException failure;

        @Override
        public NativeContinuationClient.Response post(String url, String bearerToken, String body)
            throws IOException {
            this.url = url;
            this.token = bearerToken;
            this.body = body;
            if (failure != null) throw failure;
            return response;
        }
    }

    @Test
    public void requestsOnlyEdgesWithEntityUidsAndTheQueueContext() throws Exception {
        JSONObject body = NativeContinuationClient.requestBody(CONFIG, tracks, 0, 4);

        assertEquals("smart-mix-v2", body.getString("plannerVersion"));
        JSONArray edges = body.getJSONArray("edges");
        assertEquals(2, edges.length());
        assertEquals("uid-1", edges.getJSONObject(0).getString("outgoingTrackEntityUid"));
        assertEquals("uid-2", edges.getJSONObject(0).getString("incomingTrackEntityUid"));
        assertEquals("uid-4", edges.getJSONObject(1).getString("outgoingTrackEntityUid"));
        JSONObject context = edges.getJSONObject(0).getJSONObject("context");
        assertEquals("playlist", context.getString("source"));
        assertEquals(12_000L, context.getLong("preferredDurationMs"));
        assertFalse(context.getBoolean("allowBeatmatch"));
        assertFalse(context.has("allowBassHandoff"));
        assertFalse(context.has("allowLongBeatmatch"));
    }

    @Test
    public void continuationsAskForLongPhraseMixesOnlyWhenTheServerOffersThem() throws Exception {
        NativeContinuationClient.Config offered = NativeContinuationClient.Config.fromJson(
            new JSONObject(
                "{\"token\":\"crv_x\",\"allowBeatmatch\":true,\"allowLongBeatmatch\":true}"
            )
        );
        NativeContinuationClient.Config notOffered = NativeContinuationClient.Config.fromJson(
            new JSONObject("{\"token\":\"crv_x\",\"allowBeatmatch\":true}")
        );
        NativeContinuationClient.Config withoutBeatmatch = NativeContinuationClient.Config.fromJson(
            new JSONObject(
                "{\"token\":\"crv_x\",\"allowBeatmatch\":false,\"allowLongBeatmatch\":true}"
            )
        );

        assertTrue(contextFor(offered).getBoolean("allowLongBeatmatch"));
        assertFalse(contextFor(notOffered).has("allowLongBeatmatch"));
        assertFalse(contextFor(withoutBeatmatch).has("allowLongBeatmatch"));
    }

    private JSONObject contextFor(NativeContinuationClient.Config config) throws Exception {
        return NativeContinuationClient.requestBody(config, tracks, 0, 4)
            .getJSONArray("edges")
            .getJSONObject(0)
            .getJSONObject("context");
    }

    @Test
    public void mapsServerPlansBackToRuntimeTrackIds() throws Exception {
        RecordingTransport transport = new RecordingTransport();
        transport.response = new NativeContinuationClient.Response(
            200,
            new JSONObject()
                .put("plannerVersion", "smart-mix-v2")
                .put(
                    "plans",
                    new JSONArray().put(
                        new JSONObject()
                            .put("outgoingTrackEntityUid", "uid-4")
                            .put("incomingTrackEntityUid", "uid-5")
                            .put("plannerVersion", 2)
                            .put("mode", "adaptive")
                            .put("outgoingCueMs", 204_101L)
                    )
                )
                .toString()
        );

        NativeContinuationClient.Result result = new NativeContinuationClient(transport)
            .fetchPlans(CONFIG, tracks, 0, 4);

        assertEquals("https://api.example/api/playback/transition-plans", transport.url);
        assertEquals("crv_continuation", transport.token);
        assertEquals(NativeContinuationClient.Outcome.PLANNED, result.outcome);
        assertEquals(1, result.plans.size());
        JSONObject plan = result.plans.get(0);
        assertEquals("runtime-4", plan.getString("outgoingTrackId"));
        assertEquals("runtime-5", plan.getString("incomingTrackId"));
        assertEquals(204_101L, plan.getLong("outgoingCueMs"));
    }

    @Test
    public void reportsUnauthorizedAndFailedRequests() {
        RecordingTransport transport = new RecordingTransport();
        NativeContinuationClient client = new NativeContinuationClient(transport);

        transport.response = new NativeContinuationClient.Response(401, "");
        assertEquals(
            NativeContinuationClient.Outcome.UNAUTHORIZED,
            client.fetchPlans(CONFIG, tracks, 0, 2).outcome
        );
        transport.response = new NativeContinuationClient.Response(503, "");
        assertEquals(
            NativeContinuationClient.Outcome.FAILED,
            client.fetchPlans(CONFIG, tracks, 0, 2).outcome
        );
        transport.failure = new IOException("connection refused");
        assertEquals(
            NativeContinuationClient.Outcome.FAILED,
            client.fetchPlans(CONFIG, tracks, 0, 2).outcome
        );
    }

    @Test
    public void ignoresAResponseFromAnotherPlannerVersion() throws Exception {
        List<JSONObject> plans = NativeContinuationClient.parsePlans(
            "{\"plannerVersion\":\"smart-mix-v1\",\"plans\":[]}",
            NativeContinuationClient.DEFAULT_PLANNER_VERSION,
            tracks,
            0,
            4
        );

        assertTrue(plans.isEmpty());
    }

    @Test
    public void requestsTheConfiguredPlanner() throws Exception {
        NativeContinuationClient.Config config = NativeContinuationClient.Config.fromJson(
            new JSONObject("{\"token\":\"crv_x\",\"plannerVersion\":\"smart-mix-v3\"}")
        );

        assertEquals(
            "smart-mix-v3",
            NativeContinuationClient.requestBody(config, tracks, 0, 4).getString("plannerVersion")
        );
        assertEquals(
            "smart-mix-v3",
            NativeContinuationClient.continuationBody(config, tracks, 10)
                .getString("plannerVersion")
        );
    }

    @Test
    public void fallsBackToV2ForAMissingOrUnknownPlanner() throws Exception {
        for (String payload : new String[] {
            "{\"token\":\"crv_x\"}",
            "{\"token\":\"crv_x\",\"plannerVersion\":\"smart-mix-v9\"}",
        }) {
            assertEquals(
                "smart-mix-v2",
                NativeContinuationClient.Config.fromJson(new JSONObject(payload)).plannerVersion
            );
        }
        assertEquals("smart-mix-v2", CONFIG.plannerVersion);
        assertEquals("smart-mix-v3", NativeContinuationClient.supportedPlanner("smart-mix-v3"));
        assertEquals("smart-mix-v2", NativeContinuationClient.supportedPlanner(null));
    }

    @Test
    public void acceptsOnlyTheResponseOfTheRequestedPlanner() throws Exception {
        assertTrue(
            NativeContinuationClient.parsePlans(
                planResponse("smart-mix-v2"), "smart-mix-v3", tracks, 0, 4
            ).isEmpty()
        );
        assertEquals(
            1,
            NativeContinuationClient.parsePlans(
                planResponse("smart-mix-v3"), "smart-mix-v3", tracks, 0, 4
            ).size()
        );
    }

    @Test
    public void installsTheContinuationPlansOfTheConfiguredPlanner() throws Exception {
        NativeContinuationClient.Config v3 = NativeContinuationClient.Config.fromJson(
            new JSONObject(
                "{\"token\":\"crv_x\",\"apiBase\":\"https://api.example\","
                    + "\"plannerVersion\":\"smart-mix-v3\"}"
            )
        );
        String body = new JSONObject()
            .put(
                "tracks",
                new JSONArray().put(
                    new JSONObject()
                        .put("id", "uid-6")
                        .put("entityUid", "uid-6")
                        .put("url", "/api/tracks/by-entity/uid-6/stream")
                        .put("durationMs", 201_500L)
                )
            )
            .put(
                "plans",
                new JSONArray().put(
                    new JSONObject()
                        .put("outgoingTrackEntityUid", "uid-5")
                        .put("incomingTrackEntityUid", "uid-6")
                        .put("plannerVersion", 2)
                        .put("outgoingCueMs", 170_000L)
                )
            )
            .toString();

        NativeContinuationClient.Continuation continuation =
            NativeContinuationClient.parseContinuation(body, v3, tracks);

        assertEquals(1, continuation.plans.size());
    }

    private static String planResponse(String plannerVersion) throws Exception {
        return new JSONObject()
            .put("plannerVersion", plannerVersion)
            .put(
                "plans",
                new JSONArray().put(
                    new JSONObject()
                        .put("outgoingTrackEntityUid", "uid-4")
                        .put("incomingTrackEntityUid", "uid-5")
                        .put("plannerVersion", 2)
                        .put("mode", "adaptive")
                        .put("outgoingCueMs", 204_101L)
                )
            )
            .toString();
    }

    @Test
    public void readsAnEpochExpiryThatDoesNotFitInAnInt() throws Exception {
        JSONObject payload = new JSONObject(
            "{\"token\":\"crv_x\",\"expiresAtMs\":1792356133889,"
                + "\"apiBase\":\"http://localhost:8585/\",\"source\":\"playlist\","
                + "\"preferredDurationMs\":12000,\"allowBeatmatch\":false}"
        );

        NativeContinuationClient.Config config =
            NativeContinuationClient.Config.fromJson(payload);

        assertEquals(1_792_356_133_889L, config.expiresAtMs);
        assertEquals("http://localhost:8585", config.apiBase);
        assertEquals(12_000L, config.preferredDurationMs);
        assertTrue(config.isUsable(1_792_313_242_000L));
    }

    @Test
    public void bassHandoffIsOnlyRequestedWithBeatmatch() throws Exception {
        NativeContinuationClient.Config withBeatmatch = NativeContinuationClient.Config.fromJson(
            new JSONObject(
                "{\"token\":\"crv_x\",\"allowBeatmatch\":true,\"allowBassHandoff\":true}"
            )
        );
        NativeContinuationClient.Config withoutBeatmatch = NativeContinuationClient.Config.fromJson(
            new JSONObject(
                "{\"token\":\"crv_x\",\"allowBeatmatch\":false,\"allowBassHandoff\":true}"
            )
        );

        assertTrue(withBeatmatch.allowBassHandoff);
        assertFalse(withoutBeatmatch.allowBassHandoff);
    }

    @Test
    public void anEmptyTokenClearsTheConfiguration() throws Exception {
        assertNull(NativeContinuationClient.Config.fromJson(new JSONObject("{\"token\":\"\"}")));
    }

    private static final NativeContinuationClient.Config REFILL_CONFIG =
        new NativeContinuationClient.Config(
            "https://api.example",
            "crv_continuation",
            2_000_000L,
            "radio",
            12_000L,
            false,
            false,
            "balanced",
            true
        );

    @Test
    public void asksToContinueAfterTheLastQueuedEntity() throws Exception {
        JSONObject body = NativeContinuationClient.continuationBody(REFILL_CONFIG, tracks, 10);

        assertEquals("uid-5", body.getString("afterTrackEntityUid"));
        assertEquals(10, body.getInt("limit"));
        assertEquals("balanced", body.getString("delivery"));
        JSONArray recent = body.getJSONArray("recentEntityUids");
        assertEquals(4, recent.length());
        assertEquals("uid-5", recent.getString(0));
        assertEquals("radio", body.getJSONObject("context").getString("source"));
    }

    @Test
    public void buildsNativeTracksAndJoinPlansFromAContinuation() throws Exception {
        String body = new JSONObject()
            .put(
                "tracks",
                new JSONArray().put(
                    new JSONObject()
                        .put("id", "uid-6")
                        .put("entityUid", "uid-6")
                        .put("url", "/api/tracks/by-entity/uid-6/stream?delivery=balanced")
                        .put("title", "Six")
                        .put("artist", "Band")
                        .put("durationMs", 201_500L)
                        .put("source", new JSONObject().put("entity_uid", "uid-6"))
                )
            )
            .put(
                "plans",
                new JSONArray().put(
                    new JSONObject()
                        .put("outgoingTrackEntityUid", "uid-5")
                        .put("incomingTrackEntityUid", "uid-6")
                        .put("plannerVersion", 2)
                        .put("outgoingCueMs", 170_000L)
                )
            )
            .put("exhausted", false)
            .toString();

        NativeContinuationClient.Continuation continuation =
            NativeContinuationClient.parseContinuation(body, REFILL_CONFIG, tracks);

        assertEquals(1, continuation.tracks.size());
        NativeTrack track = continuation.tracks.get(0);
        assertEquals("uid-6", track.id);
        assertEquals(
            "https://api.example/api/tracks/by-entity/uid-6/stream?delivery=balanced",
            track.url
        );
        assertEquals(201_500L, track.durationMs);
        assertEquals("{\"entity_uid\":\"uid-6\"}", continuation.sources.get(0));
        assertEquals(1, continuation.plans.size());
        assertEquals("runtime-5", continuation.plans.get(0).getString("outgoingTrackId"));
        assertEquals("uid-6", continuation.plans.get(0).getString("incomingTrackId"));
        assertFalse(continuation.exhausted);
    }

    @Test
    public void reportsContinuationFailures() {
        RecordingTransport transport = new RecordingTransport();
        NativeContinuationClient client = new NativeContinuationClient(transport);

        transport.response = new NativeContinuationClient.Response(401, "");
        assertEquals(
            NativeContinuationClient.Outcome.UNAUTHORIZED,
            client.fetchContinuation(REFILL_CONFIG, tracks, 10).outcome
        );
        assertEquals("https://api.example/api/playback/continuation", transport.url);
        transport.response = new NativeContinuationClient.Response(500, "");
        assertEquals(
            NativeContinuationClient.Outcome.FAILED,
            client.fetchContinuation(REFILL_CONFIG, tracks, 10).outcome
        );
    }

    @Test
    public void retriesTheSameBatchIndexWithoutConsumingItOnAnHttpFailure() throws Exception {
        NativeContinuationClient.Config config = NativeContinuationClient.Config.fromJson(
            new JSONObject().put("token", "crv_token").put("apiBase", "https://api.example")
                .put("sessionId", "radio-1").put("batchIndex", 4)
        );
        RecordingTransport transport = new RecordingTransport();
        NativeContinuationClient client = new NativeContinuationClient(transport);
        transport.response = new NativeContinuationClient.Response(503, "");
        assertEquals(NativeContinuationClient.Outcome.FAILED,
            client.fetchContinuation(config, tracks, 10, 4).outcome);
        assertEquals(4, new JSONObject(transport.body).getInt("batchIndex"));
        transport.response = new NativeContinuationClient.Response(200,
            "{\"tracks\":[],\"plans\":[],\"status\":\"retryable_empty\","
                + "\"sessionId\":\"radio-1\",\"batchIndex\":4}");
        NativeContinuationClient.Continuation result = client.fetchContinuation(config, tracks, 10, 4);
        assertEquals(4, new JSONObject(transport.body).getInt("batchIndex"));
        assertFalse(new JSONObject(transport.body).has("revision"));
        assertEquals(NativeContinuationClient.Outcome.PLANNED, result.outcome);
        assertEquals(4, result.batchIndex);
        assertEquals("radio-1", result.sessionId);
        assertFalse(result.exhausted);
    }

    @Test
    public void rejectsAResponseForAnotherSessionOrBatch() throws Exception {
        NativeContinuationClient.Config config = NativeContinuationClient.Config.fromJson(
            new JSONObject().put("token", "crv_token").put("apiBase", "https://api.example")
                .put("sessionId", "radio-1").put("batchIndex", 4)
        );
        RecordingTransport transport = new RecordingTransport();
        NativeContinuationClient client = new NativeContinuationClient(transport);
        transport.response = new NativeContinuationClient.Response(200,
            "{\"tracks\":[],\"plans\":[],\"batchIndex\":3}");
        assertEquals(NativeContinuationClient.Outcome.FAILED,
            client.fetchContinuation(config, tracks, 10, 4).outcome);
        transport.response = new NativeContinuationClient.Response(200,
            "{\"tracks\":[],\"plans\":[],\"batchIndex\":4,\"sessionId\":\"radio-2\"}");
        assertEquals(NativeContinuationClient.Outcome.FAILED,
            client.fetchContinuation(config, tracks, 10, 4).outcome);
    }

    @Test
    public void acceptsTheServerCursorWhenHandoffRequestsAnOutOfOrderBatch() throws Exception {
        NativeContinuationClient.Config config = NativeContinuationClient.Config.fromJson(
            new JSONObject().put("token", "crv_token").put("apiBase", "https://api.example")
                .put("sessionId", "radio-1").put("batchIndex", 4)
        );
        RecordingTransport transport = new RecordingTransport();
        transport.response = new NativeContinuationClient.Response(200,
            "{\"tracks\":[],\"plans\":[],\"status\":\"retryable_empty\","
                + "\"sessionId\":\"radio-1\",\"batchIndex\":2}");
        NativeContinuationClient.Continuation result = new NativeContinuationClient(transport)
            .fetchContinuation(config, tracks, 10, 4);
        assertEquals(NativeContinuationClient.Outcome.PLANNED, result.outcome);
        assertEquals(2, result.batchIndex);
    }

    @Test
    public void understandsExplicitExpiredAndAuthorizationStatuses() throws Exception {
        NativeContinuationClient.Continuation expired = NativeContinuationClient.parseContinuation(
            "{\"status\":\"exhausted\",\"tracks\":[],\"plans\":[]}", REFILL_CONFIG, tracks);
        assertTrue(expired.exhausted);
        NativeContinuationClient.Continuation auth = NativeContinuationClient.parseContinuation(
            "{\"status\":\"auth_required\",\"tracks\":[],\"plans\":[]}", REFILL_CONFIG, tracks);
        assertEquals(NativeContinuationClient.Outcome.UNAUTHORIZED, auth.outcome);
    }

    @Test
    public void deduplicatesAgainstTheActiveBufferAndWithinTheBatch() throws Exception {
        JSONObject duplicate = new JSONObject().put("id", "uid-5").put("entityUid", "uid-5")
            .put("url", "/stream/uid-5");
        JSONObject fresh = new JSONObject().put("id", "uid-6").put("entityUid", "uid-6")
            .put("url", "/stream/uid-6");
        String response = new JSONObject().put("tracks", new JSONArray()
            .put(duplicate).put(fresh).put(fresh)).toString();
        NativeContinuationClient.Continuation result = NativeContinuationClient.parseContinuation(
            response, REFILL_CONFIG, tracks);
        assertEquals(1, result.tracks.size());
        assertEquals("uid-6", result.tracks.get(0).entityUid);
    }

    @Test
    public void onlyAnAuthoritativeServerCursorCanRewindTheNativeBatch() throws Exception {
        JSONObject payload = new JSONObject().put("token", "crv_token")
            .put("sessionId", "session-1").put("batchIndex", 6);
        NativeContinuationClient.Config ordinary = NativeContinuationClient.Config.fromJson(payload);
        assertEquals(10, ordinary.nextBatchIndex("session-1", 10));
        NativeContinuationClient.Config authoritative = NativeContinuationClient.Config.fromJson(
            payload.put("authoritativeCursor", true)
        );
        int next = authoritative.nextBatchIndex("session-1", 10);
        assertEquals(6, next);
        JSONObject body = NativeContinuationClient.continuationBody(authoritative, tracks, 10, next);
        assertEquals(6, body.getInt("batchIndex"));
        assertFalse(body.has("authoritativeCursor"));
        assertEquals(6, ordinary.nextBatchIndex("another-session", 10));
    }

    @Test
    public void revisionRemovalDoesNotSendAnObsoleteNumericRevision() throws Exception {
        NativeContinuationClient.Config config = NativeContinuationClient.Config.fromJson(
            new JSONObject().put("token", "crv_token").put("apiBase", "https://api.example")
                .put("sessionId", "session-1").put("batchIndex", 4).put("revision", 99)
        );

        JSONObject body = NativeContinuationClient.continuationBody(config, tracks, 10, 4);

        assertEquals(4, body.getInt("batchIndex"));
        assertEquals("uid-5", body.getString("afterTrackEntityUid"));
        assertFalse(body.has("revision"));
    }

    @Test
    public void revisionRemovalKeepsTheSameSessionMonotonicDespiteAnObsoleteExtra() throws Exception {
        JSONObject payload = new JSONObject().put("token", "crv_token")
            .put("sessionId", "session-1").put("batchIndex", 6).put("revision", 99);
        NativeContinuationClient.Config ordinary = NativeContinuationClient.Config.fromJson(payload);
        assertEquals(10, ordinary.nextBatchIndex("session-1", 10));
        assertEquals(6, ordinary.nextBatchIndex("new-session", 10));

        NativeContinuationClient.Config authoritative = NativeContinuationClient.Config.fromJson(
            payload.put("authoritativeCursor", true)
        );
        assertEquals(6, authoritative.nextBatchIndex("session-1", 10));
    }

    @Test
    public void aTokenIsUsableOnlyBeforeItExpires() {
        assertTrue(CONFIG.isUsable(1_999_999L));
        assertFalse(CONFIG.isUsable(2_000_000L));
        assertFalse(
            new NativeContinuationClient.Config("", "crv_x", 2_000_000L, "playlist", 0L, false)
                .isUsable(0L)
        );
    }

    @Test
    public void aDeviceConfigurationUsesTheDeviceTokenAndJsModes() throws Exception {
        NativeContinuationClient.Config modes = NativeContinuationClient.Config.fromJson(
            new JSONObject()
                .put("token", "crv_js")
                .put("apiBase", "https://api.example")
                .put("expiresAtMs", 5L)
                .put("preferredDurationMs", 9_000L)
                .put("allowBeatmatch", true)
                .put("allowBassHandoff", true)
                .put("plannerVersion", "smart-mix-v3")
        );

        NativeContinuationClient.Config radio = NativeContinuationClient.Config.forDevice(
            "https://api.example/", "crv_device", 2_000_000L, true, "balanced", modes
        );
        assertEquals("https://api.example", radio.apiBase);
        assertEquals("crv_device", radio.token);
        assertEquals("radio", radio.source);
        assertTrue(radio.refill);
        assertEquals("balanced", radio.delivery);
        assertTrue(radio.allowBeatmatch && radio.allowBassHandoff);
        assertEquals(9_000L, radio.preferredDurationMs);
        assertEquals("smart-mix-v3", radio.plannerVersion);
        assertEquals("", radio.sessionId);

        NativeContinuationClient.Config album = NativeContinuationClient.Config.forDevice(
            "https://api.example", "crv_device", 2_000_000L, false, "original", null
        );
        assertFalse(album.refill);
        assertFalse(album.allowBeatmatch);
        assertEquals(NativeContinuationClient.DEFAULT_PLANNER_VERSION, album.plannerVersion);
    }

    @Test
    public void continuationTracksKeepTheirArtworkOnTheSameServer() throws Exception {
        String body = new JSONObject()
            .put("status", "ok")
            .put("plans", new JSONArray())
            .put("tracks", new JSONArray()
                .put(new JSONObject()
                    .put("id", "n1").put("entityUid", "uid-n1")
                    .put("url", "/api/tracks/by-entity/uid-n1/stream")
                    .put("artwork", "/api/albums/by-entity/a1/cover?size=512"))
                .put(new JSONObject()
                    .put("id", "n2").put("entityUid", "uid-n2")
                    .put("url", "/api/tracks/by-entity/uid-n2/stream")
                    .put("artwork", "https://elsewhere.example/cover.jpg")))
            .toString();

        NativeContinuationClient.Continuation result =
            NativeContinuationClient.parseContinuation(body, CONFIG, tracks);

        assertEquals("https://api.example/api/albums/by-entity/a1/cover?size=512", result.tracks.get(0).artwork);
        assertEquals("", result.tracks.get(1).artwork);
    }

    private static NativeTrack track(String id, String entityUid) {
        return new NativeTrack(
            id,
            entityUid,
            "https://api.example/stream/" + id,
            "",
            id,
            "Artist",
            "Album",
            "",
            "",
            180_000L,
            null
        );
    }
}
