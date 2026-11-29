package app.cratemusic.crate;

import android.net.Uri;
import android.os.Bundle;
import android.util.Log;

import androidx.annotation.Nullable;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MediaMetadata;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.session.LibraryResult;
import androidx.media3.session.MediaConstants;
import androidx.media3.session.MediaLibraryService.LibraryParams;
import androidx.media3.session.MediaLibraryService.MediaLibrarySession;
import androidx.media3.session.MediaSession;
import androidx.media3.session.SessionError;

import com.google.common.collect.ImmutableList;
import com.google.common.util.concurrent.Futures;
import com.google.common.util.concurrent.ListenableFuture;
import com.google.common.util.concurrent.ListeningExecutorService;
import com.google.common.util.concurrent.MoreExecutors;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.Executor;

// The library half of CrateNativePlaybackService's MediaLibrarySession
// (Android Auto phase AA1). Session callbacks (connection, the resume
// authorization gate) stay in the service and are delegated to; this class
// answers the browse tree, search and the "play this item" requests from car
// and other media browsers through DeviceLibraryRepository.
//
// Media ids are the device API's item ids ("album:<uid>", "playlist:<id>",
// "track:<uid>", folder nodes), plus:
// - ROOT_ID and RECENT_ROOT_ID, the browse roots;
// - SIGN_IN_ID, the one item shown without a usable device profile;
// - RECENT_ITEM_ID, the current or last queue, for playback resumption;
// - "<container>|track:<uid>" for a track listed inside a playable container
//   (album, playlist, liked, artist top tracks), so playing it starts the
//   whole container at that track;
// - PLAY_ALL_PREFIX and SHUFFLE_PREFIX + "<container>", the first two rows
//   of a playable container's children (AA6).
//
// Containers are browsable only in the car: Android Auto plays an item that
// is both browsable and playable on tap, so the listener could never reach
// an album's tracks. Their children start with "Play all" and "Shuffle";
// mixes and stations, which have no children, stay playable. Item artwork
// comes through CarArtwork (CrateArtworkProvider or a bundled icon).
//
// A play request is resolved into tracks through POST /api/me/device/queue on
// the background executor; the media items handed back to the session carry
// a token, and the service's player interceptor takes the resolution by that
// token and loads it as a native-owned queue (CrateNativePlaybackService
// .startLibraryQueue). The session never feeds these items to ExoPlayer
// directly.
@UnstableApi
final class CrateLibraryCallback implements MediaLibrarySession.Callback {
    private static final String TAG = "CrateLibrary";
    static final String ROOT_ID = "crate:root";
    static final String RECENT_ROOT_ID = "crate:recent";
    static final String RECENT_ITEM_ID = "crate:recent:current";
    static final String SIGN_IN_ID = "crate:sign-in";
    static final String API_ROOT_NODE = "root";
    static final String SEARCH_NODE = "search";
    static final String EXTRA_LIBRARY_QUEUE = BuildConfig.APPLICATION_ID + ".LIBRARY_QUEUE";
    static final char CONTAINER_SEPARATOR = '|';
    static final String PLAY_ALL_PREFIX = "crate:play-all:";
    static final String SHUFFLE_PREFIX = "crate:shuffle:";
    static final int CONTAINER_ACTIONS = 2;
    static final int DEFAULT_ROOT_CHILDREN_LIMIT = 4;
    private static final int MAX_PENDING_RESOLUTIONS = 8;
    // Media browsers that may read the listener's library, besides trusted
    // controllers (system, media-control holders) and Crate itself. Any other
    // app still controls playback but gets no library commands.
    static final Set<String> LIBRARY_BROWSERS = new HashSet<>(Arrays.asList(
        "com.google.android.projection.gearhead",
        "com.google.android.carassistant",
        "com.google.android.googlequicksearchbox",
        "com.google.android.wearable.app",
        "com.android.car.media"
    ));

    // What the service tells the callback about its current queue.
    interface Host {
        // The current (or restored) track, for the recent root; null when the
        // queue is empty.
        @Nullable
        NativeTrack currentTrack();

        // A request that rebuilds the current queue through the device API,
        // when it cannot simply resume (a restored checkpoint has no stream
        // URLs); null when it plays in place.
        @Nullable
        DeviceLibraryRepository.QueueRequest resumeRequest();

        long resumePositionMs();
    }

    // A play request's outcome, taken by the player interceptor.
    static final class Resolution {
        final boolean resumeInPlace;
        final List<NativeTrack> tracks;
        @Nullable
        final JSONObject continuation;

