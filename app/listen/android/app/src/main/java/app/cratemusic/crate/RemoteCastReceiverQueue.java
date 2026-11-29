package app.cratemusic.crate;

import android.net.Uri;
import android.util.Log;

import androidx.annotation.Nullable;

import com.google.android.gms.cast.MediaInfo;
import com.google.android.gms.cast.MediaMetadata;
import com.google.android.gms.cast.MediaQueueItem;
import com.google.android.gms.cast.MediaStatus;
import com.google.android.gms.cast.framework.media.MediaQueue;
import com.google.android.gms.cast.framework.media.RemoteMediaClient;
import com.google.android.gms.common.api.PendingResult;
import com.google.android.gms.common.images.WebImage;

import org.json.JSONObject;

import java.util.List;

// CastQueueRefill's view of a connected receiver: RemoteMediaClient for the
// current item, repeat mode and queue commands, MediaQueue for the full item
// list (MediaStatus only carries the items around the current one). Its
// callbacks ask the refill to reconcile. Main thread.
final class RemoteCastReceiverQueue implements CastQueueRefill.ReceiverQueue {
    private static final String TAG = "CrateCastQueue";

    private final RemoteMediaClient client;
    private final Runnable onChange;

    private final RemoteMediaClient.Callback clientCallback = new RemoteMediaClient.Callback() {
        @Override
        public void onStatusUpdated() {
            onChange.run();
        }

        @Override
        public void onQueueStatusUpdated() {
            onChange.run();
        }
    };

    private final MediaQueue.Callback queueCallback = new MediaQueue.Callback() {
        @Override
        public void mediaQueueChanged() {
            onChange.run();
        }

        @Override
        public void itemsInsertedInRange(int insertIndex, int insertCount) {
            onChange.run();
        }

        @Override
        public void itemsRemovedAtIndexes(int[] indexes) {
            onChange.run();
        }

        @Override
        public void itemsUpdatedAtIndexes(int[] indexes) {
            onChange.run();
        }

        @Override
        public void itemsReloaded() {
            onChange.run();
        }
    };

    RemoteCastReceiverQueue(RemoteMediaClient client, Runnable onChange) {
        this.client = client;
        this.onChange = onChange;
    }

    boolean wraps(@Nullable RemoteMediaClient other) {
        return client == other;
    }

    void register() {
        client.registerCallback(clientCallback);
        MediaQueue queue = client.getMediaQueue();
        if (queue != null) queue.registerCallback(queueCallback);
    }

    void unregister() {
        client.unregisterCallback(clientCallback);
        MediaQueue queue = client.getMediaQueue();
        if (queue != null) queue.unregisterCallback(queueCallback);
    }

    @Override
    public boolean isReady() {
        return client.getMediaStatus() != null;
    }

    @Override
    public int currentItemId() {
        MediaStatus status = client.getMediaStatus();
        return status == null ? MediaQueueItem.INVALID_ITEM_ID : status.getCurrentItemId();
    }

    @Override
    public int[] itemIds() {
        MediaQueue queue = client.getMediaQueue();
        if (queue != null && queue.getItemCount() > 0) return queue.getItemIds();
        MediaStatus status = client.getMediaStatus();
        List<MediaQueueItem> items = status == null ? null : status.getQueueItems();
        if (items == null) return new int[0];
        int[] ids = new int[items.size()];
        for (int index = 0; index < ids.length; index++) ids[index] = items.get(index).getItemId();
        return ids;
    }

    @Override
    @Nullable
    public CastQueueWindowPlanner.ReceiverItem item(int itemId) {
        MediaQueueItem item = queueItem(client, itemId);
        return item == null ? null : CastQueueRefill.windowItem(itemId, windowCustomData(item));
    }

    @Override
    public boolean repeatSingle() {
        MediaStatus status = client.getMediaStatus();
        return status != null && status.getQueueRepeatMode() == MediaStatus.REPEAT_MODE_REPEAT_SINGLE;
    }

