package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.os.Looper;

import androidx.media3.common.MediaItem;
import androidx.media3.common.Player;
import androidx.media3.common.SimpleBasePlayer;

import com.google.common.collect.ImmutableList;
import com.google.common.util.concurrent.Futures;
import com.google.common.util.concurrent.ListenableFuture;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;

// Native-owned queues (AA1): the revision rule, the checkpoint rebuild
// request and the facade player's hand-off of library items to the service.
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
public class NativeLibraryQueueTest {
    private static NativeTrack track(String id, String entityUid) {
        return new NativeTrack(id, entityUid, "", "", id, "", "", "", "", 0L, null);
    }

    @Test
    public void onlyNativeRevisionsAreNativeOwned() {
        assertTrue(CrateNativePlaybackService.isNativeOwnedRevision("native:5b0e"));
        assertFalse(CrateNativePlaybackService.isNativeOwnedRevision("js-revision"));
        assertFalse(CrateNativePlaybackService.isNativeOwnedRevision(""));
        assertFalse(CrateNativePlaybackService.isNativeOwnedRevision(null));
    }

    @Test
    public void rebuildsACheckpointFromItsEntityUidsAtTheCurrentTrack() {
        List<NativeTrack> tracks = Arrays.asList(
            track("a", "uid-a"),
            track("b", ""),
            track("c", "uid-c")
        );

        DeviceLibraryRepository.QueueRequest request =
            CrateNativePlaybackService.resumeRequestFor(tracks, 2);

        assertNull(request.node);
        assertEquals(Arrays.asList("track:uid-a", "track:uid-c"), request.itemIds);
        assertEquals("track:uid-c", request.startItemId);
        // Without the current track's uid there is nothing to start at.
        assertNull(CrateNativePlaybackService.resumeRequestFor(tracks, 1));
        assertNull(CrateNativePlaybackService.resumeRequestFor(tracks, 3));
        assertNull(CrateNativePlaybackService.resumeRequestFor(Collections.emptyList(), 0));
    }

    @Test
    public void aLongCheckpointKeepsAWindowAroundTheCurrentTrack() {
        List<NativeTrack> tracks = new ArrayList<>();
        for (int index = 0; index < 800; index++) tracks.add(track("t" + index, "uid-" + index));

        DeviceLibraryRepository.QueueRequest request =
            CrateNativePlaybackService.resumeRequestFor(tracks, 700);

        assertEquals(DeviceLibraryRepository.QUEUE_LIMIT, request.itemIds.size());
        assertEquals("track:uid-300", request.itemIds.get(0));
        assertTrue(request.itemIds.contains("track:uid-700"));
        assertEquals("track:uid-700", request.startItemId);
    }

    private static final class RecordingPlayer extends SimpleBasePlayer {
        final List<String> calls = new ArrayList<>();

        RecordingPlayer() {
            super(Looper.getMainLooper());
        }

        @Override
        protected State getState() {
            return new State.Builder()
                .setAvailableCommands(new Player.Commands.Builder().addAllCommands().build())
                .setPlaylist(ImmutableList.of(new MediaItemData.Builder("current").build()))
                .build();
        }

        @Override
        protected ListenableFuture<?> handleSetMediaItems(
            List<MediaItem> mediaItems,
            int startIndex,
            long startPositionMs
        ) {
            calls.add("set " + mediaItems.size());
            return Futures.immediateVoidFuture();
        }

        @Override
        protected ListenableFuture<?> handleAddMediaItems(int index, List<MediaItem> mediaItems) {
            calls.add("add " + mediaItems.size());
            return Futures.immediateVoidFuture();
        }
    }

    @Test
    public void libraryItemsGoToTheServiceAndOthersToTheDeck() {
        RecordingPlayer deck = new RecordingPlayer();
        List<String> intercepted = new ArrayList<>();
        CrateMixPlayer facade = new CrateMixPlayer(deck, new CrateMixPlayer.CommandInterceptor() {
            @Override
            public boolean interceptSetMediaItems(List<MediaItem> items, int startIndex, long positionMs) {
                intercepted.add("set " + items.get(0).mediaId + " " + startIndex + " " + positionMs);
                return items.get(0).mediaId.startsWith("library");
            }

            @Override
            public boolean interceptAddMediaItems(int index, List<MediaItem> items) {
                intercepted.add("add " + items.get(0).mediaId);
                return items.get(0).mediaId.startsWith("library");
            }
        });
        MediaItem library = new MediaItem.Builder().setMediaId("library-1").build();
        MediaItem other = new MediaItem.Builder().setMediaId("other").setUri("https://example.test/a").build();

        facade.setMediaItems(Collections.singletonList(library), 0, 5_000L);
        facade.addMediaItems(Collections.singletonList(library));
        assertTrue(deck.calls.isEmpty());

        facade.setMediaItems(Collections.singletonList(other), 0, 0L);
        facade.addMediaItems(Collections.singletonList(other));
        assertEquals(Arrays.asList("set 1", "add 1"), deck.calls);
        assertEquals("set library-1 0 5000", intercepted.get(0));
        assertEquals(4, intercepted.size());
    }
}
