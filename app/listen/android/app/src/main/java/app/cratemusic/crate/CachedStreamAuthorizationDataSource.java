package app.cratemusic.crate;

import android.net.Uri;

import androidx.annotation.Nullable;
import androidx.annotation.OptIn;
import androidx.media3.common.C;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.DataSource;
import androidx.media3.datasource.DataSpec;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.datasource.HttpUtil;
import androidx.media3.datasource.TransferListener;
import androidx.media3.datasource.cache.Cache;
import androidx.media3.datasource.cache.CacheKeyFactory;
import androidx.media3.datasource.cache.ContentMetadata;

import java.io.IOException;
import java.io.InterruptedIOException;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/**
 * Sits above the player's {@code CacheDataSource} and asks the server whether
 * this request may use a cached track before any cached byte is served.
 *
 * <p>When the cache holds bytes for the request's key, {@code open} first sends
 * a 2-byte range request through the authorized upstream (so the credentials
 * are resolved per request and {@link DeviceTokenRejectionDataSource} sees the
 * answer):
 *
 * <ul>
 *   <li>401/403: the cached copy is dropped and the same error is thrown, so a
 *       revoked track never plays from cache.</li>
 *   <li>A 2xx whose total length differs from the cached copy: other bytes, so
 *       the copy is dropped and the track streams.</li>
 *   <li>No network, a timeout or any other answer: the cached copy plays, so
 *       what is downloaded keeps playing offline.</li>
 * </ul>
 *
 * <p>The check is bounded by {@link #CHECK_TIMEOUT_MS} and runs once per open
 * of a cached key, never per span. Requests with nothing cached go straight to
 * the cache data source, which streams them as before.
 */
@OptIn(markerClass = UnstableApi.class)
final class CachedStreamAuthorizationDataSource implements DataSource {
    static final long CHECK_TIMEOUT_MS = 5_000L;
    static final long CHECK_LENGTH = 2L;

    private static final ExecutorService CHECKS = Executors.newCachedThreadPool(runnable -> {
        Thread thread = new Thread(runnable, "crate-stream-cache-check");
        thread.setDaemon(true);
        return thread;
    });

    static final class Factory implements DataSource.Factory {
        private final Cache cache;
        private final DataSource.Factory cached;
        private final DataSource.Factory upstream;
        private final CacheKeyFactory keyFactory;
        private final long checkTimeoutMs;

        Factory(
            Cache cache,
            DataSource.Factory cached,
            DataSource.Factory upstream,
            CacheKeyFactory keyFactory,
            long checkTimeoutMs
        ) {
            this.cache = cache;
            this.cached = cached;
            this.upstream = upstream;
            this.keyFactory = keyFactory;
            this.checkTimeoutMs = checkTimeoutMs;
        }

        @Override
        public DataSource createDataSource() {
            return new CachedStreamAuthorizationDataSource(
                cache,
                cached.createDataSource(),
                upstream,
                keyFactory,
                checkTimeoutMs
            );
        }
    }

    private final Cache cache;
    private final DataSource cached;
    private final DataSource.Factory upstream;
    private final CacheKeyFactory keyFactory;
    private final long checkTimeoutMs;

    CachedStreamAuthorizationDataSource(
        Cache cache,
        DataSource cached,
        DataSource.Factory upstream,
        CacheKeyFactory keyFactory,
        long checkTimeoutMs
    ) {
        this.cache = cache;
        this.cached = cached;
        this.upstream = upstream;
        this.keyFactory = keyFactory;
        this.checkTimeoutMs = checkTimeoutMs;
    }

    @Override
    public void addTransferListener(TransferListener transferListener) {
        cached.addTransferListener(transferListener);
    }

    @Override
    public long open(DataSpec dataSpec) throws IOException {
        if (NativeStreamCacheKeys.isNetworkStream(dataSpec.uri.toString())) {
            String key = keyFactory.buildCacheKey(dataSpec);
            if (!cache.getCachedSpans(key).isEmpty()) checkCachedCopy(dataSpec, key);
        }
        return cached.open(dataSpec);
    }

