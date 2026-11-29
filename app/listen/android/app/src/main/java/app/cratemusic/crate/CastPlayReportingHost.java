package app.cratemusic.crate;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import androidx.annotation.Nullable;

import com.google.android.gms.cast.MediaInfo;
import com.google.android.gms.cast.MediaMetadata;
import com.google.android.gms.cast.MediaQueueItem;
import com.google.android.gms.cast.MediaStatus;
import com.google.android.gms.cast.framework.CastContext;
import com.google.android.gms.cast.framework.CastSession;
import com.google.android.gms.cast.framework.SessionManager;
import com.google.android.gms.cast.framework.SessionManagerListener;
import com.google.android.gms.cast.framework.media.RemoteMediaClient;

import org.json.JSONObject;

import java.io.File;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

// One process-wide CastPlayReporter, fed by whichever Cast session is
// connected, with its own outbox (cast_play_outbox.json) and open play
// (cast_open_play.json). Like CastQueueRefillHost it follows the
// SessionManager itself, so it keeps reporting with the WebView frozen. It
// also tells the playback service when a Cast session is connected, so the
// local reporter hands its plays over (NativePlayReporter.setRemotePlayback).
// Main thread.
final class CastPlayReportingHost {
    private static final String TAG = "CrateCastPlays";
    static final String OUTBOX_FILE = "cast_play_outbox.json";
    static final String OPEN_PLAY_FILE = "cast_open_play.json";
    // How long a play a dead process left open waits for its session to resume.
    static final long RECOVERY_GRACE_MS = 30_000L;
    static final long PROGRESS_INTERVAL_MS = 1_000L;

    interface RemotePlaybackListener {
        void onRemotePlaybackChanged(boolean active);
    }

    @Nullable
    private static CastPlayReportingHost shared;
    private static boolean remoteActive = false;
    private static final CopyOnWriteArrayList<RemotePlaybackListener> remoteListeners =
        new CopyOnWriteArrayList<>();

    private final CastPlayReporter reporter;
    @Nullable
    private CastSession boundSession;
    @Nullable
    private RemoteMediaClient boundClient;

    private final RemoteMediaClient.Callback clientCallback = new RemoteMediaClient.Callback() {
        @Override
        public void onStatusUpdated() {
            sample();
        }

        @Override
        public void onQueueStatusUpdated() {
            sample();
        }

        @Override
        public void onMetadataUpdated() {
            sample();
        }
    };

    private final RemoteMediaClient.ProgressListener progressListener = (progressMs, durationMs) -> sample();

    private final SessionManagerListener<CastSession> sessionListener =
        new SessionManagerListener<CastSession>() {
            @Override
            public void onSessionStarted(CastSession session, String sessionId) {
                bind(session);
            }

            @Override
            public void onSessionResumed(CastSession session, boolean wasSuspended) {
                bind(session);
            }

            @Override
            public void onSessionSuspended(CastSession session, int reason) {
                unbindClient();
                reporter.onSuspended();
            }

            @Override
            public void onSessionEnded(CastSession session, int error) {
                unbindClient();
                boundSession = null;
                reporter.onSessionEnded();
                setRemoteActive(false);
            }

            @Override
            public void onSessionResumeFailed(CastSession session, int error) {
                // A play the last process left open cannot come back.
                reporter.expireSuspended();
                setRemoteActive(false);
            }

            @Override
            public void onSessionStartFailed(CastSession session, int error) {}

            @Override
            public void onSessionStarting(CastSession session) {}

            @Override
            public void onSessionEnding(CastSession session) {}

            @Override
            public void onSessionResuming(CastSession session, String sessionId) {}
        };

    private CastPlayReportingHost(CastPlayReporter reporter) {
        this.reporter = reporter;
    }

