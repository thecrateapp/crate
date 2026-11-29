package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.io.File;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;

import org.json.JSONObject;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class NativePlayOutboxTest {
    private static final class FakePoster implements NativePlayOutbox.Poster {
        String serverId = "server-1";
        final Deque<DeviceApiClient.Result> results = new ArrayDeque<>();
        final List<String> posted = new ArrayList<>();

        @Override
        public String serverId() {
            return serverId;
        }

        @Override
        public DeviceApiClient.Result post(String path, JSONObject body) {
            assertEquals("/api/me/play-events", path);
            posted.add(body.optString("client_event_id"));
            DeviceApiClient.Result result = results.poll();
            return result == null ? ok() : result;
        }
    }

    @Rule
    public TemporaryFolder folder = new TemporaryFolder();

    private final FakePoster poster = new FakePoster();
    private File file;
    private long now = 1_000_000L;

    @Before
    public void setUp() {
        file = new File(folder.getRoot(), NativePlayReporting.OUTBOX_FILE);
    }

    private NativePlayOutbox outbox(int max) {
        return new NativePlayOutbox(file, max, () -> now);
    }

    private static JSONObject event(String id) throws Exception {
        return new JSONObject().put("client_event_id", id).put("title", "T " + id);
    }

    private static DeviceApiClient.Result ok() {
        return new DeviceApiClient.Result(DeviceApiClient.Outcome.OK, 200, "{\"ok\":true,\"id\":1}");
    }

    private static DeviceApiClient.Result http(int status) {
        return new DeviceApiClient.Result(DeviceApiClient.Outcome.HTTP_ERROR, status, "");
    }

    private static DeviceApiClient.Result outcome(DeviceApiClient.Outcome outcome, int status) {
        return new DeviceApiClient.Result(outcome, status, "");
    }

    @Test
    public void keepsEventsOnDiskUntilTheServerTakesThem() throws Exception {
        NativePlayOutbox first = outbox(10);
        assertTrue(first.enqueue("server-1", event("a")));
        assertTrue(first.enqueue("server-1", event("b")));
        assertFalse(first.enqueue("server-1", event("a")));

        // Process death: a new instance reads the same file.
        NativePlayOutbox second = outbox(10);
        assertEquals(2, second.size());
        NativePlayOutbox.FlushResult result = second.flush(poster);

        assertEquals(2, result.sent);
        assertEquals(List.of("a", "b"), poster.posted);
        assertEquals(0, outbox(10).size());
    }

    @Test
    public void retriesNetworkFailuresAndServerErrorsWithBackoff() throws Exception {
        NativePlayOutbox box = outbox(10);
        box.enqueue("server-1", event("a"));
        box.enqueue("server-1", event("b"));
        box.enqueue("server-1", event("c"));
        poster.results.add(outcome(DeviceApiClient.Outcome.NETWORK_ERROR, 0));
        poster.results.add(http(503));
        poster.results.add(http(429));

        NativePlayOutbox.FlushResult result = box.flush(poster);

        assertEquals(0, result.sent);
        assertEquals(3, result.waiting);
        assertEquals(now + NativePlayOutbox.RETRY_BASE_MS, box.nextAttemptAtMs("server-1"));
        // Nothing is due before the backoff.
        poster.posted.clear();
        box.flush(poster);
        assertTrue(poster.posted.isEmpty());

        now += NativePlayOutbox.RETRY_BASE_MS;
        poster.results.add(http(500));
        box.flush(poster);
        // a failed twice: its delay doubles; b and c were sent.
        assertEquals(1, box.size());
        assertEquals(now + 2 * NativePlayOutbox.RETRY_BASE_MS, box.nextAttemptAtMs("server-1"));
        // The attempt count survives a restart.
        assertEquals(now + 2 * NativePlayOutbox.RETRY_BASE_MS, outbox(10).nextAttemptAtMs("server-1"));
    }

    @Test
    public void dropsEventsTheServerRejectsForGood() throws Exception {
        NativePlayOutbox box = outbox(10);
        box.enqueue("server-1", event("bad-request"));
        box.enqueue("server-1", event("forbidden"));
        box.enqueue("server-1", event("good"));
        poster.results.add(http(422));
        poster.results.add(outcome(DeviceApiClient.Outcome.FORBIDDEN, 403));

        NativePlayOutbox.FlushResult result = box.flush(poster);

        assertEquals(1, result.sent);
        assertEquals(2, result.dropped);
        assertEquals(0, box.size());
    }

    @Test
    public void waitsUntouchedWithoutAUsableProfile() throws Exception {
        NativePlayOutbox box = outbox(10);
        box.enqueue("server-1", event("a"));
        box.enqueue("server-1", event("b"));

        poster.serverId = null;
        box.flush(poster);
        assertTrue(poster.posted.isEmpty());
        assertEquals(-1L, box.nextAttemptAtMs(null));

        // A refused token stops the run and keeps every event as it was.
        poster.serverId = "server-1";
        poster.results.add(outcome(DeviceApiClient.Outcome.UNAUTHORIZED, 401));
        box.flush(poster);
        assertEquals(List.of("a"), poster.posted);
        assertEquals(2, box.size());
        assertEquals(0L, box.nextAttemptAtMs("server-1"));

        box.flush(poster);
        assertEquals(0, box.size());
    }

    @Test
    public void sendsOnlyTheEventsOfTheCurrentServer() throws Exception {
        NativePlayOutbox box = outbox(10);
        box.enqueue("server-1", event("mine"));
        box.enqueue("server-2", event("theirs"));

        box.flush(poster);

        assertEquals(List.of("mine"), poster.posted);
        assertEquals(1, box.size());
        assertEquals(-1L, box.nextAttemptAtMs("server-1"));
        assertEquals(0L, box.nextAttemptAtMs("server-2"));
    }

    @Test
    public void staysBoundedDroppingTheOldest() throws Exception {
        NativePlayOutbox box = outbox(3);
        for (String id : new String[] {"1", "2", "3", "4", "5"}) box.enqueue("server-1", event(id));

        assertEquals(3, box.size());
        box.flush(poster);
        assertEquals(List.of("3", "4", "5"), poster.posted);
    }

    @Test
    public void clearingDropsEverythingOnDisk() throws Exception {
        NativePlayOutbox box = outbox(10);
        box.enqueue("server-1", event("a"));
        box.clear();

        assertEquals(0, outbox(10).size());
    }

    @Test
    public void survivesAnUnreadableFile() throws Exception {
        NativePlayOutbox.writeAtomically(file, "[{\"id\":\"a\",\"serverId\":\"s\",\"payload\":");
        NativePlayOutbox box = outbox(10);

        assertEquals(0, box.size());
        assertTrue(box.enqueue("server-1", event("b")));
        assertEquals(1, outbox(10).size());
    }

    @Test
    public void backoffDoublesUpToItsCap() {
        assertEquals(30_000L, NativePlayOutbox.backoffMs(1));
        assertEquals(60_000L, NativePlayOutbox.backoffMs(2));
        assertEquals(120_000L, NativePlayOutbox.backoffMs(3));
        assertEquals(NativePlayOutbox.RETRY_MAX_MS, NativePlayOutbox.backoffMs(40));
    }
}
