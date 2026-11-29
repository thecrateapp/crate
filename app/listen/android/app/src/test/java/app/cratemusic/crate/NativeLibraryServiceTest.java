package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertSame;
import static org.junit.Assert.assertTrue;

import android.content.Intent;

import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.Player;
import androidx.media3.session.MediaLibraryService;
import androidx.media3.session.MediaSession;

import com.getcapacitor.JSObject;
import com.google.common.util.concurrent.MoreExecutors;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ServiceController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;

import static org.robolectric.Shadows.shadowOf;
import android.os.Looper;

// The service end to end without the WebView: a browse id resolved by the
// library callback loads through the session's player as a native-owned
// queue (AA1).
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35)
@LooperMode(LooperMode.Mode.PAUSED)
public class NativeLibraryServiceTest {
    private ServiceController<CrateNativePlaybackService> controller;
    private CrateNativePlaybackService service;
    private final DeviceLibraryRepositoryTest.ScriptedTransport transport =
        new DeviceLibraryRepositoryTest.ScriptedTransport();

    private Object field(String name) throws Exception {
        Field field = CrateNativePlaybackService.class.getDeclaredField(name);
        field.setAccessible(true);
        return field.get(service);
    }

    private void setField(String name, Object value) throws Exception {
        Field field = CrateNativePlaybackService.class.getDeclaredField(name);
        field.setAccessible(true);
        field.set(service, value);
    }