    private void checkCachedCopy(DataSpec dataSpec, String key) throws IOException {
        long serverLength;
        try {
            serverLength = serverLength(dataSpec);
        } catch (IOException error) {
            Integer status = DeviceTokenRejectionDataSource.httpStatus(error);
            if (status != null && (status == 401 || status == 403)) {
                discard(key);
                throw error;
            }
            // No network or another answer: the cached copy plays.
            return;
        }
        long cachedLength = ContentMetadata.getContentLength(cache.getContentMetadata(key));
        if (
            serverLength != C.LENGTH_UNSET &&
            cachedLength != C.LENGTH_UNSET &&
            serverLength != cachedLength
        ) {
            discard(key);
        }
    }

    /**
     * The server's total length for the track, or {@link C#LENGTH_UNSET} when
     * it is unknown or the check timed out. Throws what the server answered.
     */
    private long serverLength(DataSpec dataSpec) throws IOException {
        DataSpec check = new DataSpec.Builder()
            .setUri(dataSpec.uri)
            .setHttpRequestHeaders(dataSpec.httpRequestHeaders)
            .setPosition(0L)
            .setLength(CHECK_LENGTH)
            .build();
        Future<Long> pending = CHECKS.submit(() -> requestLength(check));
        try {
            return pending.get(checkTimeoutMs, TimeUnit.MILLISECONDS);
        } catch (TimeoutException slow) {
            pending.cancel(true);
            return C.LENGTH_UNSET;
        } catch (InterruptedException interrupted) {
            pending.cancel(true);
            Thread.currentThread().interrupt();
            throw new InterruptedIOException("Cached stream check interrupted");
        } catch (ExecutionException failed) {
            Throwable cause = failed.getCause();
            if (cause instanceof IOException) throw (IOException) cause;
            throw new IOException("Cached stream check failed", cause);
        }
    }

    private long requestLength(DataSpec check) throws IOException {
        DataSource source = upstream.createDataSource();
        try {
            source.open(check);
            return totalLength(source.getResponseHeaders());
        } finally {
            try {
                source.close();
            } catch (IOException ignored) {
                // The answer is already known.
            }
        }
    }

    /** The full length from {@code Content-Range}, or from {@code Content-Length} on a 200. */
    static long totalLength(@Nullable Map<String, List<String>> headers) {
        String range = header(headers, "Content-Range");
        if (range != null) return HttpUtil.getDocumentSize(range);
        String length = header(headers, "Content-Length");
        if (length == null) return C.LENGTH_UNSET;
        try {
            return Long.parseLong(length.trim());
        } catch (NumberFormatException malformed) {
            return C.LENGTH_UNSET;
        }
    }

    @Nullable
    private static String header(@Nullable Map<String, List<String>> headers, String name) {
        if (headers == null) return null;
        for (Map.Entry<String, List<String>> header : headers.entrySet()) {
            if (header.getKey() == null || !name.equalsIgnoreCase(header.getKey())) continue;
            List<String> values = header.getValue();
            return values == null || values.isEmpty() ? null : values.get(0);
        }
        return null;
    }

    private void discard(String key) {
        StableStreamResponseDataSource.storedLengthsOf(cache).discard(key);
    }

    @Override
    public int read(byte[] buffer, int offset, int length) throws IOException {
        return cached.read(buffer, offset, length);
    }

    @Nullable
    @Override
    public Uri getUri() {
        return cached.getUri();
    }

    @Override
    public Map<String, List<String>> getResponseHeaders() {
        Map<String, List<String>> headers = cached.getResponseHeaders();
        return headers == null ? Collections.emptyMap() : headers;
    }

    @Override
    public void close() throws IOException {
        cached.close();
    }
}
