package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import org.json.JSONObject;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class NativePlayReportingTest {
    private static final String CAR_QUEUE = "native:car";

    // Runs scheduled main-thread work when the test says so.
    private static final class ManualScheduler implements NativePlayReporting.Scheduler {
        final List<Runnable> tasks = new ArrayList<>();
        final List<Long> delays = new ArrayList<>();

        @Override
        public void schedule(Runnable task, long delayMs) {
            tasks.add(task);
            delays.add(delayMs);
        }

        @Override
        public void cancel(Runnable task) {
            int index = tasks.indexOf(task);
            while (index >= 0) {
                tasks.remove(index);
                delays.remove(index);
                index = tasks.indexOf(task);
            }
        }

        // Runs what is due now; retries scheduled for later stay queued.
        void runAll() {
            for (int guard = 0; guard < 100; guard++) {
                int index = delays.indexOf(0L);
                if (index < 0) return;
                Runnable task = tasks.remove(index);
                delays.remove(index);
                task.run();
            }
        }
    }

    private static final class RecordingTransport implements DeviceApiClient.Transport {
        final List<JSONObject> bodies = new ArrayList<>();
        int status = 200;
        IOException failure;

        @Override
        public DeviceApiClient.Response execute(DeviceApiClient.Request request) throws IOException {
            if (failure != null) throw failure;
            try {
                bodies.add(new JSONObject(request.body));
            } catch (Exception error) {
                throw new IOException(error);
            }
            return new DeviceApiClient.Response(status, "{\"ok\":true,\"id\":1}");
        }
    }

    private final class Host implements NativePlayReporter.Host {
        final List<NativeTrack> tracks = Arrays.asList(
            new NativeTrack("g1", "u1", "https://music.example/1", "", "First", "Band", "Record", "", "", 200_000L, null),
            new NativeTrack("g2", "u2", "https://music.example/2", "", "Second", "Band", "Record", "", "", 180_000L, null)
        );

        @Override
        public NativeTrack trackAt(String revision, int index) {
            return CAR_QUEUE.equals(revision) && index >= 0 && index < tracks.size() ? tracks.get(index) : null;
        }

        @Override
        public int queueSize() {
            return tracks.size();
        }

        @Override
        public String repeatMode() {
            return "off";
        }

        @Override
        public boolean carConnected() {
            return true;
        }

        @Override
        public String serverId() {
            return NativePlayReporting.serverIdOf(store, now);
        }

        @Override
        public long nowWallMs() {
            return now;
        }
    }

    @Rule
    public TemporaryFolder folder = new TemporaryFolder();

    private final ManualScheduler scheduler = new ManualScheduler();
    private final RecordingTransport transport = new RecordingTransport();
    private DeviceProfileStore store;
    private long now = 1_000_000L;
    private long sequence = 0L;

    @Before
    public void setUp() throws Exception {
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile("https://api.example/", "crv_device"));
    }

    private NativePlayReporting reporting() {
        return new NativePlayReporting(
            folder.getRoot(),
            store,
            new DeviceApiClient(store, transport, () -> now),
            new Host(),
            Runnable::run,
            scheduler
        );
    }

    private JSONObject event(int index, long positionMs, String reason) throws Exception {
        JSONObject payload = new JSONObject();
        payload.put("revision", CAR_QUEUE);
        payload.put("nativeSequence", ++sequence);
        payload.put("index", index);
        payload.put("positionMs", positionMs);
        payload.put("durationMs", 200_000L);
        payload.put("isPlaying", true);
        if (reason != null) payload.put("reason", reason);
        return payload;
    }

    // Plays track 0 for `seconds` and moves to track 1.
    private void playFirstTrack(NativePlayReporting reporting, int seconds) throws Exception {
        reporting.onEvent("trackChanged", event(0, 0L, "playlist"));
        for (int second = 1; second <= seconds; second++) {
            now += 1000L;
            reporting.onEvent("positionChanged", event(0, second * 1000L, null));
        }
        reporting.onEvent("trackChanged", event(1, 0L, "auto"));
    }

    @Test
    public void postsAFinishedPlayWithTheDeviceToken() throws Exception {
        NativePlayReporting reporting = reporting();
        reporting.start();
        playFirstTrack(reporting, 20);
        scheduler.runAll();

        assertEquals(1, transport.bodies.size());
        JSONObject body = transport.bodies.get(0);
        assertEquals("First", body.getString("title"));
        assertEquals("car", body.getString("device_type"));
        assertEquals(20.0, body.getDouble("played_seconds"), 0.001);
        assertEquals(0, reporting.outbox().size());
    }

    @Test
    public void keepsPlaysOfflineAndSendsThemWhenTheNetworkReturns() throws Exception {
        transport.failure = new IOException("offline");
        NativePlayReporting reporting = reporting();
        reporting.start();
        playFirstTrack(reporting, 20);
        scheduler.runAll();
        assertEquals(1, reporting.outbox().size());

        transport.failure = null;
        reporting.onNetworkAvailable();
        scheduler.runAll();
        // The backoff is not over yet: the entry waits.
        assertEquals(1, reporting.outbox().size());

        now += NativePlayOutbox.RETRY_BASE_MS;
        reporting.onNetworkAvailable();
        scheduler.runAll();
        assertEquals(0, reporting.outbox().size());
        assertEquals(1, transport.bodies.size());
    }

    @Test
    public void aRestartSendsWhatTheLastProcessLeft() throws Exception {
        transport.failure = new IOException("offline");
        NativePlayReporting first = reporting();
        first.start();
        playFirstTrack(first, 20);
        // Track 1 plays 10 s, then the process dies (no release()).
        for (int second = 1; second <= 10; second++) {
            now += 1000L;
            JSONObject checkpoint = event(1, second * 1000L, null);
            checkpoint.put("checkpointMs", 5000L);
            first.onEvent(second % 5 == 0 ? "playEventCheckpoint" : "positionChanged", checkpoint);
        }
        scheduler.tasks.clear();
        scheduler.delays.clear();

        transport.failure = null;
        now += NativePlayOutbox.RETRY_BASE_MS;
        NativePlayReporting second = reporting();
        second.start();
        scheduler.runAll();

        assertEquals(2, transport.bodies.size());
        assertEquals("First", transport.bodies.get(0).getString("title"));
        assertEquals("Second", transport.bodies.get(1).getString("title"));
        assertEquals(10.0, transport.bodies.get(1).getDouble("played_seconds"), 0.001);
        assertFalse(transport.bodies.get(1).getBoolean("was_completed"));
    }

    @Test
    public void signingOutDropsPendingPlaysButARefusedTokenKeepsThem() throws Exception {
        transport.failure = new IOException("offline");
        NativePlayReporting reporting = reporting();
        reporting.start();
        playFirstTrack(reporting, 20);
        scheduler.runAll();
        assertEquals(1, reporting.outbox().size());

        store.clear(DeviceProfileStore.ClearReason.UNAUTHORIZED);
        scheduler.runAll();
        assertEquals(1, reporting.outbox().size());

        store.save(DeviceProfileStoreTest.profile("https://api.example/", "crv_device"));
        store.clear(DeviceProfileStore.ClearReason.CLEARED);
        scheduler.runAll();
        assertEquals(0, reporting.outbox().size());
    }

    @Test
    public void aNewProfileSendsTheWaitingPlays() throws Exception {
        store.clear(DeviceProfileStore.ClearReason.UNAUTHORIZED);
        NativePlayReporting reporting = reporting();
        reporting.start();
        reporting.outbox().enqueue("server-1", new JSONObject().put("client_event_id", "x"));
        scheduler.runAll();
        assertTrue(transport.bodies.isEmpty());

        store.save(DeviceProfileStoreTest.profile("https://api.example/", "crv_device"));
        scheduler.runAll();
        assertEquals(1, transport.bodies.size());
    }

    @Test
    public void releasingQueuesTheOpenPlay() throws Exception {
        transport.failure = new IOException("offline");
        NativePlayReporting reporting = reporting();
        reporting.start();
        reporting.onEvent("trackChanged", event(0, 0L, "playlist"));
        for (int second = 1; second <= 5; second++) {
            now += 1000L;
            reporting.onEvent("positionChanged", event(0, second * 1000L, null));
        }
        reporting.release();

        assertEquals(1, reporting.outbox().size());
    }

    @Test
    public void wiresTheCastReporterToItsOwnOutbox() throws Exception {
        NativePlayReporting.Account account = new Host();
        NativePlayReporting reporting = new NativePlayReporting(
            folder.getRoot(),
            CastPlayReportingHost.OUTBOX_FILE,
            store,
            new DeviceApiClient(store, transport, () -> now),
            account,
            Runnable::run,
            scheduler,
            sink -> new CastPlayReporter(
                account,
                sink,
                new java.io.File(folder.getRoot(), CastPlayReportingHost.OPEN_PLAY_FILE)
            )
        );
        reporting.start();
        CastPlayReporter cast = (CastPlayReporter) reporting.reporter();
        NativeTrack track = new NativeTrack("g1", "u1", "", "", "First", "Band", "Record", "", "", 200_000L, null);
        for (int second = 0; second <= 20; second++) {
            now = 1_000_000L + second * 1000L;
            cast.onSample(new CastPlayReporter.Sample(
                "session", 1, track, CastPlayReporter.State.PLAYING, CastPlayReporter.Idle.NONE,
                second * 1000L, 200_000L
            ));
        }
        // The service's hooks do nothing to a Cast reporter.
        reporting.onEvent("queueEnded", event(0, 0L, null));
        reporting.markUserSkip();
        reporting.onRemotePlaybackChanged(true);
        cast.onSessionEnded();
        scheduler.runAll();

        assertEquals(1, transport.bodies.size());
        assertEquals("cast", transport.bodies.get(0).getString("device_type"));
        assertEquals(20.0, transport.bodies.get(0).getDouble("played_seconds"), 0.001);
        assertFalse(new java.io.File(folder.getRoot(), NativePlayReporting.OUTBOX_FILE).exists());
    }

    @Test
    public void aCastSessionEndsTheServicePlay() throws Exception {
        NativePlayReporting reporting = reporting();
        reporting.start();
        reporting.onEvent("trackChanged", event(0, 0L, "playlist"));
        for (int second = 1; second <= 15; second++) {
            now += 1000L;
            reporting.onEvent("positionChanged", event(0, second * 1000L, null));
        }
        reporting.onRemotePlaybackChanged(true);
        scheduler.runAll();

        assertEquals(1, transport.bodies.size());
        assertFalse(transport.bodies.get(0).getBoolean("was_completed"));
        assertEquals(15.0, transport.bodies.get(0).getDouble("played_seconds"), 0.001);
    }
}
