package app.cratemusic.crate;

import android.util.Log;

import androidx.annotation.Nullable;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;
import java.util.UUID;

/**
 * Plays of the queues native owns (revision {@code native:*}: started from the
 * car, a voice request, or a resume rebuilt through the device API), reported
 * by native itself (Android Auto AA5, decision D4: whoever owns the queue
 * revision reports its plays). JS keeps reporting the queues it loads and
 * skips {@code native:*} ones, adopted or not.
 *
 * <p>It follows the same native events JS's play tracker follows
 * ({@code use-play-event-tracker.ts} through
 * {@code use-native-playback-reconciliation.ts}), with the same rules, so a
 * play reads the same server-side whoever reported it:
 *
 * <ul>
 *   <li>listened time grows by each forward position step of at most 5 s
 *       (checkpoints: their interval plus 1.5 s), only while playing; seeks
 *       and jumps do not count;</li>
 *   <li>a play under 2 s is dropped unless it completed;</li>
 *   <li>an automatic advance, a repeat, or a move to the next index completes
 *       the play; any other move skips it; the queue ending completes it;
 *       a replaced queue (or the service going away) interrupts it;</li>
 *   <li>completion ratio is listened time over the track duration, capped at 1.</li>
 * </ul>
 *
 * <p>The open play is saved with each checkpoint, so a process death loses at
 * most one checkpoint interval: the next start reports it as interrupted.
 * Finished plays go to {@link NativePlayOutbox} through the {@link Sink}.
 *
 * <p>While a Cast session is connected the receiver plays, not this player:
 * {@link CastPlayReporter} reports those plays, and this reporter ends the
 * local play when the session starts and opens none until it ends
 * ({@link #setRemotePlayback}).
 */
final class NativePlayReporter implements NativePlayReporting.Reporter {
    private static final String TAG = "CrateNativePlays";
    static final double MIN_PLAY_SECONDS = 2.0;
    static final double DELTA_CAP_SECONDS = 5.0;
    static final double CHECKPOINT_TICK_SLACK_SECONDS = 1.5;
    // How long a Next or a queue jump waits for the transition it causes.
    static final long USER_SKIP_WINDOW_MS = 5_000L;
    static final String DEVICE_TYPE_CAR = "car";
    // What JS reports on Android (getListenDeviceType / getListenAppPlatform),
    // so a phone play reads the same whoever reported it.
    static final String DEVICE_TYPE_PHONE = "android";
    static final String APP_PLATFORM = "listen-android";
    // CrateNativePlaybackService.NATIVE_REVISION_PREFIX (the service is opt-in
    // Media3 API, so it is not referenced from here).
    static final String NATIVE_REVISION_PREFIX = "native:";

    enum Reason {
        COMPLETED,
        SKIPPED,
        INTERRUPTED
    }

    /** What the reporter reads from the service. */
    interface Host extends NativePlayReporting.Account {
        // The track at index of the current queue when its revision is
        // revision, else null.
        @Nullable
        NativeTrack trackAt(String revision, int index);

        int queueSize();

        // "off", "one" or "all".
        String repeatMode();

        // A car (Android Auto, Android Automotive) controls the session now.
        boolean carConnected();

        // The server of the usable device profile, or null without one.
        @Nullable
        @Override
        String serverId();

        @Override
        long nowWallMs();
    }

    interface Sink {
        // A finished play of serverId's listener.
        void report(String serverId, JSONObject playEvent);
    }

    // A play under way; CastPlayReporter keeps its receiver plays in one too.
    static final class Session {
        String clientEventId;
        @Nullable
        String serverId;
        String revision;
        int index;
        String trackId;
        String entityUid;
        String title;
        String artist;
        String album;
        long startedAtMs;
        long updatedAtMs;
        double durationSeconds;
        double lastKnownSeconds;
        double listenedSeconds;
        boolean car;
        // Overrides the car/phone device type (a Cast receiver play).
        @Nullable
        String deviceType;
    }

