package app.cratemusic.crate;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import org.junit.Test;

public class CastQueueWindowPlannerTest {
    private static final List<String> QUEUE = Arrays.asList("a", "b", "c", "d", "e");
    private static final Set<String> NONE = Collections.emptySet();

    private static CastQueueWindowPlanner.ReceiverItem item(int itemId, String trackId, int queueIndex) {
        return new CastQueueWindowPlanner.ReceiverItem(itemId, trackId, queueIndex);
    }

    private static CastQueueWindowPlanner.Target target(int queueIndex, String trackId) {
        return new CastQueueWindowPlanner.Target(queueIndex, trackId);
    }

    @Test
    public void fillsTheWindowAfterTheLoadedTrack() {
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            QUEUE,
            "off",
            NONE,
            Arrays.asList(item(10, "b", 1)),
            10
        );

        assertTrue(plan.managed);
        assertEquals(1, plan.currentQueueIndex);
        assertEquals("b", plan.currentTrackId);
        assertArrayEquals(new int[0], plan.removeItemIds);
        assertEquals(Arrays.asList(target(2, "c"), target(3, "d")), plan.inserts);
        assertFalse(plan.repeatSingle);
    }

    @Test
    public void appendsOnlyTheNextTrackAfterTheReceiverAdvances() {
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            QUEUE,
            "off",
            NONE,
            Arrays.asList(item(10, "a", 0), item(11, "b", 1), item(12, "c", 2)),
            11
        );

        assertArrayEquals(new int[0], plan.removeItemIds);
        assertEquals(Arrays.asList(target(3, "d")), plan.inserts);
    }

    @Test
    public void keepsOnePlayedItemAndTrimsOlderOnes() {
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            QUEUE,
            "off",
            NONE,
            Arrays.asList(
                item(10, "a", 0),
                item(11, "b", 1),
                item(12, "c", 2),
                item(13, "d", 3),
                item(14, "e", 4)
            ),
            12
        );

        assertArrayEquals(new int[] { 10 }, plan.removeItemIds);
        assertTrue(plan.inserts.isEmpty());
    }

    @Test
    public void replacesUpcomingItemsThatNoLongerFollowInCratesQueue() {
        // "x" was inserted after "b" while casting: "c" is no longer next.
        List<String> queue = Arrays.asList("a", "b", "x", "c", "d");
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            queue,
            "off",
            NONE,
            Arrays.asList(item(11, "b", 1), item(12, "c", 2), item(13, "d", 3)),
            11
        );

        assertArrayEquals(new int[] { 12, 13 }, plan.removeItemIds);
        assertEquals(Arrays.asList(target(2, "x"), target(3, "c")), plan.inserts);
    }

    @Test
    public void keepsMatchingItemsWhenPositionsShiftBeforeTheCurrentTrack() {
        // A track was added before the current one: indexes moved, order did not.
        List<String> queue = Arrays.asList("z", "a", "b", "c", "d");
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            queue,
            "off",
            NONE,
            Arrays.asList(item(11, "b", 1), item(12, "c", 2), item(13, "d", 3)),
            11
        );

        assertEquals(2, plan.currentQueueIndex);
        assertFalse(plan.changesQueue());
    }

    @Test
    public void stopsAtTheEndOfTheQueueWithoutRepeat() {
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            QUEUE,
            "off",
            NONE,
            Arrays.asList(item(14, "e", 4)),
            14
        );

        assertTrue(plan.managed);
        assertTrue(plan.inserts.isEmpty());
    }

    @Test
    public void wrapsAroundOnRepeatAll() {
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            QUEUE,
            "all",
            NONE,
            Arrays.asList(item(13, "d", 3)),
            13
        );

        assertEquals(Arrays.asList(target(4, "e"), target(0, "a")), plan.inserts);
        assertFalse(plan.repeatSingle);
    }

    @Test
    public void loopsASingleTrackQueueOnRepeatAll() {
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            Arrays.asList("only"),
            "all",
            NONE,
            Arrays.asList(item(10, "only", 0)),
            10
        );

        assertEquals(Arrays.asList(target(0, "only")), plan.inserts);
    }

    @Test
    public void repeatOneRepeatsOnTheReceiverAndStillPreparesTheNextTracks() {
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            QUEUE,
            "one",
            NONE,
            Arrays.asList(item(10, "a", 0)),
            10
        );

        assertTrue(plan.repeatSingle);
        assertEquals(Arrays.asList(target(1, "b"), target(2, "c")), plan.inserts);
    }

    @Test
    public void skipsTracksThatCannotBeCast() {
        Set<String> skipped = new HashSet<>(Arrays.asList("b", "d"));
        CastQueueWindowPlanner.Plan plan = CastQueueWindowPlanner.plan(
            QUEUE,
            "off",
            skipped,
            Arrays.asList(item(10, "a", 0)),
            10
        );

        assertEquals(Arrays.asList(target(2, "c"), target(4, "e")), plan.inserts);
    }

    @Test
    public void leavesForeignOrOrphanedReceiverItemsAlone() {
        assertFalse(
            CastQueueWindowPlanner.plan(QUEUE, "off", NONE, Arrays.asList(item(10, null, -1)), 10).managed
        );
        assertFalse(
            CastQueueWindowPlanner.plan(QUEUE, "off", NONE, Arrays.asList(item(10, "gone", 2)), 10).managed
        );
        assertFalse(
            CastQueueWindowPlanner.plan(QUEUE, "off", NONE, Arrays.asList(item(10, "a", 0)), 99).managed
        );
        assertFalse(
            CastQueueWindowPlanner.plan(
                Collections.emptyList(),
                "off",
                NONE,
                Arrays.asList(item(10, "a", 0)),
                10
            ).managed
        );
    }

    @Test
    public void resolvesRepeatedTracksNearTheirLastKnownPosition() {
        List<String> queue = Arrays.asList("a", "b", "a", "c", "a");

        assertEquals(2, CastQueueWindowPlanner.resolveQueueIndex(queue, "a", 2));
        assertEquals(4, CastQueueWindowPlanner.resolveQueueIndex(queue, "a", 5));
        assertEquals(0, CastQueueWindowPlanner.resolveQueueIndex(queue, "a", -1));
        assertEquals(3, CastQueueWindowPlanner.resolveQueueIndex(queue, "c", 0));
        assertEquals(-1, CastQueueWindowPlanner.resolveQueueIndex(queue, "z", 0));
    }

    @Test
    public void neverVisitsAQueuePositionTwiceWhileLookingAhead() {
        Set<String> skipped = new HashSet<>(Arrays.asList("a", "b", "c", "d", "e"));

        assertTrue(CastQueueWindowPlanner.targetsAfter(QUEUE, 0, "all", skipped, 2).isEmpty());
        // Asking for more than the queue holds stops after one full lap.
        assertEquals(
            Arrays.asList(target(1, "b"), target(0, "a")),
            CastQueueWindowPlanner.targetsAfter(Arrays.asList("a", "b"), 0, "all", NONE, 3)
        );
    }
}
