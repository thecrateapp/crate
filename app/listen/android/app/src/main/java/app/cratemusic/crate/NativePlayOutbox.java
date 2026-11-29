package app.cratemusic.crate;

import android.util.Log;

import androidx.annotation.Nullable;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * Play events native reported (Android Auto AA5), kept on disk until the
 * server takes them, so plays survive process death and offline driving.
 *
 * <p>Each entry is one {@code POST /api/me/play-events} body plus the server it
 * belongs to. The server deduplicates on {@code client_event_id} (unique per
 * user), so resending an event whose answer was lost is harmless. A 2xx or a
 * permanent 4xx removes the entry; a network failure, 5xx, 408 or 429 retries
 * it with backoff; without a usable profile (signed out, or a 401 cleared it)
 * entries wait untouched until JS writes a profile again. The file is
 * rewritten atomically (temp file + rename) and bounded to {@code maxEntries},
 * oldest dropped first, like the JS retry queue.
 */
final class NativePlayOutbox {
    private static final String TAG = "CrateNativePlays";
    static final String PLAY_EVENTS_PATH = "/api/me/play-events";
    static final long RETRY_BASE_MS = 30_000L;
    static final long RETRY_MAX_MS = 30L * 60_000L;

    private static final String ID_KEY = "id";
    private static final String SERVER_KEY = "serverId";
    private static final String PAYLOAD_KEY = "payload";
    private static final String ATTEMPTS_KEY = "attempts";
    private static final String NEXT_ATTEMPT_KEY = "nextAttemptAtMs";

    /** Where events go: the device API with the profile's token. */
    interface Poster {
        // The server id of the usable device profile, or null without one.
        @Nullable
        String serverId();

        DeviceApiClient.Result post(String path, JSONObject body);
    }

    interface Clock {
        long nowWallMs();
    }

    static final class FlushResult {
        final int sent;
        final int dropped;
        final int waiting;

        FlushResult(int sent, int dropped, int waiting) {
            this.sent = sent;
            this.dropped = dropped;
            this.waiting = waiting;
        }
    }

    private static final class Entry {
        final String id;
        final String serverId;
        final JSONObject payload;
        int attempts;
        long nextAttemptAtMs;

        Entry(String id, String serverId, JSONObject payload, int attempts, long nextAttemptAtMs) {
            this.id = id;
            this.serverId = serverId;
            this.payload = payload;
            this.attempts = attempts;
            this.nextAttemptAtMs = nextAttemptAtMs;
        }
    }

    private final File file;
    private final int maxEntries;
    private final Clock clock;
    private final List<Entry> entries = new ArrayList<>();
    private boolean flushing = false;

    NativePlayOutbox(File file, int maxEntries, Clock clock) {
        this.file = file;
        this.maxEntries = Math.max(1, maxEntries);
        this.clock = clock;
        load();
    }

    /**
     * Queues one play event for serverId. An event already queued (same
     * client_event_id, e.g. an open play recovered twice) is kept once.
     */
    synchronized boolean enqueue(String serverId, JSONObject payload) {
        if (serverId == null || serverId.isEmpty() || payload == null) return false;
        String id = payload.optString("client_event_id", "");
        if (id.isEmpty()) return false;
        for (Entry entry : entries) {
            if (entry.id.equals(id)) return false;
        }
        JSONObject copy;
        try {
            copy = new JSONObject(payload.toString());
        } catch (JSONException error) {
            return false;
        }
        entries.add(new Entry(id, serverId, copy, 0, 0L));
        while (entries.size() > maxEntries) entries.remove(0);
        persist();
        return true;
    }

    synchronized int size() {
        return entries.size();
    }

    /** Signing out (or switching server) drops pending plays, as JS does. */
    synchronized void clear() {
        if (entries.isEmpty()) return;
        entries.clear();
        persist();
    }

    /**
     * When the next entry of serverId is due, or -1 when nothing waits for
     * it. Entries of other servers wait for their own profile.
     */
    synchronized long nextAttemptAtMs(@Nullable String serverId) {
        long next = -1L;
        if (serverId == null) return next;
        for (Entry entry : entries) {
            if (!entry.serverId.equals(serverId)) continue;
            if (next < 0L || entry.nextAttemptAtMs < next) next = entry.nextAttemptAtMs;
        }
        return next;
    }

