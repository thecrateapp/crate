package app.cratemusic.crate;

import androidx.annotation.Nullable;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

// The disk cache behind CrateArtworkProvider (Android Auto phase AA6): one
// file per artwork path and server, fetched with the device token, bounded by
// file count and total size (least recently used first out), plus a small
// in-memory list of recent failures so a car that keeps asking for a missing
// cover does not refetch it on every scroll.
//
// Blocking: call it from a provider binder thread, never the main thread.
final class CarArtworkCache {
    static final int MAX_IMAGE_BYTES = 2 * 1024 * 1024;
    static final int MAX_FILES = 400;
    static final long MAX_TOTAL_BYTES = 64L * 1024L * 1024L;
    // A missing or refused image is not asked for again for a while; a
    // network failure is retried sooner.
    static final long MISSING_RETRY_MS = 10 * 60_000L;
    static final long NETWORK_RETRY_MS = 30_000L;
    static final int FAILURES_REMEMBERED = 256;
    private static final int LOCK_STRIPES = 16;

    enum Outcome {
        IMAGE,
        // No such image (404), or not an image the host can draw.
        MISSING,
        // No device profile, a network failure or a server error.
        UNAVAILABLE
    }

    interface Fetcher {
        // The artwork at apiPath on the active profile's server.
        DeviceApiClient.BinaryResult fetch(String apiPath, int maxBytes);
    }

    interface Server {
        // The active profile's server URL, or null without a profile.
        @Nullable
        String current();
    }

    interface Clock {
        long nowMs();
    }

    static final class Lookup {
        final Outcome outcome;
        @Nullable
        final File file;

        Lookup(Outcome outcome, @Nullable File file) {
            this.outcome = outcome;
            this.file = file;
        }
    }

    private final File directory;
    private final Fetcher fetcher;
    private final Server server;
    private final Clock clock;
    private final int maxFiles;
    private final long maxTotalBytes;
    private final Object[] locks = new Object[LOCK_STRIPES];
    private static final class Failure {
        final Outcome outcome;
        final long untilMs;

        Failure(Outcome outcome, long untilMs) {
            this.outcome = outcome;
            this.untilMs = untilMs;
        }
    }

