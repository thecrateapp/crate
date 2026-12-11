package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertTrue;

import java.io.File;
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
public class NativePlayReporterTest {
    private static final String CAR_QUEUE = "native:car-queue";
    private static final long T0 = 1_764_400_000_000L; // 2025-11-29T07:06:40Z

    private static final class FakeHost implements NativePlayReporter.Host {
        String revision = CAR_QUEUE;
        List<NativeTrack> tracks = new ArrayList<>();
        String repeat = "off";
        boolean car = false;
        String serverId = "server-1";
        long now = T0;

        @Override
        public NativeTrack trackAt(String requested, int index) {
            if (!revision.equals(requested) || index < 0 || index >= tracks.size()) return null;
            return tracks.get(index);
        }

        @Override
        public int queueSize() {
            return tracks.size();
        }

        @Override
        public String repeatMode() {
            return repeat;
        }

        @Override
        public boolean carConnected() {
            return car;
        }

        @Override
        public String serverId() {
            return serverId;
        }

        @Override
        public long nowWallMs() {
            return now;
        }
    }

    private static final class Reported {
        final String serverId;
        final JSONObject event;

        Reported(String serverId, JSONObject event) {
            this.serverId = serverId;
            this.event = event;
        }
    }

    @Rule
    public TemporaryFolder folder = new TemporaryFolder();

    private final FakeHost host = new FakeHost();
    private final List<Reported> reported = new ArrayList<>();
    private File openPlay;
    private NativePlayReporter reporter;
    private long sequence = 0L;

    @Before
    public void setUp() throws Exception {
        host.tracks = new ArrayList<>(Arrays.asList(
            track("g1", "u1", "First", "Record", 200_000L),
            track("g2", "u2", "Second", "Record", 180_000L),
            track("g3", "u3", "Third", "", 0L)
        ));
        openPlay = new File(folder.getRoot(), NativePlayReporting.OPEN_PLAY_FILE);
        reporter = newReporter();
    }

    private NativePlayReporter newReporter() {
        return new NativePlayReporter(
            host,
            (serverId, event) -> reported.add(new Reported(serverId, event)),
            openPlay
        );
    }

    private static NativeTrack track(String id, String entityUid, String title, String album, long durationMs) {
        return new NativeTrack(id, entityUid, "https://music.example/stream/" + id, "", title, "Band", album, "", "", durationMs, null);
    }

    private JSONObject payload(String revision, int index, long positionMs, boolean playing) throws Exception {
        JSONObject payload = new JSONObject();
        payload.put("revision", revision);
        payload.put("nativeSequence", ++sequence);
        payload.put("nativeTimeMs", host.now);
        payload.put("index", index);
        payload.put("trackId", index >= 0 && index < host.tracks.size() ? host.tracks.get(index).id : "");
        payload.put("positionMs", positionMs);
        payload.put("durationMs", index >= 0 && index < host.tracks.size() ? host.tracks.get(index).durationMs : 0L);
        payload.put("isPlaying", playing);
        return payload;
    }

    private void trackChanged(int index, String reason) throws Exception {
        trackChanged(CAR_QUEUE, index, reason);
    }

    private void trackChanged(String revision, int index, String reason) throws Exception {
        JSONObject payload = payload(revision, index, 0L, true);
        payload.put("reason", reason);
        reporter.onEvent("trackChanged", payload);
    }

    // One position tick a second while playing, like the service's ticker.
    private void play(int index, int fromSecond, int toSecond) throws Exception {
        for (int second = fromSecond; second <= toSecond; second++) {
            host.now = T0 + second * 1000L;
            reporter.onEvent("positionChanged", payload(CAR_QUEUE, index, second * 1000L, true));
        }
    }

    private JSONObject only() {
        assertEquals(1, reported.size());
        return reported.get(0).event;
    }