    private final Host host;
    private final Sink sink;
    @Nullable
    private final File openPlayFile;
    @Nullable
    private Session session;
    private long userSkipAtMs = -1L;
    // A Cast session is connected: the receiver plays, not this player.
    private boolean remotePlayback = false;

    NativePlayReporter(Host host, Sink sink, @Nullable File openPlayFile) {
        this.host = host;
        this.sink = sink;
        this.openPlayFile = openPlayFile;
    }

    static boolean isNativeOwned(@Nullable String revision) {
        return revision != null && revision.startsWith(NATIVE_REVISION_PREFIX);
    }

    /**
     * A play the previous process left open (it died mid-track): reported as
     * interrupted with what its last checkpoint counted.
     */
    @Override
    public synchronized void recoverOpenPlay() {
        if (openPlayFile == null || !openPlayFile.exists()) return;
        Session recovered = readSession(openPlayFile);
        if (recovered != null) dispatch(recovered, Reason.INTERRUPTED, recovered.updatedAtMs);
        deleteOpenPlay();
    }

    /** The service is going away: the open play ends here. */
    @Override
    public synchronized void finish() {
        Session current = session;
        session = null;
        if (current != null) dispatch(current, Reason.INTERRUPTED, host.nowWallMs());
        deleteOpenPlay();
    }

    /** Signed out on the phone: the open play is not reported. */
    @Override
    public synchronized void discard() {
        session = null;
        deleteOpenPlay();
    }

    /**
     * The listener asked for another track (Next, a queue item, from the car,
     * the notification or the app). The transition it causes skips the play
     * even when it lands on the next index, as JS's own Next does; without it
     * a move to the next index completes the play (a Smart Mix handoff).
     */
    synchronized void markUserSkip() {
        userSkipAtMs = host.nowWallMs();
    }

    /**
     * A Cast session connected (true) or ended (false). Connecting ends the
     * play under way here, as interrupted: the receiver's plays are
     * {@link CastPlayReporter}'s. No play opens while it lasts; once it ends,
     * the next playing event opens one again.
     */
    synchronized void setRemotePlayback(boolean active) {
        if (remotePlayback == active) return;
        remotePlayback = active;
        userSkipAtMs = -1L;
        if (active) end(Reason.INTERRUPTED);
    }

    /** A seek: the position moves without counting as listened. */
    synchronized void markSeek(long positionMs) {
        Session current = session;
        if (current == null) return;
        current.lastKnownSeconds = seconds(positionMs);
    }

    /** One native event, with the payload the service emits to JS. */
    synchronized void onEvent(String eventName, @Nullable JSONObject payload) {
        if (eventName == null || payload == null) return;
        String revision = payload.optString("revision", "");
        Session current = session;
        if (current != null && !current.revision.equals(revision)) {
            // Another queue replaced this one (JS loaded its own, or a new car
            // request): the play stops here.
            end(Reason.INTERRUPTED);
        }
        if (!isNativeOwned(revision) || remotePlayback) {
            if ("trackChanged".equals(eventName)) userSkipAtMs = -1L;
            return;
        }

        switch (eventName) {
            case "trackChanged":
                onTrackChanged(revision, payload);
                break;
            case "queueEnded":
                end(Reason.COMPLETED);
                break;
            case "playEventCheckpoint": {
                double cap = payload.optLong("checkpointMs", 0L) > 0L
                    ? payload.optLong("checkpointMs") / 1000.0 + CHECKPOINT_TICK_SLACK_SECONDS
                    : DELTA_CAP_SECONDS;
                onProgress(revision, payload, cap);
                saveOpenPlay();
                break;
            }
            case "positionChanged":
            case "stateChanged":
                onProgress(revision, payload, DELTA_CAP_SECONDS);
                break;
            default:
                break;
        }
    }

