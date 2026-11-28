package app.cratemusic.crate;

import androidx.media3.common.ForwardingSimpleBasePlayer;
import androidx.media3.common.MediaItem;
import androidx.media3.common.Player;
import androidx.media3.common.util.UnstableApi;

import com.google.common.util.concurrent.Futures;
import com.google.common.util.concurrent.ListenableFuture;

import java.util.List;

@UnstableApi
final class CrateMixPlayer extends ForwardingSimpleBasePlayer {
    interface CommandInterceptor {
        default boolean beforePlay() {
            return true;
        }

        default void beforePause() {}

        default void beforeStop() {}

        default void beforeSeek(
            int mediaItemIndex,
            long positionMs,
            int seekCommand
        ) {}

        default void beforeRepeatModeChange(int repeatMode) {}

        // Media items a session controller sets or adds. Returning true
        // means the service loaded them itself (a library queue resolved
        // for a car or another media browser) and the active deck must not
        // receive them directly.
        default boolean interceptSetMediaItems(
            List<MediaItem> mediaItems,
            int startIndex,
            long startPositionMs
        ) {
            return false;
        }

        default boolean interceptAddMediaItems(int index, List<MediaItem> mediaItems) {
            return false;
        }
    }

    private static final CommandInterceptor NOOP_INTERCEPTOR =
        new CommandInterceptor() {};

    private Player activePlayer;
    private final CommandInterceptor commandInterceptor;

    CrateMixPlayer(Player initialPlayer) {
        this(initialPlayer, NOOP_INTERCEPTOR);
    }

    CrateMixPlayer(
        Player initialPlayer,
        CommandInterceptor commandInterceptor
    ) {
        super(initialPlayer);
        activePlayer = initialPlayer;
        this.commandInterceptor = commandInterceptor == null
            ? NOOP_INTERCEPTOR
            : commandInterceptor;
    }

    void promote(Player nextPlayer) {
        if (nextPlayer == null) {
            throw new IllegalArgumentException("Active player is required");
        }
        if (activePlayer == nextPlayer) {
            return;
        }
        setPlayer(nextPlayer);
        activePlayer = nextPlayer;
    }

    Player activePlayer() {
        return activePlayer;
    }

    @Override
    protected ListenableFuture<?> handleSetPlayWhenReady(
        boolean playWhenReady
    ) {
        if (playWhenReady && !commandInterceptor.beforePlay()) {
            return Futures.immediateVoidFuture();
        }
        if (
            playWhenReady &&
            activePlayer.getPlaybackState() == Player.STATE_ENDED &&
            activePlayer.getMediaItemCount() > 0
        ) {
            int index = activePlayer.getCurrentMediaItemIndex();
            commandInterceptor.beforeSeek(
                index,
                0L,
                Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM
            );
            activePlayer.seekTo(index, 0L);
        }
        if (!playWhenReady) {
            commandInterceptor.beforePause();
        }
        return super.handleSetPlayWhenReady(playWhenReady);
    }

    @Override
    protected ListenableFuture<?> handleStop() {
        commandInterceptor.beforeStop();
        return super.handleStop();
    }

    @Override
    protected ListenableFuture<?> handleSeek(
        int mediaItemIndex,
        long positionMs,
        int seekCommand
    ) {
        commandInterceptor.beforeSeek(
            mediaItemIndex,
            positionMs,
            seekCommand
        );
        return super.handleSeek(mediaItemIndex, positionMs, seekCommand);
    }

    @Override
    protected ListenableFuture<?> handleSetMediaItems(
        List<MediaItem> mediaItems,
        int startIndex,
        long startPositionMs
    ) {
        if (commandInterceptor.interceptSetMediaItems(mediaItems, startIndex, startPositionMs)) {
            return Futures.immediateVoidFuture();
        }
        return super.handleSetMediaItems(mediaItems, startIndex, startPositionMs);
    }

    @Override
    protected ListenableFuture<?> handleAddMediaItems(int index, List<MediaItem> mediaItems) {
        if (commandInterceptor.interceptAddMediaItems(index, mediaItems)) {
            return Futures.immediateVoidFuture();
        }
        return super.handleAddMediaItems(index, mediaItems);
    }

    @Override
    protected ListenableFuture<?> handleSetRepeatMode(int repeatMode) {
        commandInterceptor.beforeRepeatModeChange(repeatMode);
        return super.handleSetRepeatMode(repeatMode);
    }
}
