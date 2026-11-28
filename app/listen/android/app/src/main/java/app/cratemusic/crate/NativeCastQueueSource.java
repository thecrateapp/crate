package app.cratemusic.crate;

import androidx.annotation.Nullable;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

// The playback service publishes its queue (the one JS pushed, in play order,
// shuffle already applied) here, so the Cast queue refill reads what plays
// next without binding the service or waking the WebView. Main thread only.
final class NativeCastQueueSource {
    static final class Snapshot {
        final String revision;
        final List<NativeTrack> tracks;
        // "off", "all" or "one", as the native player repeats.
        final String repeat;

        Snapshot(String revision, List<NativeTrack> tracks, String repeat) {
            this.revision = revision == null ? "" : revision;
            this.tracks = tracks == null
                ? Collections.emptyList()
                : Collections.unmodifiableList(new ArrayList<>(tracks));
            this.repeat = repeat == null ? "off" : repeat;
        }

        List<String> trackIds() {
            List<String> ids = new ArrayList<>(tracks.size());
            for (NativeTrack track : tracks) ids.add(track.id);
            return ids;
        }
    }

    interface Provider {
        @Nullable
        Snapshot snapshot();
    }

    interface Listener {
        void onQueueChanged();
    }

    @Nullable
    private static Provider provider;
    private static final CopyOnWriteArrayList<Listener> listeners = new CopyOnWriteArrayList<>();

    private NativeCastQueueSource() {}

    static void attach(Provider next) {
        provider = next;
        notifyChanged();
    }

    static void detach(Provider previous) {
        if (provider == previous) provider = null;
    }

    @Nullable
    static Snapshot current() {
        Provider current = provider;
        if (current == null) return null;
        try {
            return current.snapshot();
        } catch (RuntimeException error) {
            return null;
        }
    }

    static void notifyChanged() {
        for (Listener listener : listeners) listener.onQueueChanged();
    }

    static void addListener(Listener listener) {
        listeners.addIfAbsent(listener);
    }

    static void removeListener(Listener listener) {
        listeners.remove(listener);
    }
}
