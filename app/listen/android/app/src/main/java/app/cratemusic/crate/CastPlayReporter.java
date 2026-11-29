package app.cratemusic.crate;

import android.util.Log;

import androidx.annotation.Nullable;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.util.UUID;

/**
 * Plays on the default Cast receiver, reported by native (phase CR). JS gets
 * no progress while it casts and the local player is paused, so whoever owns
 * the queue revision cannot report them (D4); the rule for Cast is: while a
 * Cast session is connected, native reports every play the receiver makes of
 * Crate's window (items carrying {@code crateWindow} custom data), whatever
 * revision the window came from. JS's tracker and {@link NativePlayReporter}
 * report nothing in that time, and each ends its local play when the session
 * starts. When the session ends, ownership goes back to them.
 *
 * <p>It follows {@code RemoteMediaClient} through {@link Sample}s (status
 * updates and a one-second progress tick) with the rules JS's tracker and
 * {@link NativePlayReporter} use, adapted to a player this process does not
 * drive and may only hear from now and then (the phone sleeps):
 *
 * <ul>
 *   <li>listened time grows by each forward step of the receiver's position
 *       that is no longer than the wall time since the previous sample plus
 *       1.5 s (a longer step is a seek, which does not count);</li>
 *   <li>when the receiver moves on between two samples, the old item is
 *       credited the time it kept playing until the move (at most to its end):
 *       the move happened when the new item's position says it started;</li>
 *   <li>a play that reached its end (within 3 s) completes; a move to another
 *       item before that skips it; the receiver going idle (stopped, replaced),
 *       a foreign item, or the session ending interrupts it; the receiver's
 *       {@code FINISHED} idle reason completes it; the same item jumping back
 *       to its start after its end (repeat one) completes it and opens
 *       another;</li>
 *   <li>a play under 2 s is dropped unless it completed; completion ratio is
 *       listened time over the duration, capped at 1.</li>
 * </ul>
 *
 * <p>A lost connection suspends the play: when the session resumes on the
 * same item it goes on, crediting what the receiver played meanwhile; when it
 * ends instead, the play ends where the connection was lost. The open play is
 * saved on disk, so a process death while casting suspends it the same way:
 * the next start adopts it when the resumed session still plays that item,
 * else reports it as interrupted. The payload is
 * {@link NativePlayReporter#buildPlayEvent}'s with {@code device_type} {@code cast}.
 */
final class CastPlayReporter implements NativePlayReporting.Reporter {
    private static final String TAG = "CrateCastPlays";
    static final String DEVICE_TYPE = "cast";
    // Position may run ahead of the wall clock by this much between samples.
    static final double PROGRESS_SLACK_SECONDS = NativePlayReporter.CHECKPOINT_TICK_SLACK_SECONDS;
    // A play whose position gets this close to its end has reached it.
    static final double END_SLACK_SECONDS = 3.0;
    // A reload or queue command from the app marks the move it causes this long.
    static final long USER_SKIP_WINDOW_MS = 10_000L;
    // The open play is saved at least this often while it plays.
    static final long SAVE_INTERVAL_MS = 5_000L;

    enum State {
        PLAYING,
        PAUSED,
        BUFFERING,
        IDLE
    }

    enum Idle {
        NONE,
        // The receiver played the item (or the queue) to its end.
        FINISHED,
        // Stopped, replaced by another load, or failed.
        STOPPED
    }

    /** The receiver as one status read shows it. */
    static final class Sample {
        final String castSessionId;
        final int itemId;
        // The Crate window item playing, or null for none or a foreign item.
        @Nullable
        final NativeTrack track;
        final State state;
        final Idle idle;
        final long positionMs;
        final long durationMs;

        Sample(
            String castSessionId,
            int itemId,
            @Nullable NativeTrack track,
            State state,
            Idle idle,
            long positionMs,
            long durationMs
        ) {
            this.castSessionId = castSessionId == null ? "" : castSessionId;
            this.itemId = itemId;
            this.track = track;
            this.state = state == null ? State.IDLE : state;
            this.idle = idle == null ? Idle.NONE : idle;
            this.positionMs = Math.max(0L, positionMs);
            this.durationMs = Math.max(0L, durationMs);
        }
    }

