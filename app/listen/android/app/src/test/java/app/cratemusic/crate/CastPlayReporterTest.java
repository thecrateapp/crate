package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.util.ArrayList;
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
public class CastPlayReporterTest {
    private static final long T0 = 1_764_400_000_000L; // 2025-11-29T07:06:40Z
    private static final String SESSION = "receiver-session-1";

    private static final NativeTrack FIRST = track("g1", "u1", "First", 200_000L);
    private static final NativeTrack SECOND = track("g2", "u2", "Second", 180_000L);
    private static final NativeTrack THIRD = track("g3", "", "Third", 120_000L);

    private final class Account implements NativePlayReporting.Account {
        String serverId = "server-1";

        @Override
        public String serverId() {
            return serverId;
        }

        @Override
        public long nowWallMs() {
            return now;
        }
    }

    @Rule
    public TemporaryFolder folder = new TemporaryFolder();

    private final Account account = new Account();
    private final List<JSONObject> reported = new ArrayList<>();
    private long now = T0;
    private File openPlay;
    private CastPlayReporter reporter;

    @Before
    public void setUp() {
        openPlay = new File(folder.getRoot(), CastPlayReportingHost.OPEN_PLAY_FILE);
        reporter = newReporter();
    }

    private CastPlayReporter newReporter() {
        return new CastPlayReporter(account, (serverId, event) -> reported.add(event), openPlay);
    }

    private static NativeTrack track(String id, String entityUid, String title, long durationMs) {
        return new NativeTrack(id, entityUid, "", "", title, "Band", "Record", "", "", durationMs, null);
    }

    private static CastPlayReporter.Sample sample(
        String session,
        int itemId,
        NativeTrack track,
        CastPlayReporter.State state,
        long positionMs
    ) {
        return new CastPlayReporter.Sample(
            session,
            itemId,
            track,
            state,
            CastPlayReporter.Idle.NONE,
            positionMs,
            track == null ? 0L : track.durationMs
        );
    }

    private void at(long second, int itemId, NativeTrack track, CastPlayReporter.State state, long positionMs) {
        now = T0 + second * 1000L;
        reporter.onSample(sample(SESSION, itemId, track, state, positionMs));
    }

    // One progress tick a second while the receiver plays item itemId from
    // fromPosition (seconds), starting at wall second fromSecond.
    private void playFor(int itemId, NativeTrack track, long fromSecond, long fromPosition, long seconds) {
        for (long step = 0; step <= seconds; step++) {
            at(fromSecond + step, itemId, track, CastPlayReporter.State.PLAYING, (fromPosition + step) * 1000L);
        }
    }

    private void idle(long second, int itemId, CastPlayReporter.Idle reason) {
        now = T0 + second * 1000L;
        reporter.onSample(new CastPlayReporter.Sample(
            SESSION, itemId, null, CastPlayReporter.State.IDLE, reason, 0L, 0L
        ));
    }

    private JSONObject only() {
        assertEquals(1, reported.size());
        return reported.get(0);
    }

    @Test
    public void reportsTheReceiverAdvancingOnItsOwnAsACompletedCastPlay() throws Exception {
        at(0, 1, FIRST, CastPlayReporter.State.BUFFERING, 0L);
        playFor(1, FIRST, 1, 0, 197);
        // Two seconds without a sample: the receiver finished the item and
        // started the next one a second ago.
        at(201, 2, SECOND, CastPlayReporter.State.PLAYING, 1_000L);

        JSONObject event = only();
        assertEquals("u1", event.getString("track_entity_uid"));
        assertTrue(event.isNull("track_path"));
        assertEquals("First", event.getString("title"));
        assertEquals("2025-11-29T07:06:40.000Z", event.getString("started_at"));
        assertEquals("2025-11-29T07:10:00.000Z", event.getString("ended_at"));
        assertEquals(199.0, event.getDouble("played_seconds"), 0.001);
        assertEquals(200.0, event.getDouble("track_duration_seconds"), 0.001);
        assertEquals(0.995, event.getDouble("completion_ratio"), 0.0001);
        assertTrue(event.getBoolean("was_completed"));
        assertFalse(event.getBoolean("was_skipped"));
        assertEquals("cast", event.getString("device_type"));
        assertEquals("listen-android", event.getString("app_platform"));
        assertTrue(event.isNull("play_source_type"));

        // The next play started when the receiver switched and counts since.
        playFor(2, SECOND, 202, 2, 10);
        idle(213, 2, CastPlayReporter.Idle.STOPPED);
        JSONObject next = reported.get(1);
        assertEquals("u2", next.getString("track_entity_uid"));
        assertEquals("2025-11-29T07:10:00.000Z", next.getString("started_at"));
        assertEquals(13.0, next.getDouble("played_seconds"), 0.001);
        assertFalse(next.getBoolean("was_completed"));
        assertFalse(next.getBoolean("was_skipped"));
    }

