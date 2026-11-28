package app.cratemusic.crate;

import androidx.annotation.Nullable;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Set;

// Plans the bounded queue the default Cast receiver holds (phase CQ): the
// item playing, the next WINDOW_AHEAD tracks of Crate's queue and at most
// KEEP_BEHIND played items for "previous". Pure: the refill feeds it the
// receiver queue and the native queue and applies the plan.
final class CastQueueWindowPlanner {
    static final int WINDOW_AHEAD = 2;
    static final int KEEP_BEHIND = 1;

    // One receiver queue item. trackId is null for items Crate did not load
    // (or whose details the receiver has not sent yet).
    static final class ReceiverItem {
        final int itemId;
        @Nullable
        final String trackId;
        final int queueIndex;

        ReceiverItem(int itemId, @Nullable String trackId, int queueIndex) {
            this.itemId = itemId;
            this.trackId = trackId;
            this.queueIndex = queueIndex;
        }
    }

    // A track of Crate's queue to append to the receiver.
    static final class Target {
        final int queueIndex;
        final String trackId;

        Target(int queueIndex, String trackId) {
            this.queueIndex = queueIndex;
            this.trackId = trackId;
        }

        @Override
        public boolean equals(Object other) {
            if (!(other instanceof Target)) return false;
            Target target = (Target) other;
            return queueIndex == target.queueIndex && trackId.equals(target.trackId);
        }

        @Override
        public int hashCode() {
            return 31 * queueIndex + trackId.hashCode();
        }

        @Override
        public String toString() {
            return queueIndex + ":" + trackId;
        }
    }

    static final class Plan {
        // False when the receiver is not playing a Crate window item, or its
        // track is no longer in Crate's queue: the refill leaves it alone.
        final boolean managed;
        // The position in Crate's queue of the item playing, or -1.
        final int currentQueueIndex;
        @Nullable
        final String currentTrackId;
        final int[] removeItemIds;
        // Appended after the receiver's last item, in this order.
        final List<Target> inserts;
        // The receiver repeats only "one"; "all" wraps in the planner so the
        // receiver never loops the partial window.
        final boolean repeatSingle;

        private Plan(
            boolean managed,
            int currentQueueIndex,
            @Nullable String currentTrackId,
            int[] removeItemIds,
            List<Target> inserts,
            boolean repeatSingle
        ) {
            this.managed = managed;
            this.currentQueueIndex = currentQueueIndex;
            this.currentTrackId = currentTrackId;
            this.removeItemIds = removeItemIds;
            this.inserts = Collections.unmodifiableList(inserts);
            this.repeatSingle = repeatSingle;
        }

        static Plan unmanaged() {
            return new Plan(false, -1, null, new int[0], Collections.emptyList(), false);
        }

        boolean changesQueue() {
            return removeItemIds.length > 0 || !inserts.isEmpty();
        }
    }

    private CastQueueWindowPlanner() {}

    static Plan plan(
        List<String> queueTrackIds,
        String repeat,
        Set<String> skippedTrackIds,
        List<ReceiverItem> receiverItems,
        int currentItemId
    ) {
        int position = -1;
        for (int index = 0; index < receiverItems.size(); index++) {
            if (receiverItems.get(index).itemId == currentItemId) {
                position = index;
                break;
            }
        }
        if (position < 0) return Plan.unmanaged();
        ReceiverItem current = receiverItems.get(position);
        if (current.trackId == null) return Plan.unmanaged();
        int currentIndex = resolveQueueIndex(queueTrackIds, current.trackId, current.queueIndex);
        if (currentIndex < 0) return Plan.unmanaged();

        List<Target> desired = targetsAfter(
            queueTrackIds,
            currentIndex,
            repeat,
            skippedTrackIds,
            WINDOW_AHEAD
        );
        List<Integer> removals = new ArrayList<>();
        for (int index = 0; index < position - KEEP_BEHIND; index++) {
            removals.add(receiverItems.get(index).itemId);
        }
        // Keep the ahead items that already match, in order; replace the rest.
        int kept = 0;
        List<ReceiverItem> ahead = receiverItems.subList(position + 1, receiverItems.size());
        while (
            kept < ahead.size() &&
            kept < desired.size() &&
            desired.get(kept).trackId.equals(ahead.get(kept).trackId)
        ) {
            kept++;
        }
        for (int index = kept; index < ahead.size(); index++) {
            removals.add(ahead.get(index).itemId);
        }
        int[] removeItemIds = new int[removals.size()];
        for (int index = 0; index < removals.size(); index++) {
            removeItemIds[index] = removals.get(index);
        }
        return new Plan(
            true,
            currentIndex,
            current.trackId,
            removeItemIds,
            new ArrayList<>(desired.subList(kept, desired.size())),
            "one".equals(repeat)
        );
    }

    // The next count castable tracks after currentIndex, wrapping only on
    // repeat "all". Each position of Crate's queue is visited at most once.
    static List<Target> targetsAfter(
        List<String> queueTrackIds,
        int currentIndex,
        String repeat,
        Set<String> skippedTrackIds,
        int count
    ) {
        List<Target> targets = new ArrayList<>();
        int size = queueTrackIds.size();
        if (size == 0 || currentIndex < 0 || currentIndex >= size) return targets;
        boolean wraps = "all".equals(repeat);
        for (int step = 1; step <= size && targets.size() < count; step++) {
            int index = currentIndex + step;
            if (index >= size) {
                if (!wraps) break;
                index -= size;
            }
            String trackId = queueTrackIds.get(index);
            if (trackId == null || skippedTrackIds.contains(trackId)) continue;
            targets.add(new Target(index, trackId));
        }
        return targets;
    }

    // Where trackId sits in Crate's queue: at the hinted index when it still
    // matches, else the nearest occurrence (inserts and removals shift
    // positions; a track can appear twice). -1 when it left the queue.
    static int resolveQueueIndex(List<String> queueTrackIds, String trackId, int hint) {
        if (hint >= 0 && hint < queueTrackIds.size() && trackId.equals(queueTrackIds.get(hint))) {
            return hint;
        }
        int best = -1;
        for (int index = 0; index < queueTrackIds.size(); index++) {
            if (!trackId.equals(queueTrackIds.get(index))) continue;
            if (best < 0 || Math.abs(index - hint) < Math.abs(best - hint)) best = index;
        }
        return best;
    }
}