    private static final class Play {
        final NativePlayReporter.Session record;
        String castSessionId;
        int itemId;
        // The last sample: its wall time is record.updatedAtMs and its
        // position record.lastKnownSeconds.
        boolean playing;
        // The connection dropped (or the process died) since that sample.
        boolean suspended;
        long savedAtMs;

        Play(NativePlayReporter.Session record) {
            this.record = record;
        }
    }

    private final NativePlayReporting.Account account;
    private final NativePlayReporter.Sink sink;
    @Nullable
    private final File openPlayFile;
    @Nullable
    private Play play;
    private long userSkipAtMs = -1L;

    CastPlayReporter(
        NativePlayReporting.Account account,
        NativePlayReporter.Sink sink,
        @Nullable File openPlayFile
    ) {
        this.account = account;
        this.sink = sink;
        this.openPlayFile = openPlayFile;
    }

    /**
     * The play a dead process left open: kept suspended until a session
     * shows whether the receiver still plays it ({@link #onSample}), the
     * session ends, or {@link #expireSuspended} gives up on it.
     */
    @Override
    public synchronized void recoverOpenPlay() {
        if (openPlayFile == null || !openPlayFile.exists()) return;
        JSONObject raw = NativePlayReporter.readJson(openPlayFile);
        Play recovered = raw == null ? null : playFromJson(raw);
        if (recovered == null) {
            deleteOpenPlay();
            return;
        }
        Play current = play;
        if (current != null) close(current, NativePlayReporter.Reason.INTERRUPTED, account.nowWallMs());
        recovered.suspended = true;
        play = recovered;
    }

    /** The owner goes away: the play ends where it was last seen. */
    @Override
    public synchronized void finish() {
        Play current = play;
        if (current != null) close(current, NativePlayReporter.Reason.INTERRUPTED, current.record.updatedAtMs);
    }

    /** Signed out on the phone: the open play is not reported. */
    @Override
    public synchronized void discard() {
        play = null;
        deleteOpenPlay();
    }

    /** The app asked the receiver for another track (Next, a jump, a reload). */
    synchronized void markUserSkip() {
        userSkipAtMs = account.nowWallMs();
    }

    /** The connection to the receiver dropped; the session may resume. */
    synchronized void onSuspended() {
        Play current = play;
        if (current == null || current.suspended) return;
        current.suspended = true;
        save(current, account.nowWallMs());
    }

    /** The session ended (stopped, disconnected, or it never resumed). */
    synchronized void onSessionEnded() {
        Play current = play;
        if (current == null) return;
        long now = account.nowWallMs();
        boolean credit = !current.suspended;
        NativePlayReporter.Reason reason = tail(current, now, credit) && credit
            ? NativePlayReporter.Reason.COMPLETED
            : NativePlayReporter.Reason.INTERRUPTED;
        close(current, reason, credit ? now : current.record.updatedAtMs);
    }

    /** A suspended play no session came back for: it ends where it was. */
    synchronized void expireSuspended() {
        Play current = play;
        if (current == null || !current.suspended) return;
        close(current, NativePlayReporter.Reason.INTERRUPTED, current.record.updatedAtMs);
    }