    /**
     * Sends every due entry of the current profile's server, oldest first.
     * Blocking (network): call it off the main thread. Concurrent calls
     * coalesce into the one already running.
     */
    FlushResult flush(Poster poster) {
        List<Entry> due = new ArrayList<>();
        synchronized (this) {
            if (flushing) return new FlushResult(0, 0, entries.size());
            String serverId = poster.serverId();
            if (serverId == null) return new FlushResult(0, 0, entries.size());
            long now = clock.nowWallMs();
            for (Entry entry : entries) {
                if (entry.serverId.equals(serverId) && entry.nextAttemptAtMs <= now) {
                    due.add(entry);
                }
            }
            if (due.isEmpty()) return new FlushResult(0, 0, entries.size());
            flushing = true;
        }
        int sent = 0;
        int dropped = 0;
        try {
            for (Entry entry : due) {
                DeviceApiClient.Result result = poster.post(PLAY_EVENTS_PATH, entry.payload);
                Disposition disposition = disposition(result);
                if (disposition == Disposition.WAIT) break;
                synchronized (this) {
                    if (disposition == Disposition.DELIVERED) {
                        sent += remove(entry) ? 1 : 0;
                    } else if (disposition == Disposition.DROP) {
                        Log.w(TAG, "Play event rejected status=" + result.status + "; dropped");
                        dropped += remove(entry) ? 1 : 0;
                    } else {
                        entry.attempts += 1;
                        entry.nextAttemptAtMs = clock.nowWallMs() + backoffMs(entry.attempts);
                    }
                }
            }
        } finally {
            synchronized (this) {
                flushing = false;
                persist();
            }
        }
        synchronized (this) {
            return new FlushResult(sent, dropped, entries.size());
        }
    }

    enum Disposition {
        DELIVERED,
        DROP,
        RETRY,
        // No usable profile, or the token was refused (the client cleared
        // the profile): keep everything as it is until JS writes a new one.
        WAIT
    }

    static Disposition disposition(DeviceApiClient.Result result) {
        switch (result.outcome) {
            case OK:
            case NOT_MODIFIED:
                return Disposition.DELIVERED;
            case NO_PROFILE:
            case UNAUTHORIZED:
                return Disposition.WAIT;
            case NETWORK_ERROR:
                return Disposition.RETRY;
            case FORBIDDEN:
                return Disposition.DROP;
            case HTTP_ERROR:
            default:
                int status = result.status;
                if (status == 408 || status == 429 || status >= 500 || status < 400) {
                    return Disposition.RETRY;
                }
                return Disposition.DROP;
        }
    }

    static long backoffMs(int attempts) {
        long delay = RETRY_BASE_MS;
        for (int index = 1; index < attempts && delay < RETRY_MAX_MS; index++) delay *= 2;
        return Math.min(delay, RETRY_MAX_MS);
    }

    private boolean remove(Entry target) {
        Iterator<Entry> iterator = entries.iterator();
        while (iterator.hasNext()) {
            if (iterator.next() == target) {
                iterator.remove();
                return true;
            }
        }
        return false;
    }

    private void load() {
        if (!file.exists()) return;
        try (InputStream input = new FileInputStream(file)) {
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int read;
            while ((read = input.read(chunk)) != -1) buffer.write(chunk, 0, read);
            JSONArray array = new JSONArray(buffer.toString(StandardCharsets.UTF_8.name()));
            for (int index = 0; index < array.length(); index++) {
                JSONObject raw = array.optJSONObject(index);
                if (raw == null) continue;
                String id = raw.optString(ID_KEY, "");
                String serverId = raw.optString(SERVER_KEY, "");
                JSONObject payload = raw.optJSONObject(PAYLOAD_KEY);
                if (id.isEmpty() || serverId.isEmpty() || payload == null) continue;
                entries.add(new Entry(
                    id,
                    serverId,
                    payload,
                    Math.max(0, raw.optInt(ATTEMPTS_KEY, 0)),
                    Math.max(0L, raw.optLong(NEXT_ATTEMPT_KEY, 0L))
                ));
            }
            while (entries.size() > maxEntries) entries.remove(0);
        } catch (IOException | JSONException error) {
            // An unreadable outbox (torn write before the rename existed)
            // loses its plays; the next write starts a clean file.
            Log.w(TAG, "Dropping an unreadable play outbox");
            entries.clear();
        }
    }

    private void persist() {
        JSONArray array = new JSONArray();
        for (Entry entry : entries) {
            JSONObject raw = new JSONObject();
            try {
                raw.put(ID_KEY, entry.id);
                raw.put(SERVER_KEY, entry.serverId);
                raw.put(PAYLOAD_KEY, entry.payload);
                raw.put(ATTEMPTS_KEY, entry.attempts);
                raw.put(NEXT_ATTEMPT_KEY, entry.nextAttemptAtMs);
            } catch (JSONException error) {
                continue;
            }
            array.put(raw);
        }
        writeAtomically(file, array.toString());
    }

    static void writeAtomically(File file, String content) {
        File parent = file.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) return;
        File temp = new File(file.getPath() + ".tmp");
        try (OutputStream output = new FileOutputStream(temp)) {
            output.write(content.getBytes(StandardCharsets.UTF_8));
            output.flush();
            if (output instanceof FileOutputStream) ((FileOutputStream) output).getFD().sync();
        } catch (IOException error) {
            Log.w(TAG, "Play outbox not written", error);
            return;
        }
        if (!temp.renameTo(file)) {
            Log.w(TAG, "Play outbox not replaced");
        }
    }
}