    // Null when Cast is unavailable in this build or on this device.
    @Nullable
    static CastPlayReportingHost get(Context context) {
        if (shared != null) return shared;
        Context appContext = context.getApplicationContext();
        try {
            SessionManager sessions = CastContext.getSharedInstance(appContext).getSessionManager();
            DeviceProfileStore profiles = DeviceProfileStore.get(appContext);
            Handler main = new Handler(Looper.getMainLooper());
            ExecutorService io = Executors.newSingleThreadExecutor(runnable -> {
                Thread thread = new Thread(runnable, "crate-cast-plays");
                thread.setDaemon(true);
                return thread;
            });
            NativePlayReporting.Account account = new NativePlayReporting.Account() {
                @Nullable
                @Override
                public String serverId() {
                    return NativePlayReporting.serverIdOf(profiles, System.currentTimeMillis());
                }

                @Override
                public long nowWallMs() {
                    return System.currentTimeMillis();
                }
            };
            File directory = appContext.getFilesDir();
            NativePlayReporting reporting = new NativePlayReporting(
                directory,
                OUTBOX_FILE,
                profiles,
                new DeviceApiClient(profiles),
                account,
                io,
                new NativePlayReporting.Scheduler() {
                    @Override
                    public void schedule(Runnable task, long delayMs) {
                        main.postDelayed(task, delayMs);
                    }

                    @Override
                    public void cancel(Runnable task) {
                        main.removeCallbacks(task);
                    }
                },
                sink -> new CastPlayReporter(account, sink, new File(directory, OPEN_PLAY_FILE))
            );
            CastPlayReporter reporter = (CastPlayReporter) reporting.reporter();
            CastPlayReportingHost host = new CastPlayReportingHost(reporter);
            reporting.start();
            main.postDelayed(reporter::expireSuspended, RECOVERY_GRACE_MS);
            registerNetworkCallback(appContext, main, reporting);
            sessions.addSessionManagerListener(host.sessionListener, CastSession.class);
            CastSession current = sessions.getCurrentCastSession();
            if (current != null && current.isConnected()) host.bind(current);
            shared = host;
            return host;
        } catch (RuntimeException error) {
            Log.w(TAG, "Cast play reporting is unavailable.", error);
            return null;
        }
    }

    /** The app asked the receiver for another track. */
    static void markUserSkip() {
        CastPlayReportingHost host = shared;
        if (host != null) host.reporter.markUserSkip();
    }

    /** A Cast session is connected: the receiver, not this phone, plays. */
    static boolean isRemoteActive() {
        return remoteActive;
    }

    static void addRemotePlaybackListener(RemotePlaybackListener listener) {
        remoteListeners.addIfAbsent(listener);
    }

    static void removeRemotePlaybackListener(RemotePlaybackListener listener) {
        remoteListeners.remove(listener);
    }

    private static void setRemoteActive(boolean active) {
        if (remoteActive == active) return;
        remoteActive = active;
        for (RemotePlaybackListener listener : remoteListeners) listener.onRemotePlaybackChanged(active);
    }