    /** One status read of the connected receiver. */
    synchronized void onSample(Sample sample) {
        if (sample == null) return;
        long now = account.nowWallMs();
        Play current = play;
        if (current == null) {
            begin(sample, now, -1L);
            return;
        }
        boolean sameSession = sample.castSessionId.equals(current.castSessionId);
        if (sameSession && continues(current, sample)) {
            long restartAt = now - sample.positionMs;
            if (wrapped(current, sample, restartAt)) {
                // Repeat one: the item played to its end and started over.
                tail(current, restartAt, !current.suspended);
                close(current, NativePlayReporter.Reason.COMPLETED, restartAt);
                begin(sample, now, restartAt);
                return;
            }
            current.suspended = false;
            advance(current, sample, now);
            if (now - current.savedAtMs >= SAVE_INTERVAL_MS) save(current, now);
            return;
        }
        if (!sameSession) {
            // Another session: the old one is over, wherever its play was.
            close(current, NativePlayReporter.Reason.INTERRUPTED, current.record.updatedAtMs);
            begin(sample, now, -1L);
            return;
        }

        long switchAt = switchTime(current, sample, now);
        boolean credit = !current.suspended;
        boolean reachedEnd = tail(current, switchAt, credit);
        boolean skipped = userSkipped(now);
        NativePlayReporter.Reason reason;
        if (sample.state == State.IDLE && sample.idle == Idle.FINISHED) {
            reason = NativePlayReporter.Reason.COMPLETED;
        } else if (reachedEnd) {
            reason = NativePlayReporter.Reason.COMPLETED;
        } else if (skipped) {
            reason = NativePlayReporter.Reason.SKIPPED;
        } else if (sample.state == State.IDLE || sample.track == null || current.suspended) {
            // Stopped, replaced or foreign; or the item changed while this
            // process could not follow it, so how it ended is unknown.
            reason = NativePlayReporter.Reason.INTERRUPTED;
        } else {
            // The receiver moved on before the end: the TV remote, the
            // notification or another sender skipped it.
            reason = NativePlayReporter.Reason.SKIPPED;
        }
        boolean wasPlaying = current.playing && credit;
        close(current, reason, credit ? switchAt : current.record.updatedAtMs);
        begin(sample, now, wasPlaying ? switchAt : -1L);
    }

    // The sample still shows the item the play is about.
    private static boolean continues(Play current, Sample sample) {
        return sample.track != null &&
            sample.state != State.IDLE &&
            sample.itemId == current.itemId &&
            sample.track.id.equals(current.record.trackId);
    }

    // The same item is back near its start after playing to its end.
    private static boolean wrapped(Play current, Sample sample, long restartAt) {
        double duration = current.record.durationSeconds;
        double position = seconds(sample.positionMs);
        if (duration <= 0 || position >= current.record.lastKnownSeconds - PROGRESS_SLACK_SECONDS) return false;
        double projected = current.record.lastKnownSeconds;
        if (current.playing && !current.suspended) {
            projected += Math.max(0L, restartAt - current.record.updatedAtMs) / 1000.0;
        }
        return projected >= duration - END_SLACK_SECONDS;
    }

    // When the receiver left the play's item: when the new item, playing
    // from its start, says it began; else now.
    private static long switchTime(Play current, Sample sample, long now) {
        if (sample.track == null || sample.state != State.PLAYING) return now;
        long startedAt = now - sample.positionMs;
        return startedAt >= current.record.updatedAtMs ? startedAt : now;
    }

    // Credits the time the item kept playing after the last sample, up to
    // endAt and at most to its end; true when the play reached its end.
    private static boolean tail(Play current, long endAt, boolean credit) {
        NativePlayReporter.Session record = current.record;
        double duration = record.durationSeconds;
        if (credit && current.playing) {
            double elapsed = Math.max(0L, endAt - record.updatedAtMs) / 1000.0;
            double remaining = duration > 0 ? Math.max(0.0, duration - record.lastKnownSeconds) : elapsed;
            double played = Math.min(elapsed, remaining);
            record.listenedSeconds += played;
            record.lastKnownSeconds += played;
        }
        return duration > 0 && record.lastKnownSeconds >= duration - END_SLACK_SECONDS;
    }

    private static void advance(Play current, Sample sample, long now) {
        NativePlayReporter.Session record = current.record;
        if (sample.durationMs > 0L) record.durationSeconds = seconds(sample.durationMs);
        double position = seconds(sample.positionMs);
        double wall = Math.max(0L, now - record.updatedAtMs) / 1000.0;
        double delta = position - record.lastKnownSeconds;
        // The receiver's position only moves while it plays; a step longer
        // than the time that passed is a seek.
        if (delta > 0 && delta <= wall + PROGRESS_SLACK_SECONDS) record.listenedSeconds += delta;
        record.lastKnownSeconds = position;
        record.updatedAtMs = now;
        current.playing = sample.state == State.PLAYING;
    }