    private void onTrackChanged(String revision, JSONObject payload) {
        int index = payload.optInt("index", -1);
        String trackId = payload.optString("trackId", "");
        String reason = payload.optString("reason", "");
        Session current = session;
        boolean userSkip = userSkipAtMs >= 0L &&
            host.nowWallMs() - userSkipAtMs <= USER_SKIP_WINDOW_MS &&
            !"auto".equals(reason) &&
            !"repeat".equals(reason);
        userSkipAtMs = -1L;
        if (index < 0) return;
        if (current != null && current.index == index && current.trackId.equals(trackId)) {
            if ("repeat".equals(reason)) {
                rotate(Reason.COMPLETED, revision, payload);
            }
            return;
        }
        if (current == null) {
            start(revision, payload);
            return;
        }
        Reason flush = userSkip ? Reason.SKIPPED : transitionReason(reason, current.index, index);
        rotate(flush == null ? followReason(current.index, index) : flush, revision, payload);
    }

    private void onProgress(String revision, JSONObject payload, double maxDeltaSeconds) {
        if (!payload.optBoolean("isPlaying", false)) return;
        int index = payload.optInt("index", -1);
        if (index < 0) return;
        Session current = session;
        if (current == null) {
            current = start(revision, payload);
            if (current == null) return;
        } else if (current.index != index) {
            // A move native did not announce with trackChanged (a state read).
            current = rotate(followReason(current.index, index), revision, payload);
            if (current == null) return;
        }
        updateDuration(current, payload);
        double position = seconds(payload.optLong("positionMs", 0L));
        double delta = position - current.lastKnownSeconds;
        if (delta > 0 && delta <= maxDeltaSeconds) current.listenedSeconds += delta;
        current.lastKnownSeconds = position;
        current.updatedAtMs = host.nowWallMs();
        if (!current.car && host.carConnected()) current.car = true;
    }

    // nativeTransitionFlushReason in use-native-playback-reconciliation.ts.
    @Nullable
    private Reason transitionReason(String reason, int fromIndex, int toIndex) {
        if ("playlist".equals(reason)) return null;
        if ("auto".equals(reason) || "repeat".equals(reason)) return Reason.COMPLETED;
        return followReason(fromIndex, toIndex);
    }

    private Reason followReason(int fromIndex, int toIndex) {
        boolean sequentialNext = toIndex == fromIndex + 1 ||
            ("all".equals(host.repeatMode()) && fromIndex == host.queueSize() - 1 && toIndex == 0);
        return sequentialNext ? Reason.COMPLETED : Reason.SKIPPED;
    }

    @Nullable
    private Session rotate(Reason reason, String revision, JSONObject payload) {
        end(reason);
        return start(revision, payload);
    }

    private void end(Reason reason) {
        Session current = session;
        session = null;
        // Queued before the open play is cleared: a death in between reports
        // it again under the same client_event_id, which the server dedups.
        if (current != null) dispatch(current, reason, host.nowWallMs());
        deleteOpenPlay();
    }

    @Nullable
    private Session start(String revision, JSONObject payload) {
        int index = payload.optInt("index", -1);
        NativeTrack track = host.trackAt(revision, index);
        if (track == null) return null;
        Session next = new Session();
        next.clientEventId = UUID.randomUUID().toString();
        next.serverId = host.serverId();
        next.revision = revision;
        next.index = index;
        next.trackId = payload.optString("trackId", track.id);
        next.entityUid = track.entityUid;
        next.title = track.title;
        next.artist = track.artist;
        next.album = track.album;
        next.startedAtMs = host.nowWallMs();
        next.updatedAtMs = next.startedAtMs;
        next.durationSeconds = seconds(track.durationMs);
        updateDuration(next, payload);
        next.lastKnownSeconds = seconds(payload.optLong("positionMs", 0L));
        next.listenedSeconds = 0;
        next.car = host.carConnected();
        session = next;
        saveOpenPlay();
        return next;
    }