    @Override
    public void setRepeatSingle(boolean repeatSingle, CastQueueRefill.Completion done) {
        run(
            () -> client.queueSetRepeatMode(
                repeatSingle ? MediaStatus.REPEAT_MODE_REPEAT_SINGLE : MediaStatus.REPEAT_MODE_REPEAT_OFF,
                null
            ),
            done
        );
    }

    @Override
    public void remove(int[] itemIds, CastQueueRefill.Completion done) {
        run(() -> client.queueRemoveItems(itemIds, null), done);
    }

    @Override
    public void append(List<CastQueueRefill.WindowEntry> entries, CastQueueRefill.Completion done) {
        MediaQueueItem[] items = new MediaQueueItem[entries.size()];
        for (int index = 0; index < items.length; index++) items[index] = buildItem(entries.get(index));
        run(() -> client.queueInsertItems(items, MediaQueueItem.INVALID_ITEM_ID, null), done);
    }

    private interface Command {
        @Nullable
        PendingResult<RemoteMediaClient.MediaChannelResult> send();
    }

    private static void run(Command command, CastQueueRefill.Completion done) {
        try {
            PendingResult<RemoteMediaClient.MediaChannelResult> pending = command.send();
            if (pending == null) {
                done.complete(false);
                return;
            }
            pending.setResultCallback(result -> done.complete(result.getStatus().isSuccess()));
        } catch (RuntimeException error) {
            Log.w(TAG, "Cast queue command failed.", error);
            done.complete(false);
        }
    }

    static MediaQueueItem buildItem(CastQueueRefill.WindowEntry entry) {
        CastTicketClient.Media media = entry.media;
        MediaMetadata metadata = new MediaMetadata(MediaMetadata.MEDIA_TYPE_MUSIC_TRACK);
        metadata.putString(MediaMetadata.KEY_TITLE, media.title);
        metadata.putString(MediaMetadata.KEY_ARTIST, media.artist);
        metadata.putString(MediaMetadata.KEY_ALBUM_TITLE, media.album);
        if (entry.artworkUrl != null) metadata.addImage(new WebImage(Uri.parse(entry.artworkUrl)));
        JSONObject customData = CastQueueRefill.windowCustomData(
            entry.target.trackId,
            entry.target.queueIndex,
            entry.revision,
            entry.entityUid
        );
        MediaInfo.Builder info = new MediaInfo.Builder(media.streamUrl)
            .setContentType(media.contentType)
            .setStreamType(MediaInfo.STREAM_TYPE_BUFFERED)
            .setMetadata(metadata)
            .setCustomData(customData);
        if (media.durationMs > 0) info.setStreamDuration(media.durationMs);
        return new MediaQueueItem.Builder(info.build())
            .setAutoplay(true)
            .setCustomData(customData)
            .build();
    }

    // The receiver's copy of an item: from the latest status when it is
    // there, else from MediaQueue's cache (asking it to fetch when missing).
    @Nullable
    static MediaQueueItem queueItem(RemoteMediaClient client, int itemId) {
        MediaStatus status = client.getMediaStatus();
        MediaQueueItem item = status == null ? null : status.getQueueItemById(itemId);
        if (item != null) return item;
        MediaQueue queue = client.getMediaQueue();
        if (queue == null) return null;
        int index = queue.indexOfItemWithId(itemId);
        return index < 0 ? null : queue.getItemAtIndex(index, true);
    }

    @Nullable
    static JSONObject windowCustomData(@Nullable MediaQueueItem item) {
        if (item == null) return null;
        JSONObject customData = item.getCustomData();
        if (customData != null && customData.has(CastQueueRefill.WINDOW_KEY)) return customData;
        MediaInfo media = item.getMedia();
        JSONObject mediaData = media == null ? null : media.getCustomData();
        return mediaData != null && mediaData.has(CastQueueRefill.WINDOW_KEY) ? mediaData : customData;
    }
}