    private static void registerNetworkCallback(Context context, Handler main, NativePlayReporting reporting) {
        ConnectivityManager connectivity = context.getSystemService(ConnectivityManager.class);
        if (connectivity == null) return;
        try {
            connectivity.registerDefaultNetworkCallback(new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network network) {
                    main.post(reporting::onNetworkAvailable);
                }
            });
        } catch (RuntimeException error) {
            Log.w(TAG, "Cast play network callback not registered", error);
        }
    }

    private void bind(@Nullable CastSession session) {
        RemoteMediaClient client = session == null || !session.isConnected()
            ? null
            : session.getRemoteMediaClient();
        if (client == null) return;
        setRemoteActive(true);
        if (boundClient == client) {
            boundSession = session;
            sample();
            return;
        }
        unbindClient();
        boundSession = session;
        boundClient = client;
        client.registerCallback(clientCallback);
        client.addProgressListener(progressListener, PROGRESS_INTERVAL_MS);
        sample();
    }

    private void unbindClient() {
        RemoteMediaClient client = boundClient;
        boundClient = null;
        if (client == null) return;
        client.unregisterCallback(clientCallback);
        client.removeProgressListener(progressListener);
    }

    private void sample() {
        CastSession session = boundSession;
        RemoteMediaClient client = boundClient;
        if (session == null || client == null) return;
        try {
            reporter.onSample(sampleOf(session.getSessionId(), client));
        } catch (RuntimeException error) {
            // Never let play reporting end the Cast session.
            Log.w(TAG, "Cast play sample failed.", error);
        }
    }

    private static CastPlayReporter.Sample sampleOf(@Nullable String castSessionId, RemoteMediaClient client) {
        MediaStatus status = client.getMediaStatus();
        if (status == null) {
            return new CastPlayReporter.Sample(
                castSessionId,
                MediaQueueItem.INVALID_ITEM_ID,
                null,
                CastPlayReporter.State.IDLE,
                CastPlayReporter.Idle.NONE,
                0L,
                0L
            );
        }
        int itemId = status.getCurrentItemId();
        MediaQueueItem item = RemoteCastReceiverQueue.queueItem(client, itemId);
        MediaInfo media = item != null && item.getMedia() != null ? item.getMedia() : client.getMediaInfo();
        JSONObject customData = RemoteCastReceiverQueue.windowCustomData(item);
        if (customData == null && media != null) customData = media.getCustomData();
        MediaMetadata metadata = media == null ? null : media.getMetadata();
        NativeTrack track = windowTrack(
            customData,
            metadata == null ? "" : metadata.getString(MediaMetadata.KEY_TITLE),
            metadata == null ? "" : metadata.getString(MediaMetadata.KEY_ARTIST),
            metadata == null ? "" : metadata.getString(MediaMetadata.KEY_ALBUM_TITLE),
            media == null ? 0L : media.getStreamDuration(),
            NativeCastQueueSource.current()
        );
        return new CastPlayReporter.Sample(
            castSessionId,
            itemId,
            track,
            state(status.getPlayerState()),
            idle(status.getIdleReason()),
            client.getApproximateStreamPosition(),
            client.getStreamDuration()
        );
    }

    // The track a receiver item of Crate's window plays: the service queue's
    // copy when the item's revision is still the queue's, else what the item
    // itself carries. Null for an item outside the window.
    @Nullable
    static NativeTrack windowTrack(
        @Nullable JSONObject customData,
        @Nullable String title,
        @Nullable String artist,
        @Nullable String album,
        long durationMs,
        @Nullable NativeCastQueueSource.Snapshot snapshot
    ) {
        JSONObject window = customData == null ? null : customData.optJSONObject(CastQueueRefill.WINDOW_KEY);
        String trackId = window == null ? "" : window.optString("trackId", "");
        if (trackId.isEmpty()) return null;
        String revision = window.optString("revision", "");
        if (snapshot != null && !revision.isEmpty() && revision.equals(snapshot.revision)) {
            int index = CastQueueWindowPlanner.resolveQueueIndex(
                snapshot.trackIds(),
                trackId,
                window.optInt("queueIndex", -1)
            );
            if (index >= 0) return snapshot.tracks.get(index);
        }
        return new NativeTrack(
            trackId,
            window.optString("entityUid", ""),
            "",
            "",
            title == null ? "" : title,
            artist == null ? "" : artist,
            album == null ? "" : album,
            "",
            "",
            Math.max(0L, durationMs),
            null
        );
    }

    static CastPlayReporter.State state(int playerState) {
        switch (playerState) {
            case MediaStatus.PLAYER_STATE_PLAYING:
                return CastPlayReporter.State.PLAYING;
            case MediaStatus.PLAYER_STATE_PAUSED:
                return CastPlayReporter.State.PAUSED;
            case MediaStatus.PLAYER_STATE_BUFFERING:
            case MediaStatus.PLAYER_STATE_LOADING:
                return CastPlayReporter.State.BUFFERING;
            default:
                return CastPlayReporter.State.IDLE;
        }
    }

    static CastPlayReporter.Idle idle(int idleReason) {
        switch (idleReason) {
            case MediaStatus.IDLE_REASON_FINISHED:
                return CastPlayReporter.Idle.FINISHED;
            case MediaStatus.IDLE_REASON_CANCELED:
            case MediaStatus.IDLE_REASON_INTERRUPTED:
            case MediaStatus.IDLE_REASON_ERROR:
                return CastPlayReporter.Idle.STOPPED;
            default:
                return CastPlayReporter.Idle.NONE;
        }
    }
}
