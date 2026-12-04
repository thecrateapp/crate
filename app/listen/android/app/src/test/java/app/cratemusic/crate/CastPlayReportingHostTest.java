package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertSame;

import com.google.android.gms.cast.MediaStatus;

import java.util.Arrays;

import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class CastPlayReportingHostTest {
    private static final NativeTrack FIRST =
        new NativeTrack("g1", "u1", "https://music.example/1", "", "First", "Band", "Record", "", "", 200_000L, null);
    private static final NativeTrack SECOND =
        new NativeTrack("g2", "u2", "https://music.example/2", "", "Second", "Band", "Record", "", "", 180_000L, null);

    private static NativeCastQueueSource.Snapshot snapshot(String revision) {
        return new NativeCastQueueSource.Snapshot(revision, Arrays.asList(FIRST, SECOND), "off");
    }

    @Test
    public void readsTheTrackFromTheServiceQueueWhileTheRevisionMatches() {
        JSONObject customData = CastQueueRefill.windowCustomData("g2", 1, "js:7", "u2");

        assertSame(SECOND, CastPlayReportingHost.windowTrack(customData, "x", "y", "z", 1L, snapshot("js:7")));
    }

    @Test
    public void fallsBackToWhatTheItemCarries() {
        JSONObject customData = CastQueueRefill.windowCustomData("g2", 1, "js:7", "u2");

        NativeTrack track = CastPlayReportingHost.windowTrack(
            customData, "Second", "Band", "Record", 181_000L, snapshot("js:8")
        );

        assertEquals("g2", track.id);
        assertEquals("u2", track.entityUid);
        assertEquals("Second", track.title);
        assertEquals("Band", track.artist);
        assertEquals("Record", track.album);
        assertEquals(181_000L, track.durationMs);

        NativeTrack withoutQueue = CastPlayReportingHost.windowTrack(customData, null, null, null, -1L, null);
        assertEquals("Unknown", withoutQueue.title);
        assertEquals(0L, withoutQueue.durationMs);
    }

    @Test
    public void itemsOutsideTheWindowHaveNoTrack() throws Exception {
        assertNull(CastPlayReportingHost.windowTrack(null, "t", "a", "b", 1L, snapshot("js:7")));
        JSONObject foreign = new JSONObject().put("crateCast", new JSONObject().put("itemId", "x"));
        assertNull(CastPlayReportingHost.windowTrack(foreign, "t", "a", "b", 1L, snapshot("js:7")));
    }

    @Test
    public void mapsReceiverStates() {
        assertEquals(CastPlayReporter.State.PLAYING, CastPlayReportingHost.state(MediaStatus.PLAYER_STATE_PLAYING));
        assertEquals(CastPlayReporter.State.PAUSED, CastPlayReportingHost.state(MediaStatus.PLAYER_STATE_PAUSED));
        assertEquals(CastPlayReporter.State.BUFFERING, CastPlayReportingHost.state(MediaStatus.PLAYER_STATE_BUFFERING));
        assertEquals(CastPlayReporter.State.BUFFERING, CastPlayReportingHost.state(MediaStatus.PLAYER_STATE_LOADING));
        assertEquals(CastPlayReporter.State.IDLE, CastPlayReportingHost.state(MediaStatus.PLAYER_STATE_IDLE));
        assertEquals(CastPlayReporter.State.IDLE, CastPlayReportingHost.state(MediaStatus.PLAYER_STATE_UNKNOWN));

        assertEquals(CastPlayReporter.Idle.FINISHED, CastPlayReportingHost.idle(MediaStatus.IDLE_REASON_FINISHED));
        assertEquals(CastPlayReporter.Idle.STOPPED, CastPlayReportingHost.idle(MediaStatus.IDLE_REASON_CANCELED));
        assertEquals(CastPlayReporter.Idle.STOPPED, CastPlayReportingHost.idle(MediaStatus.IDLE_REASON_INTERRUPTED));
        assertEquals(CastPlayReporter.Idle.STOPPED, CastPlayReportingHost.idle(MediaStatus.IDLE_REASON_ERROR));
        assertEquals(CastPlayReporter.Idle.NONE, CastPlayReportingHost.idle(MediaStatus.IDLE_REASON_NONE));
    }
}