    // The player's duration once known, else the queue's (JS commits the
    // native duration, falling back to the track's).
    private static void updateDuration(Session target, JSONObject payload) {
        double duration = seconds(payload.optLong("durationMs", 0L));
        if (duration > 0) target.durationSeconds = duration;
    }

    private void dispatch(Session finished, Reason reason, long endedAtMs) {
        dispatch(host, sink, finished, reason, endedAtMs);
    }

    // Queues a finished play through sink, unless it is too short to count.
    static void dispatch(
        NativePlayReporting.Account account,
        Sink sink,
        Session finished,
        Reason reason,
        long endedAtMs
    ) {
        JSONObject event = buildPlayEvent(finished, reason, endedAtMs);
        if (event == null) return;
        // The listener the play started under; a profile cleared mid-track
        // (a refused token) still knows its server.
        String serverId = finished.serverId != null ? finished.serverId : account.serverId();
        if (serverId == null || serverId.isEmpty()) {
            Log.w(TAG, "Play event without a device profile; not reported");
            return;
        }
        try {
            sink.report(serverId, event);
        } catch (RuntimeException error) {
            Log.w(TAG, "Play event not queued", error);
        }
    }

    // The payload JS posts (dispatchPlayEvent in use-play-event-tracker.ts),
    // or null when the play is too short to count.
    @Nullable
    static JSONObject buildPlayEvent(Session finished, Reason reason, long endedAtMs) {
        double played = Math.max(0.0, finished.listenedSeconds);
        if (played < MIN_PLAY_SECONDS && reason != Reason.COMPLETED) return null;
        double duration = finished.durationSeconds;
        boolean hasDuration = duration > 0;
        JSONObject event = new JSONObject();
        try {
            event.put("client_event_id", finished.clientEventId);
            event.put("track_id", JSONObject.NULL);
            // The server resolves the global uid and the path from the entity.
            event.put("global_track_uid", JSONObject.NULL);
            event.put("track_entity_uid", nullIfEmpty(finished.entityUid));
            event.put("track_path", finished.entityUid.isEmpty() ? finished.trackId : JSONObject.NULL);
            event.put("title", finished.title);
            event.put("artist", finished.artist);
            event.put("album", finished.album);
            event.put("started_at", iso(finished.startedAtMs));
            event.put("ended_at", iso(Math.max(endedAtMs, finished.startedAtMs)));
            event.put("played_seconds", played);
            event.put("track_duration_seconds", hasDuration ? duration : JSONObject.NULL);
            event.put("completion_ratio", hasDuration ? Math.min(1.0, played / duration) : JSONObject.NULL);
            event.put("was_skipped", reason == Reason.SKIPPED);
            event.put("was_completed", reason == Reason.COMPLETED);
            // A car queue has no Listen play source (JS adopts it with none).
            event.put("play_source_type", JSONObject.NULL);
            event.put("play_source_id", JSONObject.NULL);
            event.put("play_source_name", JSONObject.NULL);
            event.put("context_artist", finished.artist);
            event.put("context_album", nullIfEmpty(finished.album));
            event.put("context_playlist_id", JSONObject.NULL);
            event.put("device_type", deviceType(finished));
            event.put("app_platform", APP_PLATFORM);
            event.put("playback_session", JSONObject.NULL);
        } catch (JSONException error) {
            return null;
        }
        return event;
    }

    static String deviceType(Session play) {
        if (play.deviceType != null && !play.deviceType.isEmpty()) return play.deviceType;
        return play.car ? DEVICE_TYPE_CAR : DEVICE_TYPE_PHONE;
    }

    private void saveOpenPlay() {
        Session current = session;
        if (openPlayFile == null || current == null) return;
        JSONObject raw = sessionJson(current);
        if (raw == null) return;
        NativePlayOutbox.writeAtomically(openPlayFile, raw.toString());
    }

