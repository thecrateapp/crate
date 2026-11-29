package app.cratemusic.crate;

import android.util.Log;

import androidx.annotation.Nullable;

import org.json.JSONObject;

import java.io.File;
import java.util.concurrent.Executor;
import java.util.concurrent.RejectedExecutionException;

/**
 * Wires {@link NativePlayReporter} to its durable {@link NativePlayOutbox} and
 * the device API (Android Auto AA5). The service feeds it its events on the
 * main thread; posting runs on {@code ioExecutor}. Pending plays are sent on
 * start, right after each play, when the network comes back, when JS writes
 * a device profile, and on each entry's backoff. Signing out on the phone
 * (JS clears the profile) drops them, as JS drops its own queue.
 */
final class NativePlayReporting {
    private static final String TAG = "CrateNativePlays";
    static final String OUTBOX_FILE = "native_play_outbox.json";
    static final String OPEN_PLAY_FILE = "native_open_play.json";
    static final int MAX_OUTBOX_ENTRIES = 500;
    static final long MIN_RESCHEDULE_MS = 1_000L;

    /** Runs work on the main thread later (a Handler in the service). */
    interface Scheduler {
        void schedule(Runnable task, long delayMs);

        void cancel(Runnable task);
    }

    private final DeviceProfileStore store;
    private final DeviceApiClient client;
    private final NativePlayReporter.Host host;
    private final Executor ioExecutor;
    private final Scheduler scheduler;
    private final NativePlayOutbox outbox;
    private final NativePlayReporter reporter;
    private final Runnable flushTrigger = this::requestFlush;
    private final DeviceProfileStore.Listener profileListener = this::onProfileChanged;
    private final NativePlayOutbox.Poster poster = new NativePlayOutbox.Poster() {
        @Nullable
        @Override
        public String serverId() {
            return currentServerId();
        }

        @Override
        public DeviceApiClient.Result post(String path, JSONObject body) {
            return client.post(path, body);
        }
    };
    private volatile boolean released = false;

    NativePlayReporting(
        File directory,
        DeviceProfileStore store,
        DeviceApiClient client,
        NativePlayReporter.Host host,
        Executor ioExecutor,
        Scheduler scheduler
    ) {
        this.store = store;
        this.client = client;
        this.host = host;
        this.ioExecutor = ioExecutor;
        this.scheduler = scheduler;
        this.outbox = new NativePlayOutbox(
            new File(directory, OUTBOX_FILE),
            MAX_OUTBOX_ENTRIES,
            host::nowWallMs
        );
        this.reporter = new NativePlayReporter(
            host,
            this::queue,
            new File(directory, OPEN_PLAY_FILE)
        );
    }

    /** Service start: report a play the last process left open, then send. */
    void start() {
        reporter.recoverOpenPlay();
        store.addListener(profileListener);
        scheduleFlush(0L);
    }

    void onEvent(String eventName, @Nullable JSONObject payload) {
        reporter.onEvent(eventName, payload);
    }

    void markSeek(long positionMs) {
        reporter.markSeek(positionMs);
    }

    void markUserSkip() {
        reporter.markUserSkip();
    }

    void onNetworkAvailable() {
        scheduleFlush(0L);
    }

    /** Service end: the open play is queued; sending resumes next start. */
    void release() {
        reporter.finish();
        released = true;
        store.removeListener(profileListener);
        scheduler.cancel(flushTrigger);
    }

    NativePlayOutbox outbox() {
        return outbox;
    }

    private void queue(String serverId, JSONObject playEvent) {
        if (outbox.enqueue(serverId, playEvent)) scheduleFlush(0L);
    }

    private void onProfileChanged(
        @Nullable DeviceProfileStore.Profile profile,
        @Nullable DeviceProfileStore.ClearReason reason
    ) {
        if (profile != null) {
            scheduleFlush(0L);
            return;
        }
        if (reason != DeviceProfileStore.ClearReason.CLEARED) return;
        // JS signed out or switched server: these plays belong to a listener
        // the phone no longer holds. A refused token (UNAUTHORIZED) keeps
        // them for the profile JS mints next.
        scheduler.schedule(reporter::discard, 0L);
        execute(outbox::clear);
    }

    private void scheduleFlush(long delayMs) {
        if (released) return;
        scheduler.cancel(flushTrigger);
        scheduler.schedule(flushTrigger, Math.max(0L, delayMs));
    }

    private void requestFlush() {
        execute(() -> {
            NativePlayOutbox.FlushResult result = outbox.flush(poster);
            if (result.sent > 0 || result.dropped > 0) {
                Log.i(TAG, "Play events sent=" + result.sent + " dropped=" + result.dropped
                    + " pending=" + result.waiting);
            }
            // Without a usable profile nothing is due: the profile listener
            // and the network callback wake the outbox up again.
            long next = outbox.nextAttemptAtMs(currentServerId());
            if (next < 0L) return;
            long delay = Math.max(MIN_RESCHEDULE_MS, next - host.nowWallMs());
            scheduler.schedule(() -> scheduleFlush(delay), 0L);
        });
    }

    private void execute(Runnable task) {
        try {
            ioExecutor.execute(task);
        } catch (RejectedExecutionException error) {
            Log.w(TAG, "Play outbox task skipped; the next start sends it");
        }
    }

    @Nullable
    private String currentServerId() {
        return host.serverId();
    }

    // The server id of the store's usable profile, or null without one.
    @Nullable
    static String serverIdOf(@Nullable DeviceProfileStore store, long nowWallMs) {
        DeviceProfileStore.Profile profile = store == null ? null : store.current();
        if (profile == null || profile.isExpired(nowWallMs)) return null;
        return profile.serverId;
    }
}
