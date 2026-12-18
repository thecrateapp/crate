package app.cratemusic.crate;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.junit.BeforeClass;
import org.junit.Test;

/**
 * Parses the shared JS↔native contract fixtures
 * (app/listen/src/lib/native-playback-contract.fixtures.json, wired in by
 * build.gradle) with the parsers CrateNativePlaybackPlugin uses, so the
 * payloads JS sends and expects stay what Android reads and emits.
 */
public class NativePlaybackContractFixturesTest {
    private static final List<String> STATE_KEYS = Arrays.asList(
        "revision", "nativeSequence", "nativeTimeMs", "isPlaying", "playbackState",
        "index", "positionMs", "durationMs", "queueSize", "crossfadeMs", "eqEnabled",
        "mixState"
    );
    private static final List<String> EVENT_METADATA_KEYS = Arrays.asList(
        "revision", "nativeSequence", "nativeTimeMs"
    );
    // Every event CrateNativePlaybackService emits (emit/emitState call sites).
    private static final List<String> ANDROID_EVENTS = Arrays.asList(
        "ready", "stateChanged", "mixStateChanged", "positionChanged",
        "playEventCheckpoint", "trackChanged", "transitionStarted", "transitionProgress",
        "transitionEnded", "transitionCancelled", "bufferingChanged", "queueEnded",
        "nearQueueEnd", "resumeAuthorizationRequired", "error",
        "continuationAuthorizationRequired", "crossfadeChanged", "eqChanged"
    );
    // Every @PluginMethod of CrateNativePlaybackPlugin, plus the inherited
    // permission methods Capacitor provides.
    private static final List<String> PLUGIN_METHODS = Arrays.asList(
        "checkPermissions", "requestPermissions", "getCapabilities", "getState", "getQueue",
        "drainEvents", "getDurableEvents", "ackEvents", "setQueue", "setTransitionPlans", "setContinuation",
        "getAppendedTracks", "appendTracks", "insertTrack", "removeTrack", "reorderTrack",
        "play", "pause", "stop", "seekTo", "jumpTo", "next", "previous", "setRepeat",
        "setCrossfadeMs", "setVolume", "setPlaybackRate", "setEq"
    );

    private static JSONObject fixtures;

    @BeforeClass
    public static void loadFixtures() throws IOException, JSONException {
        String path = System.getProperty("crate.nativePlaybackContractFixtures");
        assertNotNull("build.gradle must pass the contract fixtures path", path);
        fixtures = new JSONObject(
            new String(Files.readAllBytes(Paths.get(path)), StandardCharsets.UTF_8)
        );
    }

    @Test
    public void fixturesCoverEveryPluginMethodAndEmittedEvent() {
        assertEquals(new HashSet<>(PLUGIN_METHODS), keys(fixtures.optJSONObject("methods")));
        assertEquals(new HashSet<>(ANDROID_EVENTS), keys(fixtures.optJSONObject("events")));
    }

    @Test
    public void capabilitiesMatchTheContractFixture() throws JSONException {
        JSONObject expected = fixtures.getJSONObject("methods")
            .getJSONObject("getCapabilities").getJSONObject("response");
        JSONObject actual = CrateNativePlaybackPlugin.capabilities();

        assertEquals(keys(expected), keys(actual));
        Iterator<String> iterator = expected.keys();
        while (iterator.hasNext()) {
            String key = iterator.next();
            assertEquals(key, expected.get(key), actual.get(key));
        }
        assertEquals(fixtures.getInt("contractVersion"), CrateNativePlaybackPlugin.CONTRACT_VERSION);
    }

    @Test
    public void queueTracksParseWithThePluginParser() throws JSONException {
        JSONObject queue = request("setQueue", 0);
        List<NativeTrack> tracks = CrateNativePlaybackPlugin.parseTracks(
            queue.getJSONArray("tracks")
        );

        assertEquals(2, tracks.size());
        NativeTrack first = tracks.get(0);
        assertEquals("track-1", first.id);
        assertEquals("uid-track-1", first.entityUid);
        assertEquals("https://api.example/api/tracks/1/stream", first.url);
        assertEquals("Bearer fixture-token", first.authorization);
        assertEquals("Bearer fixture-token", first.artworkAuthorization);
        assertEquals("Album", first.album);
        assertEquals(180_000L, first.durationMs);
        assertArrayEquals(
            new float[] { 1f, 0.5f, 0f, 0f, 0f, 0f, 0f, 0f, -0.5f, -1f },
            first.eqGains,
            0.0001f
        );
        NativeTrack offline = tracks.get(1);
        assertEquals("file:///data/offline/track-2.flac", offline.url);
        assertEquals("", offline.entityUid);
        assertNull(offline.eqGains);

        assertTrue(queue.get("currentIndex") instanceof Integer);
        assertTrue(queue.get("positionMs") instanceof Number);
        assertTrue(queue.get("autoplay") instanceof Boolean);
        assertTrue(Arrays.asList("off", "one", "all").contains(queue.getString("repeat")));
        assertTrue(queue.get("crossfadeMs") instanceof Integer);
        assertTrue(queue.get("volume") instanceof Number);
    }

