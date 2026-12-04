package app.cratemusic.crate;

import android.util.Log;

import androidx.annotation.Nullable;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicBoolean;

// Keeps the default Cast receiver's bounded queue in step with Crate's queue
// (phase CQ). On every receiver item change, native queue change or repeat
// change it re-plans with CastQueueWindowPlanner and applies one step: fix the
// repeat mode, drop stale items, or append the next track with a ticket asked
// for with the device token. Before asking for stream tickets it mints, in one
// request, artwork tickets for the window's covers so the receiver shows them;
// artwork failures only leave items without an image. One step runs at a time
// and every step re-plans from the receiver's latest state, so rapid skips
// never duplicate or reorder items. Nothing here needs JS, so it keeps going
// with the WebView frozen. Main thread, except ticket requests, which run on
// the background executor.
final class CastQueueRefill {
    private static final String TAG = "CrateCastQueue";
    static final String WINDOW_KEY = "crateWindow";
    // Reuse a cached ticket only while it outlives the item comfortably.
    static final long TICKET_REUSE_MARGIN_MS = 15 * 60_000L;
    static final long PREPARING_RETRY_MS = 5_000L;
    static final long RETRY_BASE_MS = 2_000L;
    static final long RETRY_MAX_MS = 60_000L;
    // How long to wait for the receiver to report an applied insert/removal.
    static final long RECEIVER_SETTLE_MS = 3_000L;
    private static final int MAX_CACHED_TICKETS = 16;
    // Covers to mint per artwork request, from the first insert onwards: one
    // request then serves many skips (albums share a cover, so most windows
    // need far fewer).
    static final int ARTWORK_LOOKAHEAD = 32;
    // After a failed artwork request, queue without images for this long.
    static final long ARTWORK_RETRY_MS = 5 * 60_000L;
    private static final int MAX_CACHED_ARTWORK = 256;

    interface Completion {
        void complete(boolean ok);
    }

    // The receiver queue as the refill needs it; RemoteCastReceiverQueue
    // adapts RemoteMediaClient and MediaQueue.
    interface ReceiverQueue {
        boolean isReady();

        int currentItemId();

        int[] itemIds();

        // Null while the receiver has not sent this item's details yet; the
        // adapter asks for them and calls reconcile again when they arrive.
        @Nullable
        CastQueueWindowPlanner.ReceiverItem item(int itemId);

        boolean repeatSingle();

        void setRepeatSingle(boolean repeatSingle, Completion done);

        void remove(int[] itemIds, Completion done);

        void append(List<WindowEntry> entries, Completion done);
    }

    interface QueueSource {
        @Nullable
        NativeCastQueueSource.Snapshot current();
    }

    interface TicketSource {
        CastTicketClient.Result request(NativeTrack track);
    }

    // Artwork tickets keyed by artwork URL; URLs without one are left out.
    interface ArtworkSource {
        Map<String, String> request(List<String> artworkUrls);
    }

    interface Scheduler {
        void post(Runnable task);

        void postDelayed(Runnable task, long delayMs);

        void cancel(Runnable task);

        long nowMs();
    }

    static final class WindowEntry {
        final CastQueueWindowPlanner.Target target;
        final CastTicketClient.Media media;
        final String revision;
        // The cover the receiver fetches with a ticket, or null for none.
        @Nullable
        final String artworkUrl;
        // The library entity, so a receiver play is reported without the queue.
        final String entityUid;

        WindowEntry(CastQueueWindowPlanner.Target target, CastTicketClient.Media media, String revision) {
            this(target, media, revision, null);
        }

        WindowEntry(
            CastQueueWindowPlanner.Target target,
            CastTicketClient.Media media,
            String revision,
            @Nullable String artworkUrl
        ) {
            this(target, media, revision, artworkUrl, "");
        }

        WindowEntry(
            CastQueueWindowPlanner.Target target,
            CastTicketClient.Media media,
            String revision,
            @Nullable String artworkUrl,
            @Nullable String entityUid
        ) {
            this.target = target;
            this.media = media;
            this.revision = revision;
            this.artworkUrl = artworkUrl;
            this.entityUid = entityUid == null ? "" : entityUid;
        }
    }

    // A minted artwork ticket, or a failed one (ticket null) not to ask for
    // again before untilMs.
    private static final class ArtworkTicket {
        @Nullable
        final String ticket;
        final long untilMs;

        ArtworkTicket(@Nullable String ticket, long untilMs) {
            this.ticket = ticket;
            this.untilMs = untilMs;
        }
    }