    @Test
    public void aMoveBeforeTheEndIsASkip() throws Exception {
        playFor(1, FIRST, 0, 0, 40);
        // The TV remote: the next item starts at once.
        at(41, 2, SECOND, CastPlayReporter.State.PLAYING, 0L);

        JSONObject event = only();
        assertEquals(41.0, event.getDouble("played_seconds"), 0.001);
        assertTrue(event.getBoolean("was_skipped"));
        assertFalse(event.getBoolean("was_completed"));
    }

    @Test
    public void countsWhatTheReceiverPlayedWhileThePhoneSlept() throws Exception {
        playFor(1, FIRST, 0, 0, 5);
        // No sample for 60 s: the receiver played on.
        at(65, 1, FIRST, CastPlayReporter.State.PLAYING, 65_000L);
        // A seek ahead on the TV: the jump does not count.
        at(66, 1, FIRST, CastPlayReporter.State.PLAYING, 150_000L);
        at(67, 1, FIRST, CastPlayReporter.State.PLAYING, 151_000L);
        idle(68, 1, CastPlayReporter.Idle.STOPPED);

        assertEquals(67.0, only().getDouble("played_seconds"), 0.001);
    }

    @Test
    public void aPausedReceiverAddsNothing() throws Exception {
        playFor(1, FIRST, 0, 0, 10);
        at(11, 1, FIRST, CastPlayReporter.State.PAUSED, 10_500L);
        at(300, 1, FIRST, CastPlayReporter.State.PAUSED, 10_500L);
        playFor(1, FIRST, 301, 10, 5);
        idle(307, 1, CastPlayReporter.Idle.STOPPED);

        assertEquals(16.5, only().getDouble("played_seconds"), 0.001);
    }

    @Test
    public void theQueueFinishingCompletesThePlayAndIdleOpensNone() throws Exception {
        playFor(3, THIRD, 0, 110, 9);
        idle(10, 3, CastPlayReporter.Idle.FINISHED);
        idle(11, 3, CastPlayReporter.Idle.FINISHED);

        JSONObject event = only();
        assertTrue(event.getBoolean("was_completed"));
        // Without an entity the track id is the path, as JS sends it.
        assertTrue(event.isNull("track_entity_uid"));
        assertEquals("g3", event.getString("track_path"));
        assertEquals(10.0, event.getDouble("played_seconds"), 0.001);
        assertFalse(openPlay.exists());
    }

    @Test
    public void aStopMidTrackInterruptsAndAReloadTheAppAskedForSkips() throws Exception {
        playFor(1, FIRST, 0, 0, 30);
        idle(31, 1, CastPlayReporter.Idle.STOPPED);
        assertFalse(reported.get(0).getBoolean("was_skipped"));
        assertFalse(reported.get(0).getBoolean("was_completed"));

        playFor(2, SECOND, 40, 0, 20);
        now = T0 + 61_000L;
        reporter.markUserSkip();
        idle(62, 2, CastPlayReporter.Idle.STOPPED);
        assertTrue(reported.get(1).getBoolean("was_skipped"));
        assertEquals(2, reported.size());
    }

    @Test
    public void dropsPlaysUnderTwoSecondsUnlessCompleted() throws Exception {
        playFor(1, FIRST, 0, 0, 0);
        at(1, 2, SECOND, CastPlayReporter.State.PLAYING, 0L);
        assertTrue(reported.isEmpty());
    }

