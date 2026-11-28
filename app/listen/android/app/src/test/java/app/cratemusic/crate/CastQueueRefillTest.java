package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import androidx.annotation.Nullable;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class CastQueueRefillTest {
    private static final class Scheduled {
        final long atMs;
        final Runnable task;

        Scheduled(long atMs, Runnable task) {
            this.atMs = atMs;
            this.task = task;
        }
    }

    private static final class FakeScheduler implements CastQueueRefill.Scheduler {
        final List<Scheduled> tasks = new ArrayList<>();
        long now = 0L;

        @Override
        public void post(Runnable task) {
            tasks.add(new Scheduled(now, task));
        }

        @Override
        public void postDelayed(Runnable task, long delayMs) {
            tasks.add(new Scheduled(now + delayMs, task));
        }

        @Override
        public void cancel(Runnable task) {
            tasks.removeIf(scheduled -> scheduled.task == task);
        }

        @Override
        public long nowMs() {
            return now;
        }

        void runDue() {
            for (int guard = 0; guard < 1_000; guard++) {
                Scheduled next = null;
                for (Scheduled scheduled : tasks) {
                    if (scheduled.atMs <= now && (next == null || scheduled.atMs < next.atMs)) next = scheduled;
                }
                if (next == null) return;
                tasks.remove(next);
                next.task.run();
            }
            throw new AssertionError("Scheduler did not settle");
        }

        void advance(long ms) {
            now += ms;
            runDue();
        }
    }

    // A receiver queue that applies commands at once, like a fast Chromecast.
    private static final class FakeReceiver implements CastQueueRefill.ReceiverQueue {
        final List<CastQueueWindowPlanner.ReceiverItem> items = new ArrayList<>();
        final List<String> appended = new ArrayList<>();
        final List<Integer> removed = new ArrayList<>();
        int currentItemId = -1;
        boolean repeatSingle = false;
        boolean failCommands = false;
        boolean throwOnAppend = false;
        int nextItemId = 1;

        int load(String trackId, int queueIndex) {
            items.clear();
            int itemId = nextItemId++;
            items.add(new CastQueueWindowPlanner.ReceiverItem(itemId, trackId, queueIndex));
            currentItemId = itemId;
            return itemId;
        }

        void advance() {
            for (int index = 0; index < items.size() - 1; index++) {
                if (items.get(index).itemId == currentItemId) {
                    currentItemId = items.get(index + 1).itemId;
                    return;
                }
            }
            throw new AssertionError("No next receiver item");
        }

        List<String> trackIds() {
            List<String> ids = new ArrayList<>();
            for (CastQueueWindowPlanner.ReceiverItem item : items) ids.add(item.trackId);
            return ids;
        }

        String currentTrackId() {
            for (CastQueueWindowPlanner.ReceiverItem item : items) {
                if (item.itemId == currentItemId) return item.trackId;
            }
            return null;
        }

        @Override
        public boolean isReady() {
            return currentItemId >= 0;
        }

        @Override
        public int currentItemId() {
            return currentItemId;
        }

        @Override
        public int[] itemIds() {
            int[] ids = new int[items.size()];
            for (int index = 0; index < ids.length; index++) ids[index] = items.get(index).itemId;
            return ids;
        }

        @Override
        @Nullable
        public CastQueueWindowPlanner.ReceiverItem item(int itemId) {
            for (CastQueueWindowPlanner.ReceiverItem item : items) {
                if (item.itemId == itemId) return item;
            }
            return null;
        }

        @Override
        public boolean repeatSingle() {
            return repeatSingle;
        }

        @Override
        public void setRepeatSingle(boolean value, CastQueueRefill.Completion done) {
            if (!failCommands) repeatSingle = value;
            done.complete(!failCommands);
        }

        @Override
        public void remove(int[] itemIds, CastQueueRefill.Completion done) {
            if (!failCommands) {
                for (int itemId : itemIds) {
                    removed.add(itemId);
                    items.removeIf(item -> item.itemId == itemId);
                }
            }
            done.complete(!failCommands);
        }

        @Override
        public void append(List<CastQueueRefill.WindowEntry> entries, CastQueueRefill.Completion done) {
            if (throwOnAppend) throw new IllegalStateException("receiver went away");
            if (!failCommands) {
                for (CastQueueRefill.WindowEntry entry : entries) {
                    items.add(
                        new CastQueueWindowPlanner.ReceiverItem(
                            nextItemId++,
                            entry.target.trackId,
                            entry.target.queueIndex
                        )
                    );
                    appended.add(entry.target.trackId);
                }
            }
            done.complete(!failCommands);
        }
    }

    // Ticket requests that answer when the test says so.
    private static final class FakeTickets implements CastQueueRefill.TicketSource {
        final List<String> requested = new ArrayList<>();
        final Map<String, ArrayDeque<CastTicketClient.Outcome>> scripted = new HashMap<>();

        void script(String trackId, CastTicketClient.Outcome... outcomes) {
            scripted.put(trackId, new ArrayDeque<>(Arrays.asList(outcomes)));
        }

        @Override
        public CastTicketClient.Result request(NativeTrack track) {
            requested.add(track.id);
            ArrayDeque<CastTicketClient.Outcome> outcomes = scripted.get(track.id);
            CastTicketClient.Outcome outcome = outcomes == null || outcomes.isEmpty()
                ? CastTicketClient.Outcome.OK
                : outcomes.poll();
            if (outcome != CastTicketClient.Outcome.OK) return new CastTicketClient.Result(outcome, null);
            return new CastTicketClient.Result(
                outcome,
                new CastTicketClient.Media(
                    "https://cast.example/api/cast/stream/" + track.id,
                    "audio/mpeg",
                    track.title,
                    track.artist,
                    track.album,
                    track.durationMs,
                    3_600_000L
                )
            );
        }
    }

    // Background work the test releases one by one, to race skips against it.
    private static final class ManualExecutor implements java.util.concurrent.Executor {
        final ArrayDeque<Runnable> pending = new ArrayDeque<>();
        boolean direct = true;

        @Override
        public void execute(Runnable command) {
            if (direct) command.run();
            else pending.add(command);
        }

        void runNext() {
            pending.poll().run();
        }
    }

    private final FakeScheduler scheduler = new FakeScheduler();
    private final FakeReceiver receiver = new FakeReceiver();
    private final FakeTickets tickets = new FakeTickets();
    private final ManualExecutor background = new ManualExecutor();
    private NativeCastQueueSource.Snapshot snapshot;
    private CastQueueRefill refill;

    private static NativeTrack track(String id) {
        return new NativeTrack(
            id,
            "",
            "https://api.example/api/tracks/1/stream",
            "",
            "Title " + id,
            "Artist",
            "Album",
            "",
            "",
            180_000L,
            null
        );
    }

    private static NativeCastQueueSource.Snapshot queue(String revision, String repeat, String... ids) {
        List<NativeTrack> tracks = new ArrayList<>();
        for (String id : ids) tracks.add(track(id));
        return new NativeCastQueueSource.Snapshot(revision, tracks, repeat);
    }

    @Before
    public void setUp() {
        snapshot = queue("r1", "off", "a", "b", "c", "d", "e");
        refill = new CastQueueRefill(() -> snapshot, tickets, scheduler, background);
    }

    private void drainBackground() {
        while (!background.pending.isEmpty()) {
            background.runNext();
            scheduler.runDue();
        }
    }

    private void settle() {
        refill.requestReconcile();
        scheduler.runDue();
    }

    @Test
    public void fillsTheWindowAfterTheLoadedTrackInOrder() {
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();

        assertEquals(Arrays.asList("b", "c"), tickets.requested);
        assertEquals(Arrays.asList("a", "b", "c"), receiver.trackIds());
        assertFalse(refill.isBusy());
    }

    @Test
    public void appendsTheNextTrackOnEachReceiverItemChange() {
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();

        receiver.advance();
        settle();
        assertEquals(Arrays.asList("a", "b", "c", "d"), receiver.trackIds());

        receiver.advance();
        settle();
        // One played item stays for "previous"; older ones go.
        assertEquals(Arrays.asList("b", "c", "d", "e"), receiver.trackIds());
        assertEquals("c", receiver.currentTrackId());

        receiver.advance();
        receiver.advance();
        settle();
        assertEquals(Arrays.asList("d", "e"), receiver.trackIds());
        assertEquals(Arrays.asList("b", "c", "d", "e"), tickets.requested);
    }

    @Test
    public void keepsOrderAndNeverDuplicatesAcrossRapidSkips() {
        receiver.load("a", 0);
        background.direct = false;
        refill.bind(receiver);
        scheduler.runDue();

        // The ticket for "b" is in flight; more callbacks must not start another.
        settle();
        settle();
        assertEquals(1, background.pending.size());
        assertTrue(refill.isBusy());
        drainBackground();
        assertEquals(Arrays.asList("a", "b", "c"), receiver.trackIds());

        // Two quick skips land before the refill runs again.
        receiver.advance();
        receiver.advance();
        settle();
        drainBackground();

        assertEquals(Arrays.asList("b", "c", "d", "e"), receiver.trackIds());
        assertEquals(Arrays.asList("b", "c", "d", "e"), receiver.appended);
        assertEquals(Arrays.asList("b", "c", "d", "e"), tickets.requested);
    }

    @Test
    public void reusesCachedTicketsWhenTheReceiverQueueIsReloaded() {
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();

        // JS loads "a" again (a new requestSession): the window comes back
        // without asking for the same tickets twice.
        receiver.load("a", 0);
        settle();

        assertEquals(Arrays.asList("a", "b", "c"), receiver.trackIds());
        assertEquals(Arrays.asList("b", "c"), tickets.requested);
    }

    @Test
    public void followsChangesToCratesQueueWhileCasting() {
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();

        // "x" is queued next from the phone.
        snapshot = queue("r1", "off", "a", "x", "b", "c", "d", "e");
        settle();

        assertEquals(Arrays.asList("a", "x", "b"), receiver.trackIds());
    }

    @Test
    public void wrapsOnRepeatAllAndRepeatsOnTheReceiverOnRepeatOne() {
        snapshot = queue("r1", "all", "a", "b");
        receiver.load("b", 1);
        refill.bind(receiver);
        scheduler.runDue();
        assertEquals(Arrays.asList("b", "a", "b"), receiver.trackIds());
        assertFalse(receiver.repeatSingle);

        snapshot = queue("r1", "one", "a", "b");
        settle();
        assertTrue(receiver.repeatSingle);
    }

    @Test
    public void skipsTracksTheServerCannotCast() {
        tickets.script("b", CastTicketClient.Outcome.UNAVAILABLE);
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();

        assertEquals(Arrays.asList("a", "c", "d"), receiver.trackIds());
    }

    @Test
    public void retriesNetworkErrorsWithBackoff() {
        tickets.script("b", CastTicketClient.Outcome.RETRY, CastTicketClient.Outcome.RETRY);
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();
        assertEquals(Arrays.asList("b"), tickets.requested);

        scheduler.advance(CastQueueRefill.RETRY_BASE_MS - 1);
        assertEquals(1, tickets.requested.size());
        scheduler.advance(1);
        assertEquals(2, tickets.requested.size());

        // The second failure doubles the wait.
        scheduler.advance(CastQueueRefill.RETRY_BASE_MS);
        assertEquals(2, tickets.requested.size());
        scheduler.advance(CastQueueRefill.RETRY_BASE_MS);
        assertEquals(Arrays.asList("a", "b", "c"), receiver.trackIds());
    }

    @Test
    public void waitsForTheVariantWhileItIsPreparing() {
        tickets.script("b", CastTicketClient.Outcome.PREPARING);
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();
        assertEquals(Arrays.asList("a"), receiver.trackIds());

        scheduler.advance(CastQueueRefill.PREPARING_RETRY_MS);
        assertEquals(Arrays.asList("a", "b", "c"), receiver.trackIds());
    }

    @Test
    public void pausesWithoutADeviceProfileAndResumesWithANewOne() {
        tickets.script("b", CastTicketClient.Outcome.NO_PROFILE);
        receiver.load("a", 0);
        refill.bind(receiver);
        scheduler.runDue();
        scheduler.advance(CastQueueRefill.RETRY_MAX_MS);

        assertEquals(Arrays.asList("b"), tickets.requested);
        assertEquals(Arrays.asList("a"), receiver.trackIds());

        refill.onProfileChanged(true);
        scheduler.runDue();
        assertEquals(Arrays.asList("a", "b", "c"), receiver.trackIds());
    }

    @Test
    public void leavesQueuesItDidNotLoadAlone() {
        receiver.load(null, -1);
        refill.bind(receiver);
        scheduler.runDue();

        assertTrue(tickets.requested.isEmpty());
        assertTrue(receiver.removed.isEmpty());
    }

    @Test
    public void survivesReceiverFailuresWithoutCrashing() {
        receiver.load("a", 0);
        receiver.throwOnAppend = true;
        refill.bind(receiver);
        scheduler.runDue();
        assertFalse(refill.isBusy());

        receiver.throwOnAppend = false;
        receiver.failCommands = true;
        settle();
        assertEquals(Arrays.asList("a"), receiver.trackIds());

        receiver.failCommands = false;
        scheduler.advance(CastQueueRefill.RETRY_BASE_MS);
        assertEquals(Arrays.asList("a", "b", "c"), receiver.trackIds());
    }

    @Test
    public void dropsLateTicketsFromAnEndedSession() {
        receiver.load("a", 0);
        background.direct = false;
        refill.bind(receiver);
        scheduler.runDue();

        refill.unbind(receiver);
        background.runNext();
        scheduler.runDue();

        assertEquals(Arrays.asList("a"), receiver.trackIds());
        assertFalse(refill.isBusy());
    }

    @Test
    public void marksWindowItemsWithTheirQueueTrack() throws Exception {
        JSONObject customData = CastQueueRefill.windowCustomData("track-7", 3, "r9");
        JSONObject window = customData.getJSONObject(CastQueueRefill.WINDOW_KEY);
        assertEquals("track-7", window.getString("trackId"));
        assertEquals(3, window.getInt("queueIndex"));
        assertEquals("r9", window.getString("revision"));

        CastQueueWindowPlanner.ReceiverItem item = CastQueueRefill.windowItem(5, customData);
        assertEquals(5, item.itemId);
        assertEquals("track-7", item.trackId);
        assertEquals(3, item.queueIndex);
        assertNull(CastQueueRefill.windowItem(5, new JSONObject()).trackId);
        assertNull(CastQueueRefill.windowItem(5, null).trackId);
    }

    @Test
    public void backoffDoublesUpToTheCap() {
        assertEquals(2_000L, CastQueueRefill.backoffMs(1));
        assertEquals(4_000L, CastQueueRefill.backoffMs(2));
        assertEquals(32_000L, CastQueueRefill.backoffMs(5));
        assertEquals(60_000L, CastQueueRefill.backoffMs(9));
    }
}