    @Before
    public void setUp() throws Exception {
        controller = Robolectric.buildService(CrateNativePlaybackService.class).create();
        service = controller.get();
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        DeviceProfileStore store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile("https://api.example/", "crv_device"));
        DeviceLibraryRepository repository = new DeviceLibraryRepository(
            store,
            new DeviceApiClient(store, transport, () -> 0L),
            () -> true,
            () -> 0L
        );
        setField("libraryRepository", repository);
        setField(
            "libraryCallback",
            new CrateLibraryCallback(
                new MediaSession.Callback() {},
                repository,
                MoreExecutors.newDirectExecutorService(),
                Runnable::run,
                new CrateLibraryCallbackTest.FakeHost(),
                new CrateLibraryCallback.Strings("Crate", "Sign in", "Offline")
            )
        );
    }

    @After
    public void tearDown() {
        controller.destroy();
    }

    @Test
    public void servesAMediaLibrarySessionToBrowsers() throws Exception {
        MediaSession session = service.onGetSession(null);
        assertTrue(session instanceof MediaLibraryService.MediaLibrarySession);
        assertNotNull(service.onBind(new Intent(MediaLibraryService.SERVICE_INTERFACE)));
        assertNotNull(service.onBind(new Intent("android.media.browse.MediaBrowserService")));
        assertSame(session, field("mediaSession"));
    }

    @Test
    public void aCarPlayRequestLoadsANativeOwnedQueue() throws Exception {
        JSONArray tracks = new JSONArray();
        for (String uid : new String[] {"u1", "u2"}) {
            tracks.put(new JSONObject()
                .put("id", uid)
                .put("entityUid", uid)
                .put("url", "/api/tracks/by-entity/" + uid + "/stream")
                .put("title", "Song " + uid)
                .put("artist", "Artist")
                .put("durationMs", 1000));
        }
        transport.answer(200, new JSONObject().put("tracks", tracks).put("start_index", 1).toString());
        CrateLibraryCallback callback = (CrateLibraryCallback) field("libraryCallback");
        MediaSession.MediaItemsWithStartPosition resolved = callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(
                new MediaItem.Builder().setMediaId(DeviceLibraryRepositoryTest.ALBUM).build()
            ),
            C.INDEX_UNSET,
            C.TIME_UNSET
        ).get();
        Player player = (Player) field("player");

        player.setMediaItems(resolved.mediaItems, resolved.startIndex, resolved.startPositionMs);
        shadowOf(Looper.getMainLooper()).idle();

        JSObject snapshot = service.getSnapshot();
        assertTrue(snapshot.getString("revision").startsWith(CrateNativePlaybackService.NATIVE_REVISION_PREFIX));
        assertEquals(2, snapshot.getInt("queueSize"));
        assertEquals(1, player.getCurrentMediaItemIndex());
        assertEquals(2, player.getMediaItemCount());
        assertFalse((boolean) field("resumeAuthorizationPending"));

        // The Cast queue refill (CQ) follows whatever queue native plays, a
        // car-started one included: entity uids let it mint receiver tickets.
        NativeCastQueueSource.Snapshot cast = NativeCastQueueSource.current();
        assertNotNull(cast);
        assertEquals(snapshot.getString("revision"), cast.revision);
        assertEquals(2, cast.tracks.size());
        assertEquals("u1", cast.tracks.get(0).entityUid);
        assertEquals(
            "https://api.example/api/tracks/by-entity/u2/stream",
            cast.tracks.get(1).url
        );
    }

    // ── AA4: native-owned continuation and adoption ──────────────────

    static final class FakeContinuationTransport implements NativeContinuationClient.Transport {
        final List<String> urls = new CopyOnWriteArrayList<>();
        final List<String> tokens = new CopyOnWriteArrayList<>();
        final CountDownLatch called = new CountDownLatch(1);
        volatile String body = "{\"status\":\"exhausted\",\"tracks\":[],\"plans\":[],\"exhausted\":true}";

        @Override
        public NativeContinuationClient.Response post(String url, String bearerToken, String requestBody) {
            urls.add(url);
            tokens.add(bearerToken);
            called.countDown();
            return new NativeContinuationClient.Response(200, body);
        }
    }

    private void startCarQueue(boolean radio, String... uids) throws Exception {
        JSONArray tracks = new JSONArray();
        for (String uid : uids) {
            tracks.put(new JSONObject()
                .put("id", uid)
                .put("entityUid", uid)
                .put("url", "/api/tracks/by-entity/" + uid + "/stream")
                .put("title", "Song " + uid)
                .put("artist", "Artist")
                .put("artwork", "/api/albums/by-entity/" + uid + "/cover?size=512")
                .put("durationMs", 1000));
        }
        JSONObject body = new JSONObject().put("tracks", tracks).put("start_index", 0);
        if (radio) {
            body.put("continuation", new JSONObject()
                .put("kind", "seeded_radio")
                .put("seedType", "artist")
                .put("seedId", "7"));
        }
        transport.answer(200, body.toString());
        CrateLibraryCallback callback = (CrateLibraryCallback) field("libraryCallback");
        MediaSession.MediaItemsWithStartPosition resolved = callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(
                new MediaItem.Builder().setMediaId(radio ? "station:artist:7" : DeviceLibraryRepositoryTest.ALBUM).build()
            ),
            C.INDEX_UNSET,
            C.TIME_UNSET
        ).get();
        ((Player) field("player")).setMediaItems(
            resolved.mediaItems,
            resolved.startIndex,
            resolved.startPositionMs
        );
        shadowOf(Looper.getMainLooper()).idle();
    }

    private void useDeviceStore() throws Exception {
        DeviceProfileStore store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        setField("deviceProfileStore", store);
    }

    @Test
    public void aCarRadioRefillsWithTheDeviceTokenEvenInTheForeground() throws Exception {
        useDeviceStore();
        FakeContinuationTransport continuation = new FakeContinuationTransport();
        continuation.body = new JSONObject()
            .put("status", "ok")
            .put("exhausted", false)
            .put("plans", new JSONArray())
            .put("tracks", new JSONArray().put(new JSONObject()
                .put("id", "u3")
                .put("entityUid", "u3")
                .put("url", "/api/tracks/by-entity/u3/stream?delivery=original")
                .put("title", "Song u3")
                .put("artist", "Artist")
                .put("artwork", "/api/albums/by-entity/a3/cover?size=512")
                .put("durationMs", 1000)
                .put("source", new JSONObject().put("track_entity_uid", "u3"))))
            .toString();
        setField("continuationClient", new NativeContinuationClient(continuation));
        service.setAppInForeground(true);

        startCarQueue(true, "u1", "u2");

        assertFalse(service.continuationDeferredToJs());
        NativeContinuationClient.Config config = service.activeContinuationConfig();
        assertNotNull(config);
        assertEquals("crv_device", config.token);
        assertEquals("https://api.example", config.apiBase);
        assertTrue(config.refill);
        assertTrue(continuation.called.await(5, TimeUnit.SECONDS));
        assertEquals("https://api.example/api/playback/continuation", continuation.urls.get(0));
        assertEquals("crv_device", continuation.tokens.get(0));
        for (int attempt = 0; attempt < 50 && service.getSnapshot().getInt("queueSize") < 3; attempt++) {
            Thread.sleep(20);
            shadowOf(Looper.getMainLooper()).idle();
        }
        assertEquals(3, service.getSnapshot().getInt("queueSize"));

        // The restored checkpoint remembers that this queue refills.
        PlaybackCheckpointStore checkpoints = (PlaybackCheckpointStore) field("checkpointStore");
        assertTrue(checkpoints.load().deviceRefill);

        // JS adopting the queue lists its tracks, the refill included.
        JSObject queue = service.getQueue();
        JSONArray listed = queue.getJSONArray("tracks");
        assertEquals(3, listed.length());
        assertEquals("u1", listed.getJSONObject(0).getString("entityUid"));
        assertEquals(
            "https://api.example/api/albums/by-entity/a3/cover?size=512",
            listed.getJSONObject(2).getString("artwork")
        );
        assertFalse(listed.getJSONObject(0).has("url"));
        assertTrue(queue.has("appendedSequence"));
    }

    @Test
    public void jsCannotReconfigureANativeOwnedQueue() throws Exception {
        useDeviceStore();
        setField("continuationClient", new NativeContinuationClient(new FakeContinuationTransport()));
        startCarQueue(false, "u1", "u2");
        NativeContinuationClient.Config js = new NativeContinuationClient.Config(
            "https://api.example", "crv_js", Long.MAX_VALUE, "radio", 8000L, true, false, "original", true
        );

        service.setContinuationConfig(js);

        NativeContinuationClient.Config active = service.activeContinuationConfig();
        assertEquals("crv_device", active.token);
        assertFalse(active.refill);
        // JS's Smart Mix modes still shape the native queue's plans.
        assertTrue(active.allowBeatmatch);
        assertEquals(8000L, active.preferredDurationMs);
        assertFalse(((PlaybackCheckpointStore) field("checkpointStore")).load().deviceRefill);

        // Once JS replaces the queue, its own configuration applies again.
        service.setQueue(
            "js:1",
            Collections.singletonList(new NativeTrack(
                "j1", "j1", "https://api.example/api/tracks/by-entity/j1/stream",
                "", "Song", "Artist", "", "", "", 1000L, null
            )),
            0, 0L, false, "off", 0, 1.0f, null
        );
        shadowOf(Looper.getMainLooper()).idle();
        assertTrue(service.continuationDeferredToJs());
        assertEquals(null, service.activeContinuationConfig());
        service.setContinuationConfig(js);
        assertEquals("crv_js", service.activeContinuationConfig().token);
        assertEquals(0, service.getQueue().getJSONArray("tracks").length());
    }

    // ── AA5: native reports the plays of its own queues ──────────────

    private void emit(String eventName, JSObject payload) throws Exception {
        Method emit = CrateNativePlaybackService.class.getDeclaredMethod(
            "emit", String.class, JSObject.class
        );
        emit.setAccessible(true);
        emit.invoke(service, eventName, payload);
    }

    private JSObject event(String revision, int index, long positionMs) {
        JSObject payload = new JSObject();
        payload.put("revision", revision);
        payload.put("nativeSequence", System.nanoTime());
        payload.put("index", index);
        payload.put("positionMs", positionMs);
        payload.put("durationMs", 200_000L);
        payload.put("isPlaying", true);
        return payload;
    }

    private List<JSONObject> installPlayReporting() throws Exception {
        useDeviceStore();
        DeviceProfileStore store = (DeviceProfileStore) field("deviceProfileStore");
        List<JSONObject> posted = new CopyOnWriteArrayList<>();
        Method hostFactory = CrateNativePlaybackService.class.getDeclaredMethod("playReporterHost");
        hostFactory.setAccessible(true);
        NativePlayReporting reporting = new NativePlayReporting(
            service.getFilesDir(),
            store,
            new DeviceApiClient(store, request -> {
                assertEquals("https://api.example/api/me/play-events", request.url);
                assertEquals("Bearer crv_device", request.headers.get("Authorization"));
                try {
                    posted.add(new JSONObject(request.body));
                } catch (org.json.JSONException error) {
                    throw new AssertionError(error);
                }
                return new DeviceApiClient.Response(200, "{\"ok\":true,\"id\":1}");
            }, () -> 0L),
            (NativePlayReporter.Host) hostFactory.invoke(service),
            Runnable::run,
            new NativePlayReporting.Scheduler() {
                @Override
                public void schedule(Runnable task, long delayMs) {
                    if (delayMs == 0L) task.run();
                }

                @Override
                public void cancel(Runnable task) {}
            }
        );
        setField("playReporting", reporting);
        return posted;
    }

    @Test
    public void reportsThePlaysOfACarQueueFromItsOwnEvents() throws Exception {
        List<JSONObject> posted = installPlayReporting();
        startCarQueue(false, "u1", "u2");
        String revision = service.getSnapshot().getString("revision");

        JSObject start = event(revision, 0, 0L);
        start.put("reason", "playlist");
        emit("trackChanged", start);
        for (long second = 1; second <= 12; second++) {
            emit("positionChanged", event(revision, 0, second * 1000L));
        }
        JSObject next = event(revision, 1, 0L);
        next.put("reason", "auto");
        emit("trackChanged", next);

        assertEquals(1, posted.size());
        JSONObject play = posted.get(0);
        assertEquals("u1", play.getString("track_entity_uid"));
        assertEquals("Song u1", play.getString("title"));
        assertEquals(12.0, play.getDouble("played_seconds"), 0.001);
        assertTrue(play.getBoolean("was_completed"));
        // No car controller is connected in this test.
        assertEquals("android", play.getString("device_type"));

        // A JS queue replacing it ends the car play; JS reports its own.
        for (long second = 1; second <= 5; second++) {
            emit("positionChanged", event(revision, 1, second * 1000L));
        }
        emit("stateChanged", event("js:1", 0, 0L));
        assertEquals(2, posted.size());
        assertEquals("Song u2", posted.get(1).getString("title"));
        assertFalse(posted.get(1).getBoolean("was_completed"));
        assertFalse(posted.get(1).getBoolean("was_skipped"));
    }

    @Test
    public void aNextSkipsTheCarPlayEvenToTheNextTrack() throws Exception {
        List<JSONObject> posted = installPlayReporting();
        startCarQueue(false, "u1", "u2", "u3");
        String revision = service.getSnapshot().getString("revision");
        for (long second = 1; second <= 8; second++) {
            emit("positionChanged", event(revision, 0, second * 1000L));
        }

        service.next();
        shadowOf(Looper.getMainLooper()).idle();

        assertEquals(1, posted.size());
        assertEquals("Song u1", posted.get(0).getString("title"));
        assertTrue(posted.get(0).getBoolean("was_skipped"));
    }
}