        private Resolution(
            boolean resumeInPlace,
            List<NativeTrack> tracks,
            @Nullable JSONObject continuation
        ) {
            this.resumeInPlace = resumeInPlace;
            this.tracks = Collections.unmodifiableList(new ArrayList<>(tracks));
            this.continuation = continuation;
        }

        // A radio or mix: the service refills it through the device token.
        boolean refills() {
            return continuation != null;
        }
    }

    // A play request the library could not resolve, with the error the
    // controller (the car) is shown.
    static final class PlayRequestException extends IllegalStateException {
        final SessionError error;

        PlayRequestException(String message, SessionError error) {
            super(message);
            this.error = error;
        }
    }

    static final class Strings {
        final String appName;
        final String signIn;
        final String unavailable;
        final String noResults;
        final String playAll;
        final String shuffle;

        Strings(String appName, String signIn, String unavailable) {
            this(appName, signIn, unavailable, unavailable);
        }

        Strings(String appName, String signIn, String unavailable, String noResults) {
            this(appName, signIn, unavailable, noResults, "Play all", "Shuffle");
        }

        Strings(
            String appName,
            String signIn,
            String unavailable,
            String noResults,
            String playAll,
            String shuffle
        ) {
            this.appName = appName;
            this.signIn = signIn;
            this.unavailable = unavailable;
            this.noResults = noResults;
            this.playAll = playAll;
            this.shuffle = shuffle;
        }
    }

