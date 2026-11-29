package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.Arrays;
import org.junit.Test;

public class PlaybackCheckpointStoreTest {
    @Test
    public void serializesOnlySafeResumptionMetadata() {
        PlaybackCheckpointStore.Checkpoint checkpoint =
            new PlaybackCheckpointStore.Checkpoint(
                "revision-1",
                Arrays.asList(
                    new PlaybackCheckpointStore.SafeTrack(
                        "track-1",
                        "Track",
                        "Artist",
                        "Album",
                        "https://api.example/artwork/1?token=secret",
                        180_000L
                    )
                ),
                0,
                12_500L,
                "all",
                true
            );

        String serialized = PlaybackCheckpointStore.serialize(checkpoint);

        assertFalse(serialized.contains("secret"));
        assertFalse(serialized.contains("authorization"));
        assertFalse(serialized.contains("/stream"));
        assertTrue(serialized.contains("track-1"));

        PlaybackCheckpointStore.Checkpoint restored =
            PlaybackCheckpointStore.deserialize(serialized);
        assertEquals("revision-1", restored.revision);
        assertEquals(12_500L, restored.positionMs);
        assertEquals("https://api.example/artwork/1", restored.tracks.get(0).artwork);
    }

    @Test
    public void keepsEntityUidsSoNativeQueuesCanBeRebuilt() {
        NativeTrack track = new NativeTrack(
            "t1", "uid-1", "https://api.example/api/tracks/by-entity/uid-1/stream",
            "", "Song", "Artist", "Album", "", "", 1_000L, null
        );
        PlaybackCheckpointStore.Checkpoint checkpoint = new PlaybackCheckpointStore.Checkpoint(
            "native:abc",
            Arrays.asList(
                track.toSafeCheckpointTrack(),
                new PlaybackCheckpointStore.SafeTrack("t2", "Old", "", "", "", 0L)
            ),
            1,
            0L,
            "off",
            false
        );

        PlaybackCheckpointStore.Checkpoint restored =
            PlaybackCheckpointStore.deserialize(PlaybackCheckpointStore.serialize(checkpoint));

        assertEquals("uid-1", restored.tracks.get(0).entityUid);
        assertEquals("", restored.tracks.get(1).entityUid);
        assertEquals("uid-1", NativeTrack.fromCheckpoint(restored.tracks.get(0)).entityUid);
        assertEquals("", NativeTrack.fromCheckpoint(restored.tracks.get(0)).url);
        assertFalse(restored.deviceRefill);
    }

    @Test
    public void remembersThatANativeRadioRefillsThroughTheDeviceToken() {
        PlaybackCheckpointStore.Checkpoint radio = new PlaybackCheckpointStore.Checkpoint(
            "native:radio",
            Arrays.asList(new PlaybackCheckpointStore.SafeTrack("t1", "Song", "", "", "", 0L, "uid-1")),
            0,
            5_000L,
            "off",
            true,
            true
        );

        String serialized = PlaybackCheckpointStore.serialize(radio);
        PlaybackCheckpointStore.Checkpoint restored = PlaybackCheckpointStore.deserialize(serialized);

        assertTrue(restored.deviceRefill);
        // The flag is all that is kept: never the token or the descriptor.
        assertFalse(serialized.contains("crv_"));
        assertFalse(serialized.contains("seed"));
        assertFalse(
            PlaybackCheckpointStore.deserialize(
                PlaybackCheckpointStore.serialize(
                    new PlaybackCheckpointStore.Checkpoint("native:album", radio.tracks, 0, 0L, "off", true)
                )
            ).deviceRefill
        );
    }
}
