package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import android.net.Uri;
import androidx.annotation.Nullable;
import androidx.media3.common.C;
import androidx.media3.database.StandaloneDatabaseProvider;
import androidx.media3.datasource.ByteArrayDataSource;
import androidx.media3.datasource.DataSource;
import androidx.media3.datasource.DataSourceUtil;
import androidx.media3.datasource.DataSpec;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.datasource.ResolvingDataSource;
import androidx.media3.datasource.TransferListener;
import androidx.media3.datasource.cache.CacheDataSource;
import androidx.media3.datasource.cache.CacheWriter;
import androidx.media3.datasource.cache.ContentMetadata;
import androidx.media3.datasource.cache.NoOpCacheEvictor;
import androidx.media3.datasource.cache.SimpleCache;
import java.io.IOException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.After;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class NativeStreamCacheTest {
    private static final String API = "https://api.example.test";

    private static String key(String url) {
        return NativeStreamCacheKeys.INSTANCE.buildCacheKey(new DataSpec(Uri.parse(url)));
    }

    // --- cache keys ---

    @Test
    public void theKeyIgnoresRotatingCredentials() {
        assertEquals(
            key(API + "/api/tracks/by-entity/abc/stream?media_ticket=one"),
            key(API + "/api/tracks/by-entity/abc/stream?media_ticket=two&token=x")
        );
    }

    @Test
    public void theKeyKeepsTheQualityAndTheTrack() {
        String original = key(API + "/api/tracks/by-entity/abc/stream");
        String balanced = key(API + "/api/tracks/by-entity/abc/stream?delivery=balanced");
        String other = key(API + "/api/tracks/by-entity/def/stream");

        assertNotEquals(original, balanced);
        assertNotEquals(original, other);
        assertEquals(
            key(API + "/api/stream/a?delivery=balanced&x=1"),
            key(API + "/api/stream/a?x=1&delivery=balanced&media_ticket=t")
        );
    }

    @Test
    public void anExplicitKeyWins() {
        DataSpec spec = new DataSpec.Builder()
            .setUri(Uri.parse(API + "/api/tracks/1/stream"))
            .setKey("pinned")
            .build();

        assertEquals("pinned", NativeStreamCacheKeys.INSTANCE.buildCacheKey(spec));
    }

    @Test
    public void onlyNetworkStreamsArePrefetched() {
        assertTrue(NativeStreamCacheKeys.isNetworkStream(API + "/api/tracks/1/stream"));
        assertTrue(NativeStreamCacheKeys.isNetworkStream("http://10.0.2.2:8585/api/tracks/1/stream"));
        assertFalse(NativeStreamCacheKeys.isNetworkStream("file:///data/offline/a.flac"));
        assertFalse(NativeStreamCacheKeys.isNetworkStream("content://media/1"));
        assertFalse(NativeStreamCacheKeys.isNetworkStream(""));
    }

    // --- stable responses ---

    private static Map<String, List<String>> headers(String... pairs) {
        Map<String, List<String>> headers = new HashMap<>();
        for (int index = 0; index + 1 < pairs.length; index += 2) {
            headers.put(pairs[index], Collections.singletonList(pairs[index + 1]));
        }
        return headers;
    }

    @Test
    public void readyVariantsAndPlainFilesAreStable() {
        assertTrue(StableStreamResponseDataSource.isStableResponse(headers()));
        assertTrue(
            StableStreamResponseDataSource.isStableResponse(
                headers("X-Crate-Variant-Status", "")
            )
        );
        assertTrue(
            StableStreamResponseDataSource.isStableResponse(
                headers("x-crate-variant-status", "ready")
            )
        );
    }

    @Test
    public void aVariantStillPreparingIsNotStable() {
        // The server serves the original (or another variant) under the same
        // URL until the requested variant is ready.
        assertFalse(
            StableStreamResponseDataSource.isStableResponse(
                headers("X-Crate-Variant-Status", "preparing")
            )
        );
        assertFalse(
            StableStreamResponseDataSource.isStableResponse(
                headers("X-Crate-Variant-Status", "running")
            )
        );
    }

    private static final class FakeUpstream implements DataSource {
        private final long length;
        private final Map<String, List<String>> responseHeaders;
        boolean closed;

        FakeUpstream(long length, Map<String, List<String>> responseHeaders) {
            this.length = length;
            this.responseHeaders = responseHeaders;
        }

        @Override
        public void addTransferListener(TransferListener transferListener) {}

        @Override
        public long open(DataSpec dataSpec) {
            return length;
        }

        @Override
        public int read(byte[] buffer, int offset, int length) {
            return C.RESULT_END_OF_INPUT;
        }

        @Nullable
        @Override
        public Uri getUri() {
            return Uri.parse(API + "/api/tracks/1/stream");
        }

        @Override
        public Map<String, List<String>> getResponseHeaders() {
            return responseHeaders;
        }

        @Override
        public void close() {
            closed = true;
        }
    }

    private static final class FakeLengths implements StableStreamResponseDataSource.StoredLengths {
        long stored = C.LENGTH_UNSET;
        final List<String> discarded = new ArrayList<>();

        @Override
        public long get(String key) {
            return stored;
        }

        @Override
        public void discard(String key) {
            discarded.add(key);
        }
    }

    private static DataSpec wholeFile() {
        return new DataSpec.Builder()
            .setUri(Uri.parse(API + "/api/tracks/1/stream"))
            .setKey("track-1")
            .build();
    }

    @Test
    public void refusesToCacheATransientResponse() {
        FakeUpstream upstream = new FakeUpstream(
            1_000L,
            headers("X-Crate-Variant-Status", "preparing")
        );
        StableStreamResponseDataSource guard = new StableStreamResponseDataSource(
            upstream,
            NativeStreamCacheKeys.INSTANCE,
            new FakeLengths()
        );

        assertThrows(IOException.class, () -> guard.open(wholeFile()));
        assertTrue(upstream.closed);
    }

    @Test
    public void dropsACachedCopyOfDifferentBytes() {
        FakeLengths lengths = new FakeLengths();
        lengths.stored = 2_000L;
        StableStreamResponseDataSource guard = new StableStreamResponseDataSource(
            new FakeUpstream(1_000L, headers("X-Crate-Variant-Status", "ready")),
            NativeStreamCacheKeys.INSTANCE,
            lengths
        );

        assertThrows(IOException.class, () -> guard.open(wholeFile()));
        assertEquals(Collections.singletonList("track-1"), lengths.discarded);
    }

    @Test
    public void passesAStableResponseThrough() throws IOException {
        FakeLengths lengths = new FakeLengths();
        lengths.stored = 1_000L;
        StableStreamResponseDataSource guard = new StableStreamResponseDataSource(
            new FakeUpstream(1_000L, headers()),
            NativeStreamCacheKeys.INSTANCE,
            lengths
        );

        assertEquals(1_000L, guard.open(wholeFile()));
        assertTrue(lengths.discarded.isEmpty());
    }

    // --- prefetch plan ---

    @Test
    public void prefetchesTheCurrentAndNextTrack() {
        List<String> urls = Arrays.asList("a", "b", "c", "d");

        assertEquals(
            Arrays.asList("b", "c"),
            NativeStreamPrefetchPlan.select(urls, 1, false)
        );
        assertEquals(
            Arrays.asList("b", "c", "d"),
            NativeStreamPrefetchPlan.select(urls, 1, true)
        );
    }

    @Test
    public void thePlanStopsAtTheEndOfTheQueue() {
        List<String> urls = Arrays.asList("a", "b");

        assertEquals(Collections.singletonList("b"), NativeStreamPrefetchPlan.select(urls, 1, true));
        assertTrue(NativeStreamPrefetchPlan.select(urls, 5, true).isEmpty());
        assertTrue(NativeStreamPrefetchPlan.select(urls, -1, true).isEmpty());
    }

    // --- serving a cached track: the server authorizes first ---

    private static final String TRACK = API + "/api/tracks/by-entity/abc/stream?media_ticket=t1";
    private static final String DEVICE_AUTHORIZATION = "Bearer crv_device";
    private static final byte[] CACHED = filled(32 * 1024, (byte) 7);

    private enum Answer { AUTHORIZED, REVOKED, OFFLINE, SLOW, OTHER_LENGTH }

    @Rule
    public TemporaryFolder folder = new TemporaryFolder();

    @Nullable
    private SimpleCache cache;
    private Answer answer = Answer.AUTHORIZED;
    private int refusedStatus = 401;
    private final List<DataSpec> serverRequests = Collections.synchronizedList(new ArrayList<>());
    private final List<String> rejectedTokens = Collections.synchronizedList(new ArrayList<>());
    private final CountDownLatch releaseSlowServer = new CountDownLatch(1);

    @After
    public void releaseCache() {
        releaseSlowServer.countDown();
        if (cache != null) cache.release();
    }

    private static byte[] filled(int length, byte value) {
        byte[] bytes = new byte[length];
        Arrays.fill(bytes, value);
        return bytes;
    }

    private static boolean isCheck(DataSpec spec) {
        return spec.position == 0L && spec.length == CachedStreamAuthorizationDataSource.CHECK_LENGTH;
    }

    /** The stream endpoint: answers the check and the full request per {@link #answer}. */
    private final class FakeServer implements DataSource {
        @Nullable
        private ByteArrayDataSource body;
        private Map<String, List<String>> responseHeaders = Collections.emptyMap();

        @Override
        public void addTransferListener(TransferListener transferListener) {}

        @Override
        public long open(DataSpec spec) throws IOException {
            serverRequests.add(spec);
            switch (answer) {
                case REVOKED:
                    throw new HttpDataSource.InvalidResponseCodeException(
                        refusedStatus,
                        "Refused",
                        null,
                        Collections.emptyMap(),
                        spec,
                        new byte[0]
                    );
                case OFFLINE:
                    throw new IOException(new UnknownHostException("api.example.test"));
                case SLOW:
                    try {
                        releaseSlowServer.await(10, TimeUnit.SECONDS);
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                    }
                    throw new SocketTimeoutException("slow");
                default:
                    break;
            }
            byte[] audio = answer == Answer.OTHER_LENGTH
                ? filled(CACHED.length + 1, (byte) 9)
                : CACHED;
            if (isCheck(spec)) {
                responseHeaders = headers("Content-Range", "bytes 0-1/" + audio.length);
            }
            body = new ByteArrayDataSource(audio);
            return body.open(spec);
        }

        @Override
        public int read(byte[] buffer, int offset, int length) throws IOException {
            return body == null ? C.RESULT_END_OF_INPUT : body.read(buffer, offset, length);
        }

        @Nullable
        @Override
        public Uri getUri() {
            return Uri.parse(TRACK);
        }

        @Override
        public Map<String, List<String>> getResponseHeaders() {
            return responseHeaders;
        }

        @Override
        public void close() {
            if (body != null) body.close();
            body = null;
        }
    }

    private String trackKey() {
        return NativeStreamCacheKeys.keyFor(Uri.parse(TRACK));
    }

    private SimpleCache openCache() throws IOException {
        cache = new SimpleCache(
            folder.newFolder(),
            new NoOpCacheEvictor(),
            new StandaloneDatabaseProvider(RuntimeEnvironment.getApplication())
        );
        return cache;
    }

    /** What the prefetcher leaves behind: the whole track under its token-free key. */
    private SimpleCache cachedTrack() throws IOException {
        SimpleCache cache = openCache();
        CacheDataSource writer = new CacheDataSource.Factory()
            .setCache(cache)
            .setCacheKeyFactory(NativeStreamCacheKeys.INSTANCE)
            .setUpstreamDataSourceFactory(() -> new ByteArrayDataSource(CACHED))
            .createDataSource();
        new CacheWriter(
            writer,
            new DataSpec.Builder().setUri(Uri.parse(TRACK)).setKey(trackKey()).build(),
            null,
            null
        ).cache();
        assertTrue(NativeStreamCache.isFullyCached(cache, trackKey()));
        return cache;
    }

    /** The service's chain: per-request credentials over the token rejection watch. */
    private DataSource player(SimpleCache cache, long checkTimeoutMs) {
        DataSource.Factory authorized = new ResolvingDataSource.Factory(
            new DeviceTokenRejectionDataSource.Factory(FakeServer::new, rejectedTokens::add),
            spec -> spec.withAdditionalHeaders(
                Collections.singletonMap("Authorization", DEVICE_AUTHORIZATION)
            )
        );
        return NativeStreamCache.readThrough(cache, authorized, checkTimeoutMs).createDataSource();
    }

    private byte[] play(DataSource source) throws IOException {
        try {
            source.open(new DataSpec(Uri.parse(TRACK)));
            return DataSourceUtil.readToEnd(source);
        } finally {
            source.close();
        }
    }

    @Test
    public void aRevokedTrackNeverPlaysFromCache() throws IOException {
        // Regression: Media3 served the cached spans without asking the server,
        // so a track whose access was revoked kept playing from cache.
        for (int code : new int[] {401, 403}) {
            serverRequests.clear();
            rejectedTokens.clear();
            refusedStatus = code;
            answer = Answer.AUTHORIZED;
            if (cache != null) cache.release();
            SimpleCache cache = cachedTrack();
            answer = Answer.REVOKED;
            DataSource source = player(cache, 1_000L);

            HttpDataSource.InvalidResponseCodeException refused = assertThrows(
                HttpDataSource.InvalidResponseCodeException.class,
                () -> source.open(new DataSpec(Uri.parse(TRACK)))
            );
            source.close();

            assertEquals(code, refused.responseCode);
            assertTrue(cache.getCachedSpans(trackKey()).isEmpty());
            assertEquals(
                C.LENGTH_UNSET,
                ContentMetadata.getContentLength(cache.getContentMetadata(trackKey()))
            );
            assertEquals(Collections.singletonList("crv_device"), rejectedTokens);
            assertEquals(1, serverRequests.size());
            assertTrue(isCheck(serverRequests.get(0)));
            assertEquals(
                DEVICE_AUTHORIZATION,
                serverRequests.get(0).httpRequestHeaders.get("Authorization")
            );
        }
    }

    @Test
    public void anAuthorizedTrackPlaysFromCacheAfterOneCheck() throws IOException {
        SimpleCache cache = cachedTrack();

        assertTrue(Arrays.equals(CACHED, play(player(cache, 1_000L))));

        assertEquals(1, serverRequests.size());
        assertTrue(isCheck(serverRequests.get(0)));
        assertFalse(cache.getCachedSpans(trackKey()).isEmpty());
    }

    @Test
    public void withoutNetworkTheCachedTrackPlays() throws IOException {
        SimpleCache cache = cachedTrack();
        answer = Answer.OFFLINE;

        assertTrue(Arrays.equals(CACHED, play(player(cache, 1_000L))));

        assertTrue(NativeStreamCache.isFullyCached(cache, trackKey()));
        assertTrue(rejectedTokens.isEmpty());
    }

    @Test
    public void theCheckIsBounded() throws IOException {
        SimpleCache cache = cachedTrack();
        answer = Answer.SLOW;
        long started = System.nanoTime();

        byte[] played = play(player(cache, 200L));

        long elapsedMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started);
        assertTrue("the check waited " + elapsedMs + " ms", elapsedMs < 3_000L);
        assertTrue(Arrays.equals(CACHED, played));
        assertTrue(NativeStreamCache.isFullyCached(cache, trackKey()));
        assertEquals(5_000L, CachedStreamAuthorizationDataSource.CHECK_TIMEOUT_MS);
    }

    @Test
    public void aCachedCopyOfAnotherLengthIsDroppedAndTheTrackStreams() throws IOException {
        SimpleCache cache = cachedTrack();
        answer = Answer.OTHER_LENGTH;

        byte[] played = play(player(cache, 1_000L));

        assertEquals(CACHED.length + 1, played.length);
        assertEquals(9, played[0]);
        assertTrue(cache.getCachedSpans(trackKey()).isEmpty());
        assertEquals(2, serverRequests.size());
        assertTrue(isCheck(serverRequests.get(0)));
        assertEquals(C.LENGTH_UNSET, serverRequests.get(1).length);
    }

    @Test
    public void anUncachedTrackStreamsWithoutACheck() throws IOException {
        SimpleCache cache = openCache();

        assertTrue(Arrays.equals(CACHED, play(player(cache, 1_000L))));

        assertEquals(1, serverRequests.size());
        assertFalse(isCheck(serverRequests.get(0)));
        // The player never writes the cache.
        assertTrue(cache.getCachedSpans(trackKey()).isEmpty());
    }

    @Test
    public void readsTheServerLengthFromTheCheckAnswer() {
        assertEquals(
            1_234L,
            CachedStreamAuthorizationDataSource.totalLength(headers("content-range", "bytes 0-1/1234"))
        );
        assertEquals(
            10L,
            CachedStreamAuthorizationDataSource.totalLength(headers("Content-Length", "10"))
        );
        assertEquals(
            C.LENGTH_UNSET,
            CachedStreamAuthorizationDataSource.totalLength(headers("Content-Range", "bytes 0-1/*"))
        );
        assertEquals(C.LENGTH_UNSET, CachedStreamAuthorizationDataSource.totalLength(headers()));
    }
}