    private final QueueSource queueSource;
    private final TicketSource tickets;
    private final ArtworkSource artwork;
    private final Scheduler scheduler;
    private final Executor background;
    private final AtomicBoolean reconcileScheduled = new AtomicBoolean(false);
    private final Runnable reconcileTask = this::reconcile;
    private final Runnable retryTask = this::requestReconcile;
    private final Map<String, CastTicketClient.Media> ticketCache = new LinkedHashMap<>();
    private final Map<String, Integer> retryAttempts = new HashMap<>();
    private final Set<String> unavailableTrackIds = new HashSet<>();
    private final Map<String, ArtworkTicket> artworkCache = new LinkedHashMap<>();

    @Nullable
    private ReceiverQueue receiver;
    private int generation = 0;
    private boolean busy = false;
    private boolean stoppedWithoutProfile = false;
    private long retryAtMs = 0L;
    private int receiverFailures = 0;
    private int expectedItemCount = -1;
    private long expectedDeadlineMs = 0L;
    private String plannedRevision = "";

    CastQueueRefill(
        QueueSource queueSource,
        TicketSource tickets,
        ArtworkSource artwork,
        Scheduler scheduler,
        Executor background
    ) {
        this.queueSource = queueSource;
        this.tickets = tickets;
        this.artwork = artwork;
        this.scheduler = scheduler;
        this.background = background;
    }

    // Main thread.
    void bind(ReceiverQueue next) {
        if (receiver == next) return;
        receiver = next;
        generation++;
        busy = false;
        expectedItemCount = -1;
        retryAtMs = 0L;
        receiverFailures = 0;
        retryAttempts.clear();
        stoppedWithoutProfile = false;
        requestReconcile();
    }

    // Main thread.
    void unbind(@Nullable ReceiverQueue previous) {
        if (previous != null && receiver != previous) return;
        receiver = null;
        generation++;
        busy = false;
        expectedItemCount = -1;
        scheduler.cancel(retryTask);
    }

    // Any thread: a new device profile lets a stopped refill resume.
    void onProfileChanged(boolean hasProfile) {
        scheduler.post(() -> {
            stoppedWithoutProfile = !hasProfile;
            if (hasProfile) {
                retryAtMs = 0L;
                retryAttempts.clear();
            }
            requestReconcile();
        });
    }

    // Any thread; coalesces bursts of receiver and queue callbacks.
    void requestReconcile() {
        if (reconcileScheduled.compareAndSet(false, true)) scheduler.post(reconcileTask);
    }

    boolean isBusy() {
        return busy;
    }

    private void reconcile() {
        reconcileScheduled.set(false);
        ReceiverQueue current = receiver;
        if (current == null || busy) return;
        try {
            step(current);
        } catch (RuntimeException error) {
            // Never let a refill bug end the Cast session.
            busy = false;
            Log.w(TAG, "Cast queue refill step failed.", error);
        }
    }

    private void step(ReceiverQueue current) {
        if (!current.isReady()) return;
        NativeCastQueueSource.Snapshot snapshot = queueSource.current();
        if (snapshot == null) return;
        if (!snapshot.revision.equals(plannedRevision)) {
            plannedRevision = snapshot.revision;
            unavailableTrackIds.clear();
            retryAttempts.clear();
            retryAtMs = 0L;
        }

        int[] ids = current.itemIds();
        long now = scheduler.nowMs();
        if (expectedItemCount >= 0) {
            if (ids.length != expectedItemCount && now < expectedDeadlineMs) {
                // The receiver has not reported our last change yet.
                scheduler.cancel(retryTask);
                scheduler.postDelayed(retryTask, expectedDeadlineMs - now);
                return;
            }
            expectedItemCount = -1;
        }

        int currentItemId = current.currentItemId();
        int position = indexOf(ids, currentItemId);
        if (position < 0) return;
        List<CastQueueWindowPlanner.ReceiverItem> items = new ArrayList<>(ids.length);
        for (int index = 0; index < ids.length; index++) {
            CastQueueWindowPlanner.ReceiverItem item = current.item(ids[index]);
            if (item == null) {
                // Details of the current or an upcoming item are still loading:
                // planning without them would drop items we own.
                if (index >= position) return;
                item = new CastQueueWindowPlanner.ReceiverItem(ids[index], null, -1);
            }
            items.add(item);
        }

        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            snapshot.trackIds(),
            snapshot.repeat,
            unavailableTrackIds,
            items,
            currentItemId
        );
        if (!plan.managed) return;

        int stepGeneration = generation;
        if (plan.repeatSingle != current.repeatSingle()) {
            busy = true;
            current.setRepeatSingle(plan.repeatSingle, ok -> finishStep(stepGeneration, ok, -1));
            return;
        }
        if (plan.removeItemIds.length > 0) {
            busy = true;
            int expected = ids.length - plan.removeItemIds.length;
            current.remove(plan.removeItemIds, ok -> finishStep(stepGeneration, ok, expected));
            return;
        }
        if (plan.inserts.isEmpty() || stoppedWithoutProfile) return;