    private final Map<String, Failure> failures = new LinkedHashMap<String, Failure>(16, 0.75f, true) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, Failure> eldest) {
            return size() > FAILURES_REMEMBERED;
        }
    };

    CarArtworkCache(File directory, Fetcher fetcher, Server server, Clock clock) {
        this(directory, fetcher, server, clock, MAX_FILES, MAX_TOTAL_BYTES);
    }

    CarArtworkCache(
        File directory,
        Fetcher fetcher,
        Server server,
        Clock clock,
        int maxFiles,
        long maxTotalBytes
    ) {
        this.directory = directory;
        this.fetcher = fetcher;
        this.server = server;
        this.clock = clock;
        this.maxFiles = maxFiles;
        this.maxTotalBytes = maxTotalBytes;
        for (int index = 0; index < locks.length; index++) locks[index] = new Object();
    }

    // The cached image for apiPath, fetching it once when it is not cached.
    Lookup get(String apiPath) {
        String origin = server.current();
        if (origin == null) return new Lookup(Outcome.UNAVAILABLE, null);
        String key = cacheKey(origin, apiPath);
        File file = new File(directory, key);
        synchronized (locks[Math.floorMod(key.hashCode(), locks.length)]) {
            if (file.isFile() && file.length() > 0) {
                // Recently used files are the last to be trimmed.
                file.setLastModified(clock.nowMs());
                return new Lookup(Outcome.IMAGE, file);
            }
            Outcome failed = recentFailure(key);
            if (failed != null) return new Lookup(failed, null);
            DeviceApiClient.BinaryResult result = fetcher.fetch(apiPath, MAX_IMAGE_BYTES);
            if (!result.isOk() || !isImage(result.body)) {
                Outcome outcome = failureOutcome(result);
                rememberFailure(key, outcome);
                return new Lookup(outcome, null);
            }
            try {
                write(file, result.body);
            } catch (IOException error) {
                return new Lookup(Outcome.UNAVAILABLE, null);
            }
        }
        trim();
        return new Lookup(Outcome.IMAGE, file);
    }

    static Outcome failureOutcome(DeviceApiClient.BinaryResult result) {
        switch (result.outcome) {
            case OK:
                // A 2xx body that is empty or not an image.
                return Outcome.MISSING;
            case HTTP_ERROR:
                return result.status >= 500 ? Outcome.UNAVAILABLE : Outcome.MISSING;
            case FORBIDDEN:
                return Outcome.MISSING;
            default:
                return Outcome.UNAVAILABLE;
        }
    }

    // JPEG, PNG, WebP or GIF by their magic bytes; anything else (an HTML
    // error page, JSON) is never handed to the car.
    static boolean isImage(@Nullable byte[] body) {
        if (body == null || body.length < 12) return false;
        boolean jpeg = (body[0] & 0xFF) == 0xFF && (body[1] & 0xFF) == 0xD8 && (body[2] & 0xFF) == 0xFF;
        boolean png = (body[0] & 0xFF) == 0x89 && body[1] == 'P' && body[2] == 'N' && body[3] == 'G';
        boolean gif = body[0] == 'G' && body[1] == 'I' && body[2] == 'F';
        boolean webp = body[0] == 'R' && body[1] == 'I' && body[2] == 'F' && body[3] == 'F' &&
            body[8] == 'W' && body[9] == 'E' && body[10] == 'B' && body[11] == 'P';
        return jpeg || png || gif || webp;
    }

    // One file name per server and artwork path; never the token.
    static String cacheKey(String origin, String apiPath) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hash = digest.digest((origin + "\n" + apiPath).getBytes(StandardCharsets.UTF_8));
            StringBuilder hex = new StringBuilder(hash.length * 2);
            for (byte value : hash) {
                hex.append(Character.forDigit((value >> 4) & 0xF, 16));
                hex.append(Character.forDigit(value & 0xF, 16));
            }
            return hex.toString();
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException(error);
        }
    }

    @Nullable
    private synchronized Outcome recentFailure(String key) {
        Failure failure = failures.get(key);
        if (failure == null) return null;
        if (clock.nowMs() < failure.untilMs) return failure.outcome;
        failures.remove(key);
        return null;
    }

    private synchronized void rememberFailure(String key, Outcome outcome) {
        long delay = outcome == Outcome.MISSING ? MISSING_RETRY_MS : NETWORK_RETRY_MS;
        failures.put(key, new Failure(outcome, clock.nowMs() + delay));
    }

    private void write(File file, byte[] body) throws IOException {
        if (!directory.isDirectory() && !directory.mkdirs() && !directory.isDirectory()) {
            throw new IOException("No artwork cache directory");
        }
        File partial = new File(directory, file.getName() + ".part");
        try (FileOutputStream output = new FileOutputStream(partial)) {
            output.write(body);
            output.getFD().sync();
        }
        if (!partial.renameTo(file)) {
            partial.delete();
            throw new IOException("Artwork cache rename failed");
        }
        file.setLastModified(clock.nowMs());
    }

    // Drops the least recently used files over the count or size bound.
    synchronized void trim() {
        File[] listed = directory.listFiles(candidate ->
            candidate.isFile() && !candidate.getName().endsWith(".part")
        );
        if (listed == null) return;
        List<File> files = new ArrayList<>(Arrays.asList(listed));
        files.sort(Comparator.comparingLong(File::lastModified));
        long total = 0L;
        for (File file : files) total += file.length();
        int index = 0;
        while (index < files.size() && (files.size() - index > maxFiles || total > maxTotalBytes)) {
            File oldest = files.get(index++);
            long length = oldest.length();
            if (oldest.delete()) total -= length;
        }
    }
}