    @Test
    public void reportsACompletedPlayWithTheFieldsJsPosts() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 30);
        host.now = T0 + 31_000L;
        trackChanged(1, "auto");

        JSONObject event = only();
        assertEquals("server-1", reported.get(0).serverId);
        assertFalse(event.getString("client_event_id").isEmpty());
        assertTrue(event.isNull("track_id"));
        assertTrue(event.isNull("global_track_uid"));
        assertEquals("u1", event.getString("track_entity_uid"));
        assertTrue(event.isNull("track_path"));
        assertEquals("First", event.getString("title"));
        assertEquals("Band", event.getString("artist"));
        assertEquals("Record", event.getString("album"));
        assertEquals("2025-11-29T07:06:40.000Z", event.getString("started_at"));
        assertEquals("2025-11-29T07:07:11.000Z", event.getString("ended_at"));
        assertEquals(30.0, event.getDouble("played_seconds"), 0.001);
        assertEquals(200.0, event.getDouble("track_duration_seconds"), 0.001);
        assertEquals(0.15, event.getDouble("completion_ratio"), 0.0001);
        assertTrue(event.getBoolean("was_completed"));
        assertFalse(event.getBoolean("was_skipped"));
        assertTrue(event.isNull("play_source_type"));
        assertTrue(event.isNull("play_source_id"));
        assertTrue(event.isNull("play_source_name"));
        assertEquals("Band", event.getString("context_artist"));
        assertEquals("Record", event.getString("context_album"));
        assertTrue(event.isNull("context_playlist_id"));
        assertEquals("android", event.getString("device_type"));
        assertEquals("listen-android", event.getString("app_platform"));
        assertTrue(event.isNull("playback_session"));
    }

    @Test
    public void marksPlaysACarDroveAsCarPlays() throws Exception {
        host.car = true;
        trackChanged(0, "playlist");
        play(0, 0, 10);
        trackChanged(1, "auto");

        assertEquals("car", only().getString("device_type"));
    }

    @Test
    public void aCarConnectingMidTrackMakesItACarPlay() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 5);
        host.car = true;
        play(0, 6, 10);
        trackChanged(1, "auto");

        assertEquals("car", only().getString("device_type"));
    }

    @Test
    public void dropsPlaysUnderTwoSecondsUnlessCompleted() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 1);
        trackChanged(2, "seek"); // skipped after 1 s: dropped
        assertTrue(reported.isEmpty());

        play(2, 0, 1);
        reporter.onEvent("queueEnded", payload(CAR_QUEUE, 2, 1000L, false));

        JSONObject event = only();
        assertEquals("Third", event.getString("title"));
        assertTrue(event.getBoolean("was_completed"));
        assertEquals(1.0, event.getDouble("played_seconds"), 0.001);
    }

    @Test
    public void countsOnlyForwardStepsOfAtMostFiveSecondsWhilePlaying() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 10);
        // A seek forward (no markSeek) jumps 50 s: not listening time.
        host.now = T0 + 11_000L;
        reporter.onEvent("positionChanged", payload(CAR_QUEUE, 0, 60_000L, true));
        // Paused ticks do not count either.
        reporter.onEvent("positionChanged", payload(CAR_QUEUE, 0, 64_000L, false));
        reporter.onEvent("positionChanged", payload(CAR_QUEUE, 0, 65_000L, true));
        // An explicit seek moves the cursor without counting.
        reporter.markSeek(68_000L);
        reporter.onEvent("positionChanged", payload(CAR_QUEUE, 0, 69_000L, true));
        // Checkpoints may step their interval plus 1.5 s.
        JSONObject checkpoint = payload(CAR_QUEUE, 0, 75_000L, true);
        checkpoint.put("checkpointMs", 5000L);
        reporter.onEvent("playEventCheckpoint", checkpoint);
        trackChanged(2, "seek");

        JSONObject event = only();
        // 10 s, then 60 -> 65 (a paused tick does not move the cursor, as in
        // JS), 68 -> 69 after the seek, and the 6 s checkpoint step.
        assertEquals(10 + 5 + 1 + 6, event.getDouble("played_seconds"), 0.001);
        assertTrue(event.getBoolean("was_skipped"));
        assertFalse(event.getBoolean("was_completed"));
    }

    @Test
    public void followsJsCompletionRulesForTransitions() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 10);
        trackChanged(1, "seek"); // next index: completed
        play(1, 0, 10);
        trackChanged(0, "seek"); // previous: skipped
        play(0, 0, 10);
        trackChanged(0, "repeat"); // repeat-one: completed, new play
        play(0, 0, 10);
        host.repeat = "all";
        trackChanged(2, "seek"); // jump: skipped
        play(2, 0, 10);
        trackChanged(0, "seek"); // wrap with repeat all: completed

        assertEquals(5, reported.size());
        boolean[] completed = {true, false, true, false, true};
        for (int index = 0; index < completed.length; index++) {
            JSONObject event = reported.get(index).event;
            assertEquals(completed[index], event.getBoolean("was_completed"));
            assertEquals(!completed[index], event.getBoolean("was_skipped"));
        }
        assertNotEquals(
            reported.get(2).event.getString("client_event_id"),
            reported.get(3).event.getString("client_event_id")
        );
        JSONObject third = reported.get(4).event;
        assertEquals("Third", third.getString("title"));
        assertTrue(third.isNull("track_duration_seconds"));
        assertTrue(third.isNull("completion_ratio"));
        assertTrue(third.isNull("context_album"));
        assertEquals("", third.getString("album"));
    }

    @Test
    public void aNextTheListenerAskedForSkipsEvenToTheNextIndex() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 30);
        reporter.markUserSkip();
        trackChanged(1, "seek"); // Next from the car: skipped
        play(1, 0, 30);
        trackChanged(2, "seek"); // A Smart Mix handoff, no request: completed
        play(2, 0, 30);
        reporter.markUserSkip();
        host.now += NativePlayReporter.USER_SKIP_WINDOW_MS + 1;
        host.repeat = "all";
        trackChanged(0, "seek"); // A request that never moved has expired
        play(0, 0, 10);
        reporter.markUserSkip();
        trackChanged(1, "auto"); // The track ended before the request landed

        assertEquals(4, reported.size());
        assertTrue(reported.get(0).event.getBoolean("was_skipped"));
        assertTrue(reported.get(1).event.getBoolean("was_completed"));
        assertTrue(reported.get(2).event.getBoolean("was_completed"));
        assertTrue(reported.get(3).event.getBoolean("was_completed"));
    }

    @Test
    public void aReplacedQueueInterruptsThePlayAndJsQueuesAreNotReported() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 20);
        // JS loads its own queue.
        host.revision = "js-queue";
        reporter.onEvent("stateChanged", payload("js-queue", 0, 0L, true));
        trackChanged("js-queue", 1, "auto");
        reporter.onEvent("queueEnded", payload("js-queue", 1, 0L, false));

        JSONObject event = only();
        assertEquals("First", event.getString("title"));
        assertFalse(event.getBoolean("was_completed"));
        assertFalse(event.getBoolean("was_skipped"));
        assertEquals(20.0, event.getDouble("played_seconds"), 0.001);
    }

    @Test
    public void startsAPlayFromProgressWhenNoTransitionWasSeen() throws Exception {
        play(1, 0, 10);
        // A state read reports a move native did not announce.
        host.now = T0 + 11_000L;
        reporter.onEvent("stateChanged", payload(CAR_QUEUE, 2, 0L, true));
        reporter.onEvent("queueEnded", payload(CAR_QUEUE, 2, 0L, false));

        assertEquals(2, reported.size());
        assertEquals("Second", reported.get(0).event.getString("title"));
        assertTrue(reported.get(0).event.getBoolean("was_completed"));
        assertEquals(10.0, reported.get(0).event.getDouble("played_seconds"), 0.001);
        assertEquals("Third", reported.get(1).event.getString("title"));
    }

    @Test
    public void recoversThePlayAProcessDeathLeftOpen() throws Exception {
        host.car = true;
        trackChanged(0, "playlist");
        play(0, 0, 9);
        JSONObject checkpoint = payload(CAR_QUEUE, 0, 10_000L, true);
        checkpoint.put("checkpointMs", 5000L);
        host.now = T0 + 10_000L;
        reporter.onEvent("playEventCheckpoint", checkpoint);
        // Later ticks are lost with the process.
        play(0, 11, 14);
        assertTrue(openPlay.exists());
        assertTrue(reported.isEmpty());

        // A new process: the profile may be gone, the play keeps its server.
        host.serverId = null;
        host.now = T0 + 3_600_000L;
        NativePlayReporter restarted = newReporter();
        restarted.recoverOpenPlay();

        JSONObject event = only();
        assertEquals("server-1", reported.get(0).serverId);
        assertEquals("First", event.getString("title"));
        assertEquals(10.0, event.getDouble("played_seconds"), 0.001);
        assertEquals("2025-11-29T07:06:50.000Z", event.getString("ended_at"));
        assertFalse(event.getBoolean("was_completed"));
        assertFalse(event.getBoolean("was_skipped"));
        assertEquals("car", event.getString("device_type"));
        assertFalse(openPlay.exists());

        restarted.recoverOpenPlay();
        assertEquals(1, reported.size());
    }

    @Test
    public void finishingTheServiceEndsTheOpenPlay() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 12);
        reporter.finish();

        assertEquals(12.0, only().getDouble("played_seconds"), 0.001);
        assertFalse(openPlay.exists());
    }

    @Test
    public void discardingDropsTheOpenPlay() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 12);
        reporter.discard();
        reporter.finish();

        assertTrue(reported.isEmpty());
        assertFalse(openPlay.exists());
    }

    @Test
    public void aCastSessionEndsTheLocalPlayAndOpensNoneUntilItEnds() throws Exception {
        trackChanged(0, "playlist");
        play(0, 0, 20);
        host.now = T0 + 21_000L;
        reporter.setRemotePlayback(true);

        JSONObject local = only();
        assertEquals(20.0, local.getDouble("played_seconds"), 0.001);
        assertFalse(local.getBoolean("was_completed"));
        assertFalse(local.getBoolean("was_skipped"));
        assertFalse(openPlay.exists());

        // The paused local player moving with the receiver opens nothing.
        trackChanged(1, "seek");
        play(1, 22, 60);
        reporter.onEvent("queueEnded", payload(CAR_QUEUE, 1, 60_000L, false));
        assertEquals(1, reported.size());
        assertFalse(openPlay.exists());

        // Back on the phone, the next playing event opens a play again.
        reporter.setRemotePlayback(false);
        play(1, 61, 70);
        trackChanged(2, "auto");
        assertEquals(2, reported.size());
        JSONObject after = reported.get(1).event;
        assertEquals("u2", after.getString("track_entity_uid"));
        assertEquals(9.0, after.getDouble("played_seconds"), 0.001);
        assertEquals("android", after.getString("device_type"));
    }

    @Test
    public void savedPlaysKeepTheirDeviceType() throws Exception {
        NativePlayReporter.Session play = new NativePlayReporter.Session();
        play.clientEventId = "id";
        play.revision = "";
        play.trackId = "g1";
        play.entityUid = "u1";
        play.title = "First";
        play.artist = "Band";
        play.album = "Record";
        play.startedAtMs = T0;
        play.updatedAtMs = T0;
        play.deviceType = "cast";

        NativePlayReporter.Session restored =
            NativePlayReporter.sessionFromJson(NativePlayReporter.sessionJson(play));

        assertEquals("cast", NativePlayReporter.deviceType(restored));
        play.deviceType = null;
        play.car = true;
        assertEquals("car", NativePlayReporter.deviceType(play));
    }
}