    private final MediaSession.Callback sessionCallback;
    private final DeviceLibraryRepository repository;
    private final ListeningExecutorService executor;
    private final Executor mainExecutor;
    private final Host host;
    private final Strings strings;
    private final CarArtwork artwork;
    private final Map<String, Resolution> pending = new LinkedHashMap<String, Resolution>() {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, Resolution> eldest) {
            return size() > MAX_PENDING_RESOLUTIONS;
        }
    };

    CrateLibraryCallback(
        MediaSession.Callback sessionCallback,
        DeviceLibraryRepository repository,
        ListeningExecutorService executor,
        Executor mainExecutor,
        Host host,
        Strings strings
    ) {
        this(sessionCallback, repository, executor, mainExecutor, host, strings, CarArtwork.NONE);
    }

    CrateLibraryCallback(
        MediaSession.Callback sessionCallback,
        DeviceLibraryRepository repository,
        ListeningExecutorService executor,
        Executor mainExecutor,
        Host host,
        Strings strings,
        CarArtwork artwork
    ) {
        this.sessionCallback = sessionCallback;
        this.repository = repository;
        this.executor = executor;
        this.mainExecutor = mainExecutor;
        this.host = host;
        this.strings = strings;
        this.artwork = artwork;
    }

    // ── Session callbacks kept in the service ────────────────────────

    @Override
    public MediaSession.ConnectionResult onConnect(
        MediaSession session,
        MediaSession.ControllerInfo controller
    ) {
        MediaSession.ConnectionResult result = sessionCallback.onConnect(session, controller);
        if (!result.isAccepted || mayBrowse(controller)) return result;
        return MediaSession.ConnectionResult.accept(
            MediaSession.ConnectionResult.DEFAULT_SESSION_COMMANDS,
            result.availablePlayerCommands
        );
    }

    static boolean mayBrowse(MediaSession.ControllerInfo controller) {
        String packageName = controller.getPackageName();
        return controller.isTrusted() ||
            BuildConfig.APPLICATION_ID.equals(packageName) ||
            LIBRARY_BROWSERS.contains(packageName);
    }

    @Override
    public int onPlayerCommandRequest(
        MediaSession session,
        MediaSession.ControllerInfo controller,
        int playerCommand
    ) {
        return sessionCallback.onPlayerCommandRequest(session, controller, playerCommand);
    }

    // ── Browse ───────────────────────────────────────────────────────

    @Override
    public ListenableFuture<LibraryResult<MediaItem>> onGetLibraryRoot(
        MediaLibrarySession session,
        MediaSession.ControllerInfo browser,
        @Nullable LibraryParams params
    ) {
        boolean recent = params != null && params.isRecent;
        LibraryParams rootParams = new LibraryParams.Builder()
            .setRecent(recent)
            .setExtras(rootExtras())
            .build();
        MediaItem root = folderItem(recent ? RECENT_ROOT_ID : ROOT_ID, strings.appName, null);
        return Futures.immediateFuture(LibraryResult.ofItem(root, rootParams));
    }

    @Override
    public ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> onGetChildren(
        MediaLibrarySession session,
        MediaSession.ControllerInfo browser,
        String parentId,
        int page,
        int pageSize,
        @Nullable LibraryParams params
    ) {
        if (RECENT_ROOT_ID.equals(parentId)) {
            NativeTrack track = page == 0 ? host.currentTrack() : null;
            List<MediaItem> items = track == null
                ? Collections.emptyList()
                : Collections.singletonList(recentItem(track));
            return Futures.immediateFuture(LibraryResult.ofItemList(items, params));
        }
        if (SIGN_IN_ID.equals(parentId)) {
            return Futures.immediateFuture(
                LibraryResult.ofError(
                    new SessionError(SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED, strings.signIn)
                )
            );
        }
        boolean isRoot = ROOT_ID.equals(parentId);
        if (isRoot && !repository.hasProfile()) {
            // Signed out: no request at all, so a car that keeps asking never
            // turns into a retry loop.
            return Futures.immediateFuture(signInChildren(page, params));
        }
        int rootLimit = rootChildrenLimit(params);
        return executor.submit(() -> children(parentId, isRoot, page, pageSize, rootLimit, params));
    }

    LibraryResult<ImmutableList<MediaItem>> children(
        String parentId,
        boolean isRoot,
        int page,
        int pageSize,
        int rootLimit,
        @Nullable LibraryParams params
    ) {
        String node = isRoot ? API_ROOT_NODE : parentId;
        if (node.indexOf(CONTAINER_SEPARATOR) >= 0 || node.startsWith("crate:")) {
            return LibraryResult.ofError(SessionError.ERROR_BAD_VALUE);
        }
        if (page < 0 || pageSize < 1) return LibraryResult.ofError(SessionError.ERROR_BAD_VALUE);
        // A playable container lists Play all and Shuffle first: the API's
        // children shift by CONTAINER_ACTIONS rows.
        int actions = !isRoot && isPlayableContainer(node) ? CONTAINER_ACTIONS : 0;
        long start = (long) page * (long) pageSize;
        List<MediaItem> actionRows = new ArrayList<>();
        for (long index = start; index < actions && index < start + pageSize; index++) {
            actionRows.add(index == 0 ? playAllItem(node) : shuffleItem(node));
        }
        long apiStart = Math.max(0L, start - actions);
        int apiCount = pageSize - actionRows.size();
        DeviceLibraryRepository.Page result = apiCount > 0
            ? repository.browseRange(node, apiStart, apiCount)
            : repository.browseRange(node, 0L, 1);
        switch (result.status) {
            case OK: {
                if (actions > 0 && result.items.isEmpty() && apiStart == 0L) {
                    // Nothing to play: no Play all or Shuffle either.
                    return LibraryResult.ofItemList(Collections.emptyList(), params);
                }
                List<MediaItem> items = new ArrayList<>(actionRows);
                if (apiCount <= 0) return LibraryResult.ofItemList(items, params);
                for (DeviceLibraryRepository.Item item : result.items) {
                    items.add(toMediaItem(item, node, artwork));
                    if (isRoot && items.size() >= rootLimit) break;
                }
                return LibraryResult.ofItemList(items, params);
            }
            case SIGNED_OUT:
            case UNSUPPORTED:
                if (isRoot) return signInChildren(page, params);
                return LibraryResult.ofError(
                    new SessionError(SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED, strings.signIn)
                );
            case NOT_FOUND:
                return LibraryResult.ofError(SessionError.ERROR_BAD_VALUE);
            case UNAVAILABLE:
            default:
                return LibraryResult.ofError(new SessionError(SessionError.ERROR_IO, strings.unavailable));
        }
    }

    @Override
    public ListenableFuture<LibraryResult<MediaItem>> onGetItem(
        MediaLibrarySession session,
        MediaSession.ControllerInfo browser,
        String mediaId
    ) {
        MediaItem local = localItem(mediaId);
        if (local != null) return Futures.immediateFuture(LibraryResult.ofItem(local, null));
        if (mediaId.startsWith("crate:")) {
            return Futures.immediateFuture(LibraryResult.ofError(SessionError.ERROR_BAD_VALUE));
        }
        return executor.submit(() -> {
            DeviceLibraryRepository.Page page = repository.browse(mediaId, 0, 1);
            if (page.status != DeviceLibraryRepository.Status.OK) {
                return LibraryResult.ofError(SessionError.ERROR_BAD_VALUE);
            }
            MediaItem known = localItem(mediaId);
            return LibraryResult.ofItem(
                known != null ? known : folderItem(mediaId, page.title, null),
                null
            );
        });
    }

    // An item answered without a request: roots, the sign-in item, the recent
    // item, and items a recent browse or search listed.
    @Nullable
    MediaItem localItem(String mediaId) {
        if (ROOT_ID.equals(mediaId) || RECENT_ROOT_ID.equals(mediaId)) {
            return folderItem(mediaId, strings.appName, null);
        }
        if (SIGN_IN_ID.equals(mediaId)) return signInItem();
        if (RECENT_ITEM_ID.equals(mediaId)) {
            NativeTrack track = host.currentTrack();
            return track == null ? null : recentItem(track);
        }
        String playAll = actionContainer(mediaId, PLAY_ALL_PREFIX);
        if (playAll != null) return playAllItem(playAll);
        String shuffle = actionContainer(mediaId, SHUFFLE_PREFIX);
        if (shuffle != null) return shuffleItem(shuffle);
        int separator = mediaId.indexOf(CONTAINER_SEPARATOR);
        String parent = separator > 0 ? mediaId.substring(0, separator) : "";
        String itemId = separator > 0 ? mediaId.substring(separator + 1) : mediaId;
        DeviceLibraryRepository.Item item = repository.knownItem(itemId);
        return item == null ? null : toMediaItem(item, parent, artwork);
    }

    // ── Search ───────────────────────────────────────────────────────

    @Override
    public ListenableFuture<LibraryResult<Void>> onSearch(
        MediaLibrarySession session,
        MediaSession.ControllerInfo browser,
        String query,
        @Nullable LibraryParams params
    ) {
        executor.execute(() -> {
            int count = searchCount(query);
            mainExecutor.execute(() -> session.notifySearchResultChanged(browser, query, count, params));
        });
        return Futures.immediateFuture(LibraryResult.ofVoid(params));
    }

    // How many results a search has; the page the browser then asks for is
    // served from the repository's cache.
    int searchCount(String query) {
        DeviceLibraryRepository.Page result = repository.search(query);
        return result.status == DeviceLibraryRepository.Status.OK ? result.items.size() : 0;
    }

    @Override
    public ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> onGetSearchResult(
        MediaLibrarySession session,
        MediaSession.ControllerInfo browser,
        String query,
        int page,
        int pageSize,
        @Nullable LibraryParams params
    ) {
        return executor.submit(() -> searchResult(query, page, pageSize, params));
    }

    LibraryResult<ImmutableList<MediaItem>> searchResult(
        String query,
        int page,
        int pageSize,
        @Nullable LibraryParams params
    ) {
        if (page < 0 || pageSize < 1) return LibraryResult.ofError(SessionError.ERROR_BAD_VALUE);
        DeviceLibraryRepository.Page result = repository.search(query);
        if (result.status == DeviceLibraryRepository.Status.SIGNED_OUT ||
            result.status == DeviceLibraryRepository.Status.UNSUPPORTED) {
            return LibraryResult.ofError(
                new SessionError(SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED, strings.signIn)
            );
        }
        if (result.status != DeviceLibraryRepository.Status.OK) {
            return LibraryResult.ofError(new SessionError(SessionError.ERROR_IO, strings.unavailable));
        }
        long start = (long) page * (long) pageSize;
        List<MediaItem> items = new ArrayList<>();
        for (long index = start; index < result.items.size() && index < start + pageSize; index++) {
            items.add(toMediaItem(result.items.get((int) index), SEARCH_NODE, artwork));
        }
        return LibraryResult.ofItemList(items, params);
    }

    // ── Play requests ────────────────────────────────────────────────

    @Override
    public ListenableFuture<MediaSession.MediaItemsWithStartPosition> onSetMediaItems(
        MediaSession mediaSession,
        MediaSession.ControllerInfo controller,
        List<MediaItem> mediaItems,
        int startIndex,
        long startPositionMs
    ) {
        PlayRequest request = playRequest(mediaItems, startIndex);
        if (request == null) {
            return sessionCallback.onSetMediaItems(
                mediaSession,
                controller,
                mediaItems,
                startIndex,
                startPositionMs
            );
        }
        if (request.rejected) return rejected();
        if (request.isVoice()) {
            return Futures.transform(
                resolveVoice(mediaSession, controller, request),
                resolved -> withStart(resolved, 0L),
                MoreExecutors.directExecutor()
            );
        }
        if (request.resume) {
            DeviceLibraryRepository.QueueRequest rebuild = host.resumeRequest();
            if (rebuild == null) {
                return Futures.immediateFuture(
                    new MediaSession.MediaItemsWithStartPosition(
                        Collections.singletonList(tagged(resumeMarker(), register(
                            new Resolution(true, Collections.emptyList(), null)
                        ))),
                        0,
                        C.TIME_UNSET
                    )
                );
            }
            long positionMs = host.resumePositionMs();
            return Futures.transform(
                resolve(rebuild),
                resolved -> withStart(resolved, positionMs),
                MoreExecutors.directExecutor()
            );
        }
        return Futures.transform(
            resolve(request.queue),
            resolved -> withStart(resolved, 0L),
            MoreExecutors.directExecutor()
        );
    }

    @Override
    public ListenableFuture<List<MediaItem>> onAddMediaItems(
        MediaSession mediaSession,
        MediaSession.ControllerInfo controller,
        List<MediaItem> mediaItems
    ) {
        PlayRequest request = playRequest(mediaItems, 0);
        if (request == null) {
            return sessionCallback.onAddMediaItems(mediaSession, controller, mediaItems);
        }
        if (request.rejected || request.resume) {
            return Futures.immediateFailedFuture(
                new UnsupportedOperationException("Not an item to add to the queue")
            );
        }
        return Futures.transform(
            request.isVoice() ? resolveVoice(mediaSession, controller, request) : resolve(request.queue),
            resolved -> resolved.items,
            MoreExecutors.directExecutor()
        );
    }

    // ── Voice ────────────────────────────────────────────────────────

    // A voice request resolved and queued on the executor. On failure the
    // controller gets a non-fatal error it can show (sign in, nothing found,
    // server unreachable) and the request fails.
    private ListenableFuture<Resolved> resolveVoice(
        @Nullable MediaSession mediaSession,
        @Nullable MediaSession.ControllerInfo controller,
        PlayRequest request
    ) {
        return executor.submit(() -> {
            try {
                return resolved(voiceQueue(request.voiceQuery, request.voiceExtras));
            } catch (PlayRequestException failure) {
                if (mediaSession != null && controller != null) {
                    mainExecutor.execute(() -> mediaSession.sendError(controller, failure.error));
                }
                throw failure;
            }
        });
    }

    // The queue a voice request plays (blocking; see VoiceSearchResolver for
    // the order). Throws PlayRequestException when nothing can play.
    DeviceLibraryRepository.Queue voiceQueue(@Nullable String query, @Nullable Bundle extras) {
        if (!repository.hasProfile()) {
            throw failure(DeviceLibraryRepository.Status.SIGNED_OUT);
        }
        VoiceSearchResolver.Match match = VoiceSearchResolver.resolve(repository, query, extras);
        if (match.request == null) throw failure(match.status);
        DeviceLibraryRepository.Queue queue = repository.queue(match.request);
        if (!queue.isPlayable() && match.fallback != null &&
            queue.status == DeviceLibraryRepository.Status.NOT_FOUND) {
            queue = repository.queue(match.fallback);
        }
        if (!queue.isPlayable()) throw failure(queue.status);
        Log.i(TAG, "Voice request resolved tracks=" + queue.tracks.size());
        return queue;
    }

    // The resolution a voice request plays, for MEDIA_PLAY_FROM_SEARCH
    // intents that reach the service without a controller (blocking).
    Resolution voiceResolution(@Nullable String query, @Nullable Bundle extras) {
        DeviceLibraryRepository.Queue queue = voiceQueue(query, extras);
        return new Resolution(false, queue.tracks, queue.continuation);
    }

    PlayRequestException failure(DeviceLibraryRepository.Status status) {
        Log.w(TAG, "Voice request not resolved: " + status);
        return new PlayRequestException("Voice request " + status, voiceError(status));
    }

    SessionError voiceError(DeviceLibraryRepository.Status status) {
        switch (status) {
            case SIGNED_OUT:
            case UNSUPPORTED:
                return new SessionError(SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED, strings.signIn);
            case UNAVAILABLE:
                return new SessionError(SessionError.ERROR_IO, strings.unavailable);
            case NOT_FOUND:
            case OK:
            default:
                return new SessionError(SessionError.ERROR_BAD_VALUE, strings.noResults);
        }
    }

    // The resolution the session's media items came from, removed so it
    // loads once; null for items this callback did not resolve.
    @Nullable
    synchronized Resolution takeResolution(List<MediaItem> mediaItems) {
        if (mediaItems == null || mediaItems.isEmpty()) return null;
        Bundle extras = mediaItems.get(0).mediaMetadata.extras;
        String token = extras == null ? null : extras.getString(EXTRA_LIBRARY_QUEUE);
        return token == null ? null : pending.remove(token);
    }

    static final class PlayRequest {
        final boolean resume;
        final boolean rejected;
        @Nullable
        final DeviceLibraryRepository.QueueRequest queue;
        // A voice request (RequestMetadata.searchQuery); "" plays from Home.
        @Nullable
        final String voiceQuery;
        @Nullable
        final Bundle voiceExtras;

        private PlayRequest(
            boolean resume,
            boolean rejected,
            @Nullable DeviceLibraryRepository.QueueRequest queue,
            @Nullable String voiceQuery,
            @Nullable Bundle voiceExtras
        ) {
            this.resume = resume;
            this.rejected = rejected;
            this.queue = queue;
            this.voiceQuery = voiceQuery;
            this.voiceExtras = voiceExtras;
        }

        static PlayRequest of(DeviceLibraryRepository.QueueRequest queue) {
            return new PlayRequest(false, false, queue, null, null);
        }

        static PlayRequest voice(String query, @Nullable Bundle extras) {
            return new PlayRequest(false, false, null, query, extras);
        }

        boolean isVoice() {
            return voiceQuery != null;
        }

        static final PlayRequest RESUME = new PlayRequest(true, false, null, null, null);
        static final PlayRequest REJECTED = new PlayRequest(false, true, null, null, null);
    }

    // What a play request asks for, or null when the items are not library
    // ids (another controller's items with their own URIs).
    @Nullable
    static PlayRequest playRequest(List<MediaItem> mediaItems, int startIndex) {
        if (mediaItems == null || mediaItems.isEmpty()) return null;
        if (mediaItems.size() == 1) {
            MediaItem item = mediaItems.get(0);
            String mediaId = item.mediaId;
            if (mediaId.isEmpty()) {
                // A voice request: "play <query>" (playFromSearch), or "play
                // music" with an empty query. An empty item without one is
                // refused rather than handed to the player.
                String query = item.requestMetadata.searchQuery;
                if (query != null && item.localConfiguration == null) {
                    return PlayRequest.voice(query, item.requestMetadata.extras);
                }
                return item.localConfiguration == null ? PlayRequest.REJECTED : null;
            }
            if (RECENT_ITEM_ID.equals(mediaId)) return PlayRequest.RESUME;
            return singleRequest(mediaId);
        }
        List<String> trackIds = new ArrayList<>();
        for (MediaItem item : mediaItems) {
            String trackId = trackPart(item.mediaId);
            if (trackId == null) {
                // Not all tracks: play the first item as if it came alone.
                MediaItem first = mediaItems.get(0);
                if (first.mediaId.isEmpty()) return first.localConfiguration == null ? PlayRequest.REJECTED : null;
                return singleRequest(first.mediaId);
            }
            trackIds.add(trackId);
        }
        int start = Math.max(0, Math.min(startIndex, trackIds.size() - 1));
        return PlayRequest.of(
            DeviceLibraryRepository.QueueRequest.forItems(trackIds, trackIds.get(start))
        );
    }

    private static PlayRequest singleRequest(String mediaId) {
        String playAll = actionContainer(mediaId, PLAY_ALL_PREFIX);
        if (playAll != null) {
            return PlayRequest.of(DeviceLibraryRepository.QueueRequest.forNode(playAll, null));
        }
        String shuffle = actionContainer(mediaId, SHUFFLE_PREFIX);
        if (shuffle != null) {
            return PlayRequest.of(DeviceLibraryRepository.QueueRequest.forNodeShuffled(shuffle));
        }
        int separator = mediaId.indexOf(CONTAINER_SEPARATOR);
        if (separator > 0) {
            String parent = mediaId.substring(0, separator);
            String child = mediaId.substring(separator + 1);
            if (isPlayableContainer(parent) && child.startsWith("track:")) {
                return PlayRequest.of(DeviceLibraryRepository.QueueRequest.forNode(parent, child));
            }
            return PlayRequest.REJECTED;
        }
        if (mediaId.startsWith("track:")) {
            return PlayRequest.of(
                DeviceLibraryRepository.QueueRequest.forItems(
                    Collections.singletonList(mediaId),
                    mediaId
                )
            );
        }
        if (isPlayableContainer(mediaId) || mediaId.startsWith("mix:") || mediaId.startsWith("station:")) {
            return PlayRequest.of(DeviceLibraryRepository.QueueRequest.forNode(mediaId, null));
        }
        return PlayRequest.REJECTED;
    }

    // Containers whose children are tracks the queue endpoint can start at.
    static boolean isPlayableContainer(String node) {
        return "liked".equals(node) ||
            node.startsWith("album:") ||
            node.startsWith("playlist:") ||
            node.startsWith("artist:");
    }

    // The container a Play all or Shuffle row starts, or null when mediaId
    // is not that action.
    @Nullable
    static String actionContainer(@Nullable String mediaId, String prefix) {
        if (mediaId == null || !mediaId.startsWith(prefix)) return null;
        String node = mediaId.substring(prefix.length());
        return isPlayableContainer(node) && node.indexOf(CONTAINER_SEPARATOR) < 0 ? node : null;
    }

    @Nullable
    private static String trackPart(String mediaId) {
        if (mediaId == null) return null;
        int separator = mediaId.indexOf(CONTAINER_SEPARATOR);
        String id = separator > 0 ? mediaId.substring(separator + 1) : mediaId;
        return id.startsWith("track:") ? id : null;
    }

    private static final class Resolved {
        final List<MediaItem> items;
        final int startIndex;

        Resolved(List<MediaItem> items, int startIndex) {
            this.items = items;
            this.startIndex = startIndex;
        }
    }

    private ListenableFuture<Resolved> resolve(DeviceLibraryRepository.QueueRequest request) {
        return executor.submit(() -> {
            DeviceLibraryRepository.Queue queue = repository.queue(request);
            if (!queue.isPlayable()) {
                Log.w(TAG, "Library queue not resolved: " + queue.status);
                throw new IllegalStateException("Library queue " + queue.status);
            }
            return resolved(queue);
        });
    }

    // The media items of a resolved queue, tagged with the token its
    // resolution is registered under.
    private Resolved resolved(DeviceLibraryRepository.Queue queue) {
        String token = register(new Resolution(false, queue.tracks, queue.continuation));
        List<MediaItem> items = new ArrayList<>();
        for (NativeTrack track : queue.tracks) items.add(tagged(trackItem(track), token));
        return new Resolved(items, queue.startIndex);
    }

    private static MediaSession.MediaItemsWithStartPosition withStart(Resolved resolved, long positionMs) {
        return new MediaSession.MediaItemsWithStartPosition(
            resolved.items,
            resolved.startIndex,
            positionMs
        );
    }

    private synchronized String register(Resolution resolution) {
        String token = UUID.randomUUID().toString();
        pending.put(token, resolution);
        return token;
    }

    private static <T> ListenableFuture<T> rejected() {
        return Futures.immediateFailedFuture(
            new UnsupportedOperationException("Not a playable library item")
        );
    }

    // ── Media items ──────────────────────────────────────────────────

    // Root hints: grids for browsable items (albums, artists, playlists) and
    // lists for playable ones (tracks); folders override below.
    static Bundle rootExtras() {
        Bundle extras = new Bundle();
        extras.putInt(
            MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE,
            MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_GRID_ITEM
        );
        extras.putInt(
            MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE,
            MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM
        );
        return extras;
    }

    static int rootChildrenLimit(@Nullable LibraryParams params) {
        if (params == null) return DEFAULT_ROOT_CHILDREN_LIMIT;
        int limit = params.extras.getInt(MediaConstants.EXTRAS_KEY_ROOT_CHILDREN_LIMIT, DEFAULT_ROOT_CHILDREN_LIMIT);
        return limit > 0 ? limit : DEFAULT_ROOT_CHILDREN_LIMIT;
    }

    private LibraryResult<ImmutableList<MediaItem>> signInChildren(int page, @Nullable LibraryParams params) {
        List<MediaItem> items = page == 0
            ? Collections.singletonList(signInItem())
            : Collections.emptyList();
        return LibraryResult.ofItemList(items, params);
    }

    // The one item without a device profile. It is browsable (car roots may
    // list browsable items only) but has no children and never plays.
    MediaItem signInItem() {
        return new MediaItem.Builder()
            .setMediaId(SIGN_IN_ID)
            .setMediaMetadata(
                new MediaMetadata.Builder()
                    .setTitle(strings.signIn)
                    .setIsBrowsable(true)
                    .setIsPlayable(false)
                    .setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_MIXED)
                    .build()
            )
            .build();
    }

    private MediaItem recentItem(NativeTrack track) {
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(track.title)
            .setArtist(track.artist)
            .setSubtitle(track.artist)
            .setAlbumTitle(track.album)
            .setIsBrowsable(false)
            .setIsPlayable(true)
            .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC);
        if (track.durationMs > 0) metadata.setDurationMs(track.durationMs);
        if (!track.artwork.isEmpty()) metadata.setArtworkUri(Uri.parse(track.artwork));
        return new MediaItem.Builder()
            .setMediaId(RECENT_ITEM_ID)
            .setMediaMetadata(metadata.build())
            .build();
    }

    private static MediaItem resumeMarker() {
        return new MediaItem.Builder().setMediaId(RECENT_ITEM_ID).build();
    }

    // The first two rows of a playable container's children.
    MediaItem playAllItem(String container) {
        return actionItem(PLAY_ALL_PREFIX + container, strings.playAll, CarArtwork.ICON_PLAY);
    }

    MediaItem shuffleItem(String container) {
        return actionItem(SHUFFLE_PREFIX + container, strings.shuffle, CarArtwork.ICON_SHUFFLE);
    }

    private MediaItem actionItem(String mediaId, String title, String icon) {
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(title)
            .setIsBrowsable(false)
            .setIsPlayable(true)
            .setMediaType(MediaMetadata.MEDIA_TYPE_MIXED);
        Uri iconUri = artwork.icon(icon);
        if (iconUri != null) metadata.setArtworkUri(iconUri);
        return new MediaItem.Builder().setMediaId(mediaId).setMediaMetadata(metadata.build()).build();
    }

    private static MediaItem folderItem(String mediaId, String title, @Nullable Bundle extras) {
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(title)
            .setIsBrowsable(true)
            .setIsPlayable(false)
            .setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_MIXED);
        if (extras != null) metadata.setExtras(extras);
        return new MediaItem.Builder().setMediaId(mediaId).setMediaMetadata(metadata.build()).build();
    }

    // A browse or search item. Tracks inside a playable container get a
    // composite id so playing one starts its container there. A container
    // the API marks browsable and playable is browsable only: Android Auto
    // plays such an item on tap instead of opening it, and its children
    // start with Play all and Shuffle.
    static MediaItem toMediaItem(
        DeviceLibraryRepository.Item item,
        String parentNode,
        CarArtwork artwork
    ) {
        String mediaId = item.isTrack() && isPlayableContainer(parentNode)
            ? parentNode + CONTAINER_SEPARATOR + item.id
            : item.id;
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(item.title)
            .setIsBrowsable(item.browsable)
            .setIsPlayable(item.playable && !item.browsable)
            .setMediaType(mediaType(item));
        Uri artworkUri = artwork.forItem(item);
        if (artworkUri != null) metadata.setArtworkUri(artworkUri);
        if (!item.subtitle.isEmpty()) {
            metadata.setSubtitle(item.subtitle);
            if (item.isTrack()) metadata.setArtist(item.subtitle);
        }
        if (item.durationMs > 0) metadata.setDurationMs(item.durationMs);
        Bundle extras = childStyle(item);
        if (!item.group.isEmpty()) {
            if (extras == null) extras = new Bundle();
            extras.putString(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_GROUP_TITLE, item.group);
        }
        if (extras != null) metadata.setExtras(extras);
        return new MediaItem.Builder().setMediaId(mediaId).setMediaMetadata(metadata.build()).build();
    }

    // Content style of a folder's children where it differs from the root
    // hints: Library lists its sub-folders; Home, Radio and Recent show their
    // playable mixes and stations as a grid.
    @Nullable
    static Bundle childStyle(DeviceLibraryRepository.Item item) {
        if (!"folder".equals(item.kind)) return null;
        Bundle extras = new Bundle();
        switch (item.id) {
            case "library":
                extras.putInt(
                    MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE,
                    MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM
                );
                return extras;
            case "home":
            case "radio":
            case "recent":
                extras.putInt(
                    MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE,
                    MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_GRID_ITEM
                );
                return extras;
            default:
                return null;
        }
    }

    private static int mediaType(DeviceLibraryRepository.Item item) {
        switch (item.kind) {
            case "track":
                return MediaMetadata.MEDIA_TYPE_MUSIC;
            case "album":
                return MediaMetadata.MEDIA_TYPE_ALBUM;
            case "artist":
                return MediaMetadata.MEDIA_TYPE_ARTIST;
            case "playlist":
            case "mix":
                return MediaMetadata.MEDIA_TYPE_PLAYLIST;
            case "station":
                return MediaMetadata.MEDIA_TYPE_RADIO_STATION;
            default:
                return MediaMetadata.MEDIA_TYPE_FOLDER_MIXED;
        }
    }

    // The media item a resolved track is handed to the session as. The URI
    // is the real stream; the service loads the tracks itself.
    static MediaItem trackItem(NativeTrack track) {
        MediaMetadata.Builder metadata = new MediaMetadata.Builder()
            .setTitle(track.title)
            .setArtist(track.artist)
            .setAlbumTitle(track.album)
            .setIsBrowsable(false)
            .setIsPlayable(true)
            .setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC);
        if (track.durationMs > 0) metadata.setDurationMs(track.durationMs);
        if (!track.artwork.isEmpty()) metadata.setArtworkUri(Uri.parse(track.artwork));
        return new MediaItem.Builder()
            .setMediaId(track.id)
            .setUri(Uri.parse(track.url))
            .setMediaMetadata(metadata.build())
            .build();
    }

    private static MediaItem tagged(MediaItem item, String token) {
        Bundle extras = item.mediaMetadata.extras == null
            ? new Bundle()
            : new Bundle(item.mediaMetadata.extras);
        extras.putString(EXTRA_LIBRARY_QUEUE, token);
        return item.buildUpon()
            .setMediaMetadata(item.mediaMetadata.buildUpon().setExtras(extras).build())
            .build();
    }
}