    @Test
    public void repeatOneCompletesEachLoop() throws Exception {
        playFor(3, THIRD, 0, 100, 18);
        // Back near the start of the same item after its end.
        at(21, 3, THIRD, CastPlayReporter.State.PLAYING, 1_000L);
        playFor(3, THIRD, 22, 2, 5);

        JSONObject first = only();
        assertTrue(first.getBoolean("was_completed"));
        assertEquals(20.0, first.getDouble("played_seconds"), 0.001);

        // A backward seek mid-track is not a loop.
        at(30, 3, THIRD, CastPlayReporter.State.PLAYING, 0L);
        assertEquals(1, reported.size());
    }

    @Test
    public void aLostConnectionThatComesBackContinuesThePlay() throws Exception {
        playFor(1, FIRST, 0, 0, 20);
        reporter.onSuspended();
        at(50, 1, FIRST, CastPlayReporter.State.PLAYING, 50_000L);
        idle(51, 1, CastPlayReporter.Idle.STOPPED);

        assertEquals(51.0, only().getDouble("played_seconds"), 0.001);
    }

    @Test
    public void aSessionEndingAfterALostConnectionEndsWhereItWasLost() throws Exception {
        playFor(1, FIRST, 0, 0, 20);
        reporter.onSuspended();
        now = T0 + 90_000L;
        reporter.onSessionEnded();

        JSONObject event = only();
        assertEquals(20.0, event.getDouble("played_seconds"), 0.001);
        assertEquals("2025-11-29T07:07:00.000Z", event.getString("ended_at"));
        assertFalse(event.getBoolean("was_completed"));
    }

    @Test
    public void stoppingTheSessionMidTrackInterruptsThePlay() throws Exception {
        playFor(1, FIRST, 0, 0, 20);
        now = T0 + 20_500L;
        reporter.onSessionEnded();

        JSONObject event = only();
        assertEquals(20.5, event.getDouble("played_seconds"), 0.001);
        assertFalse(event.getBoolean("was_completed"));
        assertFalse(event.getBoolean("was_skipped"));
        assertFalse(openPlay.exists());
    }

    @Test
    public void adoptsThePlayADeadProcessLeftWhenItsSessionResumes() throws Exception {
        playFor(1, FIRST, 0, 0, 30);
        assertTrue(openPlay.exists());

        reporter = newReporter();
        reporter.recoverOpenPlay();
        at(40, 1, FIRST, CastPlayReporter.State.PLAYING, 40_000L);
        idle(41, 1, CastPlayReporter.Idle.STOPPED);

        JSONObject event = only();
        assertEquals("2025-11-29T07:06:40.000Z", event.getString("started_at"));
        assertEquals(41.0, event.getDouble("played_seconds"), 0.001);
    }

    @Test
    public void reportsTheLeftPlayAsInterruptedWhenAnotherSessionComes() throws Exception {
        playFor(1, FIRST, 0, 0, 30);

        reporter = newReporter();
        reporter.recoverOpenPlay();
        now = T0 + 100_000L;
        reporter.onSample(sample("receiver-session-2", 7, SECOND, CastPlayReporter.State.PLAYING, 0L));

        JSONObject left = only();
        assertFalse(left.getBoolean("was_completed"));
        assertFalse(left.getBoolean("was_skipped"));
        assertEquals(30.0, left.getDouble("played_seconds"), 0.001);
        assertEquals("2025-11-29T07:07:10.000Z", left.getString("ended_at"));
    }

    @Test
    public void reportsTheLeftPlayAsInterruptedWhenNoSessionComesBack() throws Exception {
        playFor(1, FIRST, 0, 0, 30);

        reporter = newReporter();
        reporter.recoverOpenPlay();
        reporter.expireSuspended();
        reporter.expireSuspended();

        assertEquals(30.0, only().getDouble("played_seconds"), 0.001);
        assertFalse(openPlay.exists());
    }

    @Test
    public void ignoresItemsOutsideCratesWindow() throws Exception {
        playFor(9, null, 0, 0, 30);
        assertTrue(reported.isEmpty());
        assertFalse(openPlay.exists());

        playFor(1, FIRST, 31, 0, 10);
        at(42, 9, null, CastPlayReporter.State.PLAYING, 0L);
        assertFalse(only().getBoolean("was_skipped"));
    }

    @Test
    public void discardDropsTheOpenPlay() throws Exception {
        playFor(1, FIRST, 0, 0, 10);
        reporter.discard();
        reporter.onSessionEnded();
        assertTrue(reported.isEmpty());
        assertFalse(openPlay.exists());
    }
}