    @Test
    public void transitionPlansParseForTheirQueueEdges() throws JSONException {
        for (JSONArray plans : Arrays.asList(
            request("setQueue", 0).getJSONArray("transitionPlans"),
            request("setTransitionPlans", 0).getJSONArray("transitionPlans")
        )) {
            for (JSONObject payload : CrateNativePlaybackPlugin.parseTransitionPlans(plans)) {
                NativeTransitionPlan plan = NativeTransitionPlan.fromJson(
                    payload, "track-1", "track-2", 6_000L
                );
                assertEquals(NativeTransitionPlan.SUPPORTED_PLANNER_VERSION, plan.plannerVersion);
                assertEquals(payload.getLong("durationMs"), plan.durationMs);
            }
        }
        NativeTransitionPlan beatmatch = NativeTransitionPlan.fromJson(
            request("setTransitionPlans", 0).getJSONArray("transitionPlans").getJSONObject(0),
            "track-1",
            "track-2",
            6_000L
        );
        assertTrue(beatmatch.isBeatmatch());
        assertTrue(beatmatch.hasBassHandoff());
        assertTrue(beatmatch.isDjBlend());
    }

    @Test
    public void queueEditsParseWithThePluginParser() throws JSONException {
        JSONObject append = request("appendTracks", 0);
        List<NativeTrack> appended = CrateNativePlaybackPlugin.parseTracks(
            append.getJSONArray("tracks")
        );
        assertEquals("track-3", appended.get(0).id);
        assertEquals("queue-rev-1", append.getString("revision"));

        JSONObject insert = request("insertTrack", 0);
        assertEquals("track-4", CrateNativePlaybackPlugin.parseTrack(insert.getJSONObject("track")).id);
        assertTrue(insert.get("index") instanceof Integer);

        JSONObject remove = request("removeTrack", 0);
        assertTrue(remove.get("index") instanceof Integer);
        JSONObject reorder = request("reorderTrack", 0);
        assertTrue(reorder.get("fromIndex") instanceof Integer);
        assertTrue(reorder.get("toIndex") instanceof Integer);
        JSONObject appendedRequest = request("getAppendedTracks", 0);
        assertEquals(2L, appendedRequest.optLong("afterSequence", 0L));
        assertEquals(44L, request("ackEvents", 0).optLong("sequence", 0L));
    }

    @Test
    public void eqRequestsParseIntoTenBands() throws JSONException {
        JSONObject enabled = request("setEq", 0);
        float[] gains = CrateNativePlaybackPlugin.parseGains(enabled.getJSONArray("gains"));
        assertArrayEquals(
            new float[] { 2f, 1.5f, 1f, 0.5f, 0f, 0f, -0.5f, -1f, -1.5f, -2f },
            gains,
            0.0001f
        );
        assertTrue(enabled.getBoolean("enabled"));
        assertTrue(enabled.get("rampMs") instanceof Integer);

        JSONObject disabled = request("setEq", 1);
        assertArrayEquals(
            new float[10],
            CrateNativePlaybackPlugin.parseGains(disabled.getJSONArray("gains")),
            0.0001f
        );
    }

    @Test
    public void continuationRequestsParseIntoTheirConfig() throws JSONException {
        assertNull(NativeContinuationClient.Config.fromJson(request("setContinuation", 0)));

        JSONObject payload = request("setContinuation", 1);
        NativeContinuationClient.Config config =
            NativeContinuationClient.Config.fromJson(payload);
        assertNotNull(config);
        assertEquals("https://api.example", config.apiBase);
        assertEquals("radio", config.source);
        assertEquals(6_000L, config.preferredDurationMs);
        assertTrue(config.allowBeatmatch);
        assertTrue(config.allowBassHandoff);
        assertFalse(config.allowLongBeatmatch);
        assertEquals("balanced", config.delivery);
        assertTrue(config.refill);
        assertEquals("smart-mix-v3", config.plannerVersion);
        assertEquals("session-1", config.sessionId);
        assertEquals(2, config.batchIndex);
        assertTrue(config.authoritativeCursor);
        assertTrue(config.isUsable(payload.getLong("expiresAtMs") - 1L));
    }

    @Test
    public void stateResponsesCarryEverySnapshotField() throws JSONException {
        JSONObject methods = fixtures.getJSONObject("methods");
        for (String method : PLUGIN_METHODS) {
            Object response = methods.getJSONObject(method).get("response");
            if (!(response instanceof JSONObject)) continue;
            JSONObject state = (JSONObject) response;
            if (!state.has("playbackState")) continue;
            for (String key : STATE_KEYS) {
                assertTrue(method + " response lacks " + key, state.has(key));
            }
        }
        JSONObject events = fixtures.getJSONObject("events");
        for (String event : Arrays.asList("ready", "stateChanged")) {
            for (String key : STATE_KEYS) {
                assertTrue(event + " lacks " + key, events.getJSONObject(event).has(key));
            }
        }
    }

    @Test
    public void everyEventCarriesTheNativeEventMetadata() throws JSONException {
        JSONObject events = fixtures.getJSONObject("events");
        for (String event : ANDROID_EVENTS) {
            JSONObject payload = events.getJSONObject(event);
            for (String key : EVENT_METADATA_KEYS) {
                assertTrue(event + " lacks " + key, payload.has(key));
            }
        }
        JSONObject drained = fixtures.getJSONObject("methods")
            .getJSONObject("drainEvents").getJSONObject("response");
        JSONObject envelope = drained.getJSONArray("events").getJSONObject(0);
        assertEquals(new HashSet<>(Arrays.asList("event", "payload")), keys(envelope));
        assertTrue(ANDROID_EVENTS.contains(envelope.getString("event")));
    }

    private static JSONObject request(String method, int index) throws JSONException {
        return fixtures.getJSONObject("methods")
            .getJSONObject(method)
            .getJSONArray("requests")
            .getJSONObject(index);
    }

    private static Set<String> keys(JSONObject object) {
        Set<String> keys = new HashSet<>();
        Iterator<String> iterator = object.keys();
        while (iterator.hasNext()) keys.add(iterator.next());
        return keys;
    }
}