        List<String> artworkUrls = artworkToRequest(snapshot, plan.inserts, now);
        if (!artworkUrls.isEmpty()) {
            busy = true;
            background.execute(() -> {
                Map<String, String> minted;
                try {
                    minted = artwork.request(artworkUrls);
                } catch (RuntimeException error) {
                    minted = null;
                }
                Map<String, String> outcome = minted == null ? Collections.emptyMap() : minted;
                scheduler.post(() -> onArtwork(stepGeneration, artworkUrls, outcome));
            });
            return;
        }

        List<WindowEntry> ready = new ArrayList<>();
        for (CastQueueWindowPlanner.Target target : plan.inserts) {
            CastTicketClient.Media media = cachedMedia(target.trackId, now);
            if (media == null) break;
            NativeTrack track = snapshot.tracks.get(target.queueIndex);
            ready.add(
                new WindowEntry(
                    target,
                    media,
                    snapshot.revision,
                    receiverArtworkUrl(track, media, now),
                    track.entityUid
                )
            );
        }
        if (!ready.isEmpty()) {
            busy = true;
            int expected = ids.length + ready.size();
            current.append(ready, ok -> finishStep(stepGeneration, ok, expected));
            return;
        }

        if (now < retryAtMs) {
            scheduler.cancel(retryTask);
            scheduler.postDelayed(retryTask, retryAtMs - now);
            return;
        }
        // One ticket at a time keeps the window in order and the load bounded.
        CastQueueWindowPlanner.Target first = plan.inserts.get(0);
        NativeTrack track = snapshot.tracks.get(first.queueIndex);
        busy = true;
        background.execute(() -> {
            CastTicketClient.Result result;
            try {
                result = tickets.request(track);
            } catch (RuntimeException error) {
                result = new CastTicketClient.Result(CastTicketClient.Outcome.RETRY, null);
            }
            CastTicketClient.Result outcome = result;
            scheduler.post(() -> onTicket(stepGeneration, first.trackId, outcome));
        });
    }

    private void onTicket(int stepGeneration, String trackId, CastTicketClient.Result result) {
        if (stepGeneration != generation) return;
        busy = false;
        long now = scheduler.nowMs();
        switch (result.outcome) {
            case OK:
                if (result.media != null) cacheMedia(trackId, result.media, now);
                retryAttempts.remove(trackId);
                retryAtMs = 0L;
                break;
            case PREPARING:
                retryAtMs = now + PREPARING_RETRY_MS;
                break;
            case NO_PROFILE:
                stoppedWithoutProfile = true;
                Log.i(TAG, "Cast queue refill paused until the device profile is renewed.");
                return;
            case UNAVAILABLE:
                unavailableTrackIds.add(trackId);
                break;
            case RETRY:
            default:
                int attempts = retryAttempts.containsKey(trackId) ? retryAttempts.get(trackId) + 1 : 1;
                retryAttempts.put(trackId, attempts);
                retryAtMs = now + backoffMs(attempts);
                Log.i(TAG, "Cast ticket request failed; retrying (attempt " + attempts + ").");
                break;
        }
        requestReconcile();
    }

    private void onArtwork(int stepGeneration, List<String> requested, Map<String, String> minted) {
        long now = scheduler.nowMs();
        int failed = 0;
        for (String url : requested) {
            String ticket = minted.get(url);
            boolean ok = ticket != null && !ticket.isEmpty();
            if (!ok) failed++;
            artworkCache.remove(url);
            artworkCache.put(
                url,
                ok
                    ? new ArtworkTicket(ticket, now + CastArtworkClient.TICKET_LIFETIME_MS)
                    : new ArtworkTicket(null, now + ARTWORK_RETRY_MS)
            );
        }
        Iterator<String> oldest = artworkCache.keySet().iterator();
        while (artworkCache.size() > MAX_CACHED_ARTWORK && oldest.hasNext()) {
            oldest.next();
            oldest.remove();
        }
        if (failed > 0) {
            Log.i(TAG, "No Cast artwork ticket for " + failed + " covers; queueing them without artwork.");
        }
        if (stepGeneration != generation) return;
        busy = false;
        requestReconcile();
    }

    // The artwork URLs of the inserts and of the tracks after them that have
    // neither a live ticket nor a recent failure, in queue order.
    private List<String> artworkToRequest(
        NativeCastQueueSource.Snapshot snapshot,
        List<CastQueueWindowPlanner.Target> inserts,
        long now
    ) {
        Set<String> urls = new LinkedHashSet<>();
        for (CastQueueWindowPlanner.Target target : inserts) {
            addArtwork(urls, snapshot, target.queueIndex, now);
        }
        int start = inserts.get(0).queueIndex;
        int end = Math.min(snapshot.tracks.size(), start + ARTWORK_LOOKAHEAD);
        for (int index = start; index < end && urls.size() < CastArtworkClient.MAX_TARGETS; index++) {
            addArtwork(urls, snapshot, index, now);
        }
        List<String> list = new ArrayList<>(urls);
        return list.size() > CastArtworkClient.MAX_TARGETS
            ? new ArrayList<>(list.subList(0, CastArtworkClient.MAX_TARGETS))
            : list;
    }

    private void addArtwork(Set<String> urls, NativeCastQueueSource.Snapshot snapshot, int index, long now) {
        if (index < 0 || index >= snapshot.tracks.size()) return;
        String url = snapshot.tracks.get(index).artwork;
        if (url.isEmpty()) return;
        ArtworkTicket cached = artworkCache.get(url);
        if (cached == null || cached.untilMs <= now) urls.add(url);
    }

    @Nullable
    private String receiverArtworkUrl(NativeTrack track, CastTicketClient.Media media, long now) {
        ArtworkTicket cached = track.artwork.isEmpty() ? null : artworkCache.get(track.artwork);
        if (cached == null || cached.ticket == null || cached.untilMs <= now) return null;
        return CastArtworkClient.receiverUrl(track.artwork, media.streamUrl, cached.ticket);
    }

    private void finishStep(int stepGeneration, boolean ok, int expectedCount) {
        scheduler.post(() -> {
            if (stepGeneration != generation) return;
            busy = false;
            if (ok && expectedCount >= 0) {
                expectedItemCount = expectedCount;
                expectedDeadlineMs = scheduler.nowMs() + RECEIVER_SETTLE_MS;
            }
            if (!ok) {
                receiverFailures++;
                Log.i(TAG, "The Cast receiver rejected a queue update; retrying.");
                scheduler.cancel(retryTask);
                scheduler.postDelayed(retryTask, backoffMs(receiverFailures));
                return;
            }
            receiverFailures = 0;
            requestReconcile();
        });
    }

    static long backoffMs(int attempts) {
        long delay = RETRY_BASE_MS;
        for (int attempt = 1; attempt < attempts && delay < RETRY_MAX_MS; attempt++) delay *= 2;
        return Math.min(RETRY_MAX_MS, delay);
    }

    @Nullable
    private CastTicketClient.Media cachedMedia(String trackId, long now) {
        Iterator<Map.Entry<String, CastTicketClient.Media>> entries = ticketCache.entrySet().iterator();
        while (entries.hasNext()) {
            if (entries.next().getValue().expiresAtMs - now <= TICKET_REUSE_MARGIN_MS) entries.remove();
        }
        return ticketCache.get(trackId);
    }

    private void cacheMedia(String trackId, CastTicketClient.Media media, long now) {
        ticketCache.remove(trackId);
        ticketCache.put(trackId, media);
        Iterator<String> oldest = ticketCache.keySet().iterator();
        while (ticketCache.size() > MAX_CACHED_TICKETS && oldest.hasNext()) {
            oldest.next();
            oldest.remove();
        }
        cachedMedia(trackId, now);
    }

    private static int indexOf(int[] values, int value) {
        for (int index = 0; index < values.length; index++) {
            if (values[index] == value) return index;
        }
        return -1;
    }

    // The custom data that marks a receiver item as part of Crate's window.
    static JSONObject windowCustomData(String trackId, int queueIndex, String revision) {
        return windowCustomData(trackId, queueIndex, revision, null);
    }

    // With the track's library entity, which CastPlayReporter reports the
    // receiver's play under when the service's queue no longer has it.
    static JSONObject windowCustomData(
        String trackId,
        int queueIndex,
        String revision,
        @Nullable String entityUid
    ) {
        JSONObject window = new JSONObject();
        JSONObject customData = new JSONObject();
        try {
            window.put("trackId", trackId);
            window.put("queueIndex", queueIndex);
            window.put("revision", revision == null ? "" : revision);
            if (entityUid != null && !entityUid.isEmpty()) window.put("entityUid", entityUid);
            customData.put(WINDOW_KEY, window);
        } catch (JSONException error) {
            return new JSONObject();
        }
        return customData;
    }

    // The window item a receiver item stands for; its trackId is null when
    // Crate's window did not load it.
    static CastQueueWindowPlanner.ReceiverItem windowItem(int itemId, @Nullable JSONObject customData) {
        JSONObject window = customData == null ? null : customData.optJSONObject(WINDOW_KEY);
        if (window == null) return new CastQueueWindowPlanner.ReceiverItem(itemId, null, -1);
        String trackId = window.optString("trackId", "");
        return new CastQueueWindowPlanner.ReceiverItem(
            itemId,
            trackId.isEmpty() ? null : trackId,
            window.optInt("queueIndex", -1)
        );
    }
}