    private boolean userSkipped(long now) {
        boolean skipped = userSkipAtMs >= 0L && now - userSkipAtMs <= USER_SKIP_WINDOW_MS;
        userSkipAtMs = -1L;
        return skipped;
    }

    // Opens a play for the sample's item, if it shows one. With startedAt
    // (the move from a play that was playing), the new item is credited what
    // it played since then.
    private void begin(Sample sample, long now, long startedAt) {
        if (sample.track == null || sample.state == State.IDLE) {
            play = null;
            deleteOpenPlay();
            return;
        }
        NativeTrack track = sample.track;
        NativePlayReporter.Session record = new NativePlayReporter.Session();
        record.clientEventId = UUID.randomUUID().toString();
        record.serverId = account.serverId();
        record.revision = "";
        record.index = sample.itemId;
        record.trackId = track.id;
        record.entityUid = track.entityUid;
        record.title = track.title;
        record.artist = track.artist;
        record.album = track.album;
        record.durationSeconds = seconds(track.durationMs);
        record.listenedSeconds = 0;
        record.car = false;
        record.deviceType = DEVICE_TYPE;
        Play next = new Play(record);
        next.castSessionId = sample.castSessionId;
        next.itemId = sample.itemId;
        if (startedAt >= 0L && startedAt <= now) {
            record.startedAtMs = startedAt;
            record.updatedAtMs = startedAt;
            record.lastKnownSeconds = 0;
            next.playing = true;
            advance(next, sample, now);
        } else {
            record.startedAtMs = now;
            record.updatedAtMs = now;
            record.lastKnownSeconds = seconds(sample.positionMs);
            if (sample.durationMs > 0L) record.durationSeconds = seconds(sample.durationMs);
            next.playing = sample.state == State.PLAYING;
        }
        play = next;
        save(next, now);
    }

    private void close(Play finished, NativePlayReporter.Reason reason, long endedAtMs) {
        userSkipAtMs = -1L;
        play = null;
        // Queued before the open play is cleared: a death in between reports
        // it again under the same client_event_id, which the server dedups.
        NativePlayReporter.dispatch(account, sink, finished.record, reason, endedAtMs);
        deleteOpenPlay();
    }

    private void save(Play current, long now) {
        current.savedAtMs = now;
        if (openPlayFile == null) return;
        JSONObject raw = NativePlayReporter.sessionJson(current.record);
        if (raw == null) return;
        try {
            raw.put("castSessionId", current.castSessionId);
            raw.put("itemId", current.itemId);
            raw.put("playing", current.playing);
        } catch (JSONException error) {
            return;
        }
        NativePlayOutbox.writeAtomically(openPlayFile, raw.toString());
    }

    @Nullable
    private static Play playFromJson(JSONObject raw) {
        NativePlayReporter.Session record = NativePlayReporter.sessionFromJson(raw);
        String castSessionId = raw.optString("castSessionId", "");
        if (record == null || castSessionId.isEmpty() || record.trackId.isEmpty()) return null;
        record.deviceType = DEVICE_TYPE;
        Play restored = new Play(record);
        restored.castSessionId = castSessionId;
        restored.itemId = raw.optInt("itemId", -1);
        restored.playing = raw.optBoolean("playing", false);
        restored.savedAtMs = record.updatedAtMs;
        return restored;
    }

    private void deleteOpenPlay() {
        if (openPlayFile != null && openPlayFile.exists() && !openPlayFile.delete()) {
            Log.w(TAG, "Open Cast play not cleared");
        }
    }

    private static double seconds(long ms) {
        return ms <= 0L ? 0.0 : ms / 1000.0;
    }
}