    // The open play as saved on disk, or null when it cannot be written.
    @Nullable
    static JSONObject sessionJson(Session current) {
        JSONObject raw = new JSONObject();
        try {
            raw.put("clientEventId", current.clientEventId);
            raw.put("serverId", current.serverId == null ? JSONObject.NULL : current.serverId);
            raw.put("revision", current.revision);
            raw.put("index", current.index);
            raw.put("trackId", current.trackId);
            raw.put("entityUid", current.entityUid);
            raw.put("title", current.title);
            raw.put("artist", current.artist);
            raw.put("album", current.album);
            raw.put("startedAtMs", current.startedAtMs);
            raw.put("updatedAtMs", current.updatedAtMs);
            raw.put("durationSeconds", current.durationSeconds);
            raw.put("lastKnownSeconds", current.lastKnownSeconds);
            raw.put("listenedSeconds", current.listenedSeconds);
            raw.put("car", current.car);
            if (current.deviceType != null) raw.put("deviceType", current.deviceType);
        } catch (JSONException error) {
            return null;
        }
        return raw;
    }

    @Nullable
    private static Session readSession(File file) {
        JSONObject raw = readJson(file);
        Session restored = raw == null ? null : sessionFromJson(raw);
        return restored != null && isNativeOwned(restored.revision) ? restored : null;
    }

    // A saved file's JSON object, or null when it is missing or unreadable.
    @Nullable
    static JSONObject readJson(File file) {
        try (InputStream input = new FileInputStream(file)) {
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            byte[] chunk = new byte[4096];
            int read;
            while ((read = input.read(chunk)) != -1) buffer.write(chunk, 0, read);
            return new JSONObject(buffer.toString(StandardCharsets.UTF_8.name()));
        } catch (IOException | JSONException error) {
            return null;
        }
    }

    // The play sessionJson saved, or null when it is not a usable one.
    @Nullable
    static Session sessionFromJson(JSONObject raw) {
        Session restored = new Session();
        restored.clientEventId = raw.optString("clientEventId", "");
        restored.revision = raw.optString("revision", "");
        restored.serverId = raw.isNull("serverId") ? null : raw.optString("serverId", "");
        if (restored.clientEventId.isEmpty()) return null;
        restored.index = raw.optInt("index", -1);
        restored.trackId = raw.optString("trackId", "");
        restored.entityUid = raw.optString("entityUid", "");
        restored.title = raw.optString("title", "");
        restored.artist = raw.optString("artist", "");
        restored.album = raw.optString("album", "");
        restored.startedAtMs = raw.optLong("startedAtMs", 0L);
        restored.updatedAtMs = Math.max(restored.startedAtMs, raw.optLong("updatedAtMs", 0L));
        restored.durationSeconds = raw.optDouble("durationSeconds", 0.0);
        restored.lastKnownSeconds = raw.optDouble("lastKnownSeconds", 0.0);
        restored.listenedSeconds = raw.optDouble("listenedSeconds", 0.0);
        restored.car = raw.optBoolean("car", false);
        restored.deviceType = raw.has("deviceType") ? raw.optString("deviceType", "") : null;
        if (restored.startedAtMs <= 0L) return null;
        return restored;
    }

    private void deleteOpenPlay() {
        if (openPlayFile != null && openPlayFile.exists() && !openPlayFile.delete()) {
            Log.w(TAG, "Open play not cleared");
        }
    }

    private static Object nullIfEmpty(@Nullable String value) {
        return value == null || value.isEmpty() ? JSONObject.NULL : value;
    }

    private static double seconds(long ms) {
        return ms <= 0L ? 0.0 : ms / 1000.0;
    }

    // Date.toISOString() in JS: UTC with milliseconds.
    static String iso(long wallMs) {
        SimpleDateFormat format = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US);
        format.setTimeZone(TimeZone.getTimeZone("UTC"));
        return format.format(new Date(wallMs));
    }
}
