package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import android.os.Bundle;

import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MediaMetadata;
import androidx.media3.session.LibraryResult;
import androidx.media3.session.MediaConstants;
import androidx.media3.session.MediaLibraryService.LibraryParams;
import androidx.media3.session.MediaSession;
import androidx.media3.session.SessionError;

import com.google.common.collect.ImmutableList;
import com.google.common.util.concurrent.MoreExecutors;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutionException;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class CrateLibraryCallbackTest {
    static final String ALBUM = DeviceLibraryRepositoryTest.ALBUM;
    static final String TRACK = DeviceLibraryRepositoryTest.TRACK_A;

    static final class FakeHost implements CrateLibraryCallback.Host {
        NativeTrack current;
        DeviceLibraryRepository.QueueRequest resume;
        long positionMs;

        @Override
        public NativeTrack currentTrack() {
            return current;
        }

        @Override
        public DeviceLibraryRepository.QueueRequest resumeRequest() {
            return resume;
        }

        @Override
        public long resumePositionMs() {
            return positionMs;
        }
    }

    final DeviceLibraryRepositoryTest.ScriptedTransport transport =
        new DeviceLibraryRepositoryTest.ScriptedTransport();
    final FakeHost host = new FakeHost();
    DeviceProfileStore store;
    CrateLibraryCallback callback;

    @Before
    public void setUp() throws Exception {
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile("https://api.example/", "crv_device"));
        DeviceLibraryRepository repository = new DeviceLibraryRepository(
            store,
            new DeviceApiClient(store, transport, () -> 0L),
            () -> true,
            () -> 0L
        );
        callback = new CrateLibraryCallback(
            new MediaSession.Callback() {},
            repository,
            MoreExecutors.newDirectExecutorService(),
            Runnable::run,
            host,
            new CrateLibraryCallback.Strings("Crate", "Open Crate on your phone to sign in", "Offline", "Nothing found")
        );
    }

    static JSONObject item(String id, String kind, boolean playable, boolean browsable) throws Exception {
        return new JSONObject()
            .put("id", id)
            .put("kind", kind)
            .put("title", "Title " + id)
            .put("subtitle", "Sub")
            .put("artwork_url", JSONObject.NULL)
            .put("playable", playable)
            .put("browsable", browsable);
    }

    static String page(String node, JSONObject... items) throws Exception {
        return new JSONObject()
            .put("node", node)
            .put("title", "Title of " + node)
            .put("items", new JSONArray(Arrays.asList(items)))
            .put("next_cursor", JSONObject.NULL)
            .toString();
    }

    static String queue(String... uids) throws Exception {
        JSONArray tracks = new JSONArray();
        for (String uid : uids) {
            tracks.put(new JSONObject()
                .put("id", uid)
                .put("entityUid", uid)
                .put("url", "/api/tracks/by-entity/" + uid + "/stream")
                .put("title", "Song " + uid)
                .put("artist", "Artist")
                .put("durationMs", 1000));
        }
        return new JSONObject().put("tracks", tracks).put("start_index", uids.length - 1).toString();
    }

    private static List<MediaItem> children(
        com.google.common.util.concurrent.ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> future
    ) throws Exception {
        LibraryResult<ImmutableList<MediaItem>> result = future.get();
        assertEquals(LibraryResult.RESULT_SUCCESS, result.resultCode);
        return result.value;
    }

    private static MediaItem request(String mediaId) {
        return new MediaItem.Builder().setMediaId(mediaId).build();
    }

    @Test
    public void rootCarriesContentStyleHintsAndRecentFlag() throws Exception {
        LibraryResult<MediaItem> root = callback.onGetLibraryRoot(null, null, null).get();
        assertEquals(CrateLibraryCallback.ROOT_ID, root.value.mediaId);
        assertTrue(root.value.mediaMetadata.isBrowsable);
        Bundle extras = root.params.extras;
        assertEquals(
            MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_GRID_ITEM,
            extras.getInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE)
        );
        assertEquals(
            MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM,
            extras.getInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE)
        );

        LibraryParams recentHint = new LibraryParams.Builder().setRecent(true).build();
        LibraryResult<MediaItem> recent = callback.onGetLibraryRoot(null, null, recentHint).get();
        assertEquals(CrateLibraryCallback.RECENT_ROOT_ID, recent.value.mediaId);
        assertTrue(recent.params.isRecent);
        assertTrue(transport.requests.isEmpty());
    }

    @Test
    public void rootChildrenAreTheApiTabsWithinTheCarLimit() throws Exception {
        transport.answer(200, page(
            "root",
            item("home", "folder", false, true),
            item("library", "folder", false, true),
            item("radio", "folder", false, true)
        ));
        Bundle hints = new Bundle();
        hints.putInt(MediaConstants.EXTRAS_KEY_ROOT_CHILDREN_LIMIT, 2);
        LibraryParams params = new LibraryParams.Builder().setExtras(hints).build();

        List<MediaItem> tabs = children(
            callback.onGetChildren(null, null, CrateLibraryCallback.ROOT_ID, 0, 20, params)
        );

        assertEquals(2, tabs.size());
        assertEquals("home", tabs.get(0).mediaId);
        assertEquals("library", tabs.get(1).mediaId);
        assertEquals(
            "https://api.example/api/me/device/browse/root?limit=100",
            transport.last().url
        );
        // Home lists playable mixes and stations as a grid; Library lists folders.
        assertEquals(
            MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_GRID_ITEM,
            tabs.get(0).mediaMetadata.extras.getInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE)
        );
        assertEquals(
            MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM,
            tabs.get(1).mediaMetadata.extras.getInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE)
        );
    }

    @Test
    public void signedOutRootIsOneSignInItemWithoutRequests() throws Exception {
        store.clear(DeviceProfileStore.ClearReason.CLEARED);

        for (int attempt = 0; attempt < 5; attempt++) {
            List<MediaItem> root = children(
                callback.onGetChildren(null, null, CrateLibraryCallback.ROOT_ID, 0, 20, null)
            );
            assertEquals(1, root.size());
            MediaItem signIn = root.get(0);
            assertEquals(CrateLibraryCallback.SIGN_IN_ID, signIn.mediaId);
            assertEquals("Open Crate on your phone to sign in", signIn.mediaMetadata.title.toString());
            assertFalse(signIn.mediaMetadata.isPlayable);
        }
        assertTrue(children(
            callback.onGetChildren(null, null, CrateLibraryCallback.ROOT_ID, 1, 20, null)
        ).isEmpty());
        LibraryResult<ImmutableList<MediaItem>> inside = callback
            .onGetChildren(null, null, CrateLibraryCallback.SIGN_IN_ID, 0, 20, null)
            .get();
        assertEquals(SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED, inside.resultCode);
        assertTrue(transport.requests.isEmpty());
    }

    @Test
    public void anOldServerShowsTheSignInItemToo() throws Exception {
        transport.answer(404, "{\"detail\":\"Not Found\"}");

        List<MediaItem> root = children(
            callback.onGetChildren(null, null, CrateLibraryCallback.ROOT_ID, 0, 20, null)
        );
        children(callback.onGetChildren(null, null, CrateLibraryCallback.ROOT_ID, 0, 20, null));

        assertEquals(CrateLibraryCallback.SIGN_IN_ID, root.get(0).mediaId);
        assertEquals(1, transport.requests.size());
    }

    @Test
    public void tracksInsideAContainerPlayTheContainerFromThatTrack() throws Exception {
        JSONObject track = item(TRACK, "track", true, false).put("duration_ms", 180_000);
        transport.answer(200, page(ALBUM, track));

        List<MediaItem> tracks = children(callback.onGetChildren(null, null, ALBUM, 0, 50, null));

        // Play all and Shuffle come first (AA6); the track follows.
        assertEquals(3, tracks.size());
        MediaItem listed = tracks.get(2);
        assertEquals(ALBUM + "|" + TRACK, listed.mediaId);
        assertTrue(listed.mediaMetadata.isPlayable);
        assertFalse(listed.mediaMetadata.isBrowsable);
        assertEquals(Long.valueOf(180_000L), listed.mediaMetadata.durationMs);
        assertEquals("Sub", listed.mediaMetadata.artist.toString());
        assertEquals(MediaMetadata.MEDIA_TYPE_MUSIC, (int) listed.mediaMetadata.mediaType);

        CrateLibraryCallback.PlayRequest play =
            CrateLibraryCallback.playRequest(Collections.singletonList(request(listed.mediaId)), 0);
        assertNotNull(play.queue);
        assertEquals(ALBUM, play.queue.node);
        assertEquals(TRACK, play.queue.startItemId);
        // onGetItem answers from what the browse listed.
        MediaItem known = callback.onGetItem(null, null, listed.mediaId).get().value;
        assertEquals(listed.mediaId, known.mediaId);
    }

    @Test
    public void groupedSearchResultsKeepTheirSectionTitles() throws Exception {
        transport.answer(200, page(
            "search",
            item("artist:1", "artist", true, true).put("group", "Artists"),
            item(TRACK, "track", true, false).put("group", "Tracks")
        ));

        List<MediaItem> results = children(callback.onGetSearchResult(null, null, "abba", 0, 10, null));

        assertEquals(2, results.size());
        assertEquals(
            "Artists",
            results.get(0).mediaMetadata.extras.getString(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_GROUP_TITLE)
        );
        // A search hit is not in a container: it plays alone.
        assertEquals(TRACK, results.get(1).mediaId);
        assertTrue(transport.last().url.contains("/api/me/device/search?q=abba&limit=20"));
        assertTrue(children(callback.onGetSearchResult(null, null, "abba", 1, 10, null)).isEmpty());
        assertEquals(1, transport.requests.size());
    }

    @Test
    public void searchCountsWhatTheBrowserWillBeOffered() throws Exception {
        transport
            .answer(200, page("search", item("album:1", "album", true, true), item("album:2", "album", true, true)))
            .answer(401, "");

        assertEquals(2, callback.searchCount("abba"));
        // Cached: the result page the browser asks for next makes no request.
        assertEquals(2, children(callback.onGetSearchResult(null, null, "abba", 0, 10, null)).size());
        assertEquals(1, transport.requests.size());
        assertEquals(0, callback.searchCount("other"));
    }

    @Test
    public void playingAnItemResolvesItThroughTheQueueEndpoint() throws Exception {
        transport.answer(200, queue("u1", "u2"));

        MediaSession.MediaItemsWithStartPosition resolved = callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(request(ALBUM + "|track:u2")),
            C.INDEX_UNSET,
            C.TIME_UNSET
        ).get();

        JSONObject body = new JSONObject(transport.last().body);
        assertEquals(ALBUM, body.getString("node"));
        assertEquals("track:u2", body.getString("start_item_id"));
        assertEquals("balanced", body.getString("delivery"));
        assertEquals(2, resolved.mediaItems.size());
        assertEquals(1, resolved.startIndex);
        assertEquals(0L, resolved.startPositionMs);
        assertEquals(
            "https://api.example/api/tracks/by-entity/u1/stream",
            resolved.mediaItems.get(0).localConfiguration.uri.toString()
        );

        CrateLibraryCallback.Resolution taken = callback.takeResolution(resolved.mediaItems);
        assertNotNull(taken);
        assertFalse(taken.resumeInPlace);
        assertEquals(2, taken.tracks.size());
        assertEquals("u2", taken.tracks.get(1).entityUid);
        // Taken once: the same items never load twice.
        assertNull(callback.takeResolution(resolved.mediaItems));
        assertNull(callback.takeResolution(Collections.singletonList(request("other"))));
    }

    @Test
    public void severalTracksBecomeAnExplicitQueue() throws Exception {
        transport.answer(200, queue("u1", "u2", "u3"));

        callback.onSetMediaItems(
            null,
            null,
            Arrays.asList(request("track:u1"), request("playlist:4|track:u2"), request("track:u3")),
            1,
            0L
        ).get();

        JSONObject body = new JSONObject(transport.last().body);
        assertEquals(3, body.getJSONArray("item_ids").length());
        assertEquals("track:u2", body.getJSONArray("item_ids").getString(1));
        assertEquals("track:u2", body.getString("start_item_id"));
    }

    @Test
    public void addingItemsResolvesThemToo() throws Exception {
        transport.answer(200, queue("u1"));

        List<MediaItem> added = callback.onAddMediaItems(
            null,
            null,
            Collections.singletonList(request("mix:daily"))
        ).get();

        assertEquals("mix:daily", new JSONObject(transport.last().body).getString("node"));
        assertEquals(1, added.size());
        assertNotNull(callback.takeResolution(added));
    }

    @Test
    public void foldersAndTheSignInItemNeverPlay() throws Exception {
        for (String id : Arrays.asList(CrateLibraryCallback.SIGN_IN_ID, "home", "library", "playlist:4|album:x")) {
            try {
                callback.onSetMediaItems(null, null, Collections.singletonList(request(id)), 0, 0L).get();
                fail("expected " + id + " to be refused");
            } catch (ExecutionException expected) {
                assertTrue(expected.getCause() instanceof UnsupportedOperationException);
            }
        }
        // An empty item without a search query still never plays.
        assertTrue(
            CrateLibraryCallback.playRequest(Collections.singletonList(new MediaItem.Builder().build()), 0)
                .rejected
        );
        assertTrue(transport.requests.isEmpty());
    }

    private static MediaItem voice(String query, Bundle extras) {
        return new MediaItem.Builder()
            .setRequestMetadata(
                new MediaItem.RequestMetadata.Builder().setSearchQuery(query).setExtras(extras).build()
            )
            .build();
    }

    @Test
    public void aVoiceRequestPlaysTheBestSearchMatch() throws Exception {
        Bundle extras = new Bundle();
        extras.putString(VoiceSearchResolver.EXTRA_FOCUS, VoiceSearchResolver.FOCUS_ALBUM);
        CrateLibraryCallback.PlayRequest request =
            CrateLibraryCallback.playRequest(Collections.singletonList(voice("ok computer", extras)), 0);
        assertTrue(request.isVoice());
        assertEquals("ok computer", request.voiceQuery);

        transport.answer(200, page(
            "search",
            item("track:t1", "track", true, false).put("title", "Airbag"),
            item(ALBUM, "album", true, true).put("title", "OK Computer")
        ));
        transport.answer(200, queue("u1", "u2"));

        MediaSession.MediaItemsWithStartPosition resolved = callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(voice("ok computer", extras)),
            C.INDEX_UNSET,
            C.TIME_UNSET
        ).get();

        assertTrue(transport.requests.get(0).url.contains("/api/me/device/search?q=ok%20computer"));
        assertEquals(ALBUM, new JSONObject(transport.last().body).getString("node"));
        assertEquals(2, resolved.mediaItems.size());
        CrateLibraryCallback.Resolution taken = callback.takeResolution(resolved.mediaItems);
        assertNotNull(taken);
        assertFalse(taken.refills());
    }

    @Test
    public void aVoiceArtistPlaysTheirRadioOrTopTracksOnAnOldServer() throws Exception {
        String artist = "artist:3f0c1e9a-7b6d-4c2e-8a5f-1d9b7e3c2a41";
        transport.answer(200, page("search", item(artist, "artist", true, true).put("title", "Abba")));
        transport.answer(404, "{\"detail\":\"Node not found\"}");
        transport.answer(200, queue("u1"));

        List<MediaItem> added = callback.onAddMediaItems(
            null,
            null,
            Collections.singletonList(voice("abba", null))
        ).get();

        assertEquals("station:" + artist, new JSONObject(transport.requests.get(1).body).getString("node"));
        assertEquals(artist, new JSONObject(transport.last().body).getString("node"));
        assertEquals(1, added.size());
    }

    @Test
    public void aVoiceRadioRefillsThroughTheDeviceToken() throws Exception {
        transport.answer(200, page("search", item("artist:x", "artist", true, true).put("title", "Abba")));
        JSONObject radio = new JSONObject(queue("u1", "u2"))
            .put("continuation", new JSONObject()
                .put("kind", "seeded_radio")
                .put("seedType", "artist")
                .put("seedId", "7"));
        transport.answer(200, radio.toString());

        CrateLibraryCallback.Resolution resolution = callback.voiceResolution("abba", null);

        assertTrue(resolution.refills());
        assertEquals(2, resolution.tracks.size());
    }

    @Test
    public void aVoiceRequestThatFindsNothingTellsTheCar() throws Exception {
        transport.answer(200, page("search"));
        try {
            callback.onSetMediaItems(null, null, Collections.singletonList(voice("zzz", null)), 0, 0L).get();
            fail("expected the voice request to fail");
        } catch (ExecutionException expected) {
            assertTrue(expected.getCause() instanceof CrateLibraryCallback.PlayRequestException);
            SessionError error = ((CrateLibraryCallback.PlayRequestException) expected.getCause()).error;
            assertEquals(SessionError.ERROR_BAD_VALUE, error.code);
            assertEquals("Nothing found", error.message);
        }
        assertEquals(
            SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED,
            callback.voiceError(DeviceLibraryRepository.Status.UNSUPPORTED).code
        );
        assertEquals(SessionError.ERROR_IO, callback.voiceError(DeviceLibraryRepository.Status.UNAVAILABLE).code);
    }

    @Test
    public void aVoiceRequestSignedOutMakesNoRequest() throws Exception {
        store.clear(DeviceProfileStore.ClearReason.CLEARED);
        try {
            callback.voiceResolution("abba", null);
            fail("expected the voice request to fail");
        } catch (CrateLibraryCallback.PlayRequestException expected) {
            assertEquals(SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED, expected.error.code);
            assertEquals("Open Crate on your phone to sign in", expected.error.message);
        }
        assertTrue(transport.requests.isEmpty());
    }

    @Test
    public void foreignItemsWithTheirOwnUrisPassThrough() {
        MediaItem foreign = MediaItem.fromUri("https://example.test/a.mp3");
        assertNull(CrateLibraryCallback.playRequest(Collections.singletonList(foreign), 0));
    }

    @Test
    public void anUnresolvableQueueFailsTheRequest() throws Exception {
        transport.answer(404, "{\"detail\":\"Album not found\"}");
        try {
            callback.onSetMediaItems(null, null, Collections.singletonList(request(ALBUM)), 0, 0L).get();
            fail("expected the request to fail");
        } catch (ExecutionException expected) {
            assertTrue(expected.getCause() instanceof IllegalStateException);
        }
    }

    @Test
    public void theRecentRootOffersTheCurrentQueue() throws Exception {
        assertTrue(children(
            callback.onGetChildren(null, null, CrateLibraryCallback.RECENT_ROOT_ID, 0, 10, null)
        ).isEmpty());
        host.current = new NativeTrack(
            "t1", "u1", "", "", "Song", "Artist", "Album", "https://api.example/cover", "", 1000L, null
        );

        List<MediaItem> recent = children(
            callback.onGetChildren(null, null, CrateLibraryCallback.RECENT_ROOT_ID, 0, 10, null)
        );

        assertEquals(1, recent.size());
        assertEquals(CrateLibraryCallback.RECENT_ITEM_ID, recent.get(0).mediaId);
        assertEquals("Song", recent.get(0).mediaMetadata.title.toString());
        assertTrue(recent.get(0).mediaMetadata.isPlayable);
        assertTrue(transport.requests.isEmpty());
    }

    @Test
    public void resumingALiveQueuePlaysItInPlace() throws Exception {
        MediaSession.MediaItemsWithStartPosition resolved = callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(request(CrateLibraryCallback.RECENT_ITEM_ID)),
            0,
            C.TIME_UNSET
        ).get();

        CrateLibraryCallback.Resolution taken = callback.takeResolution(resolved.mediaItems);
        assertNotNull(taken);
        assertTrue(taken.resumeInPlace);
        assertTrue(transport.requests.isEmpty());
    }

    @Test
    public void resumingARestoredCheckpointRebuildsItAtItsPosition() throws Exception {
        host.resume = DeviceLibraryRepository.QueueRequest.forItems(
            Arrays.asList("track:u1", "track:u2"),
            "track:u2"
        );
        host.positionMs = 61_000L;
        transport.answer(200, queue("u1", "u2"));

        MediaSession.MediaItemsWithStartPosition resolved = callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(request(CrateLibraryCallback.RECENT_ITEM_ID)),
            0,
            C.TIME_UNSET
        ).get();

        assertEquals(1, resolved.startIndex);
        assertEquals(61_000L, resolved.startPositionMs);
        assertEquals("track:u2", new JSONObject(transport.last().body).getString("start_item_id"));
        assertFalse(callback.takeResolution(resolved.mediaItems).resumeInPlace);
    }

    @Test
    public void sessionCallbacksStayWithTheService() {
        MediaSession.Callback session = new MediaSession.Callback() {
            @Override
            public int onPlayerCommandRequest(
                MediaSession mediaSession,
                MediaSession.ControllerInfo controller,
                int playerCommand
            ) {
                return SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED;
            }
        };
        CrateLibraryCallback delegating = new CrateLibraryCallback(
            session,
            new DeviceLibraryRepository(store, new DeviceApiClient(store, transport, () -> 0L), () -> true, () -> 0L),
            MoreExecutors.newDirectExecutorService(),
            Runnable::run,
            host,
            new CrateLibraryCallback.Strings("Crate", "Sign in", "Offline")
        );
        assertEquals(
            SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED,
            delegating.onPlayerCommandRequest(null, null, 1)
        );
    }

    private static MediaSession.ControllerInfo controller(String packageName, boolean trusted) {
        return MediaSession.ControllerInfo.createTestOnlyControllerInfo(
            packageName, 0, 10_123, 1, 1, trusted, Bundle.EMPTY, true
        );
    }

    @Test
    public void onlyKnownBrowsersGetLibraryCommands() {
        MediaSession.Callback session = new MediaSession.Callback() {
            @Override
            public MediaSession.ConnectionResult onConnect(
                MediaSession mediaSession,
                MediaSession.ControllerInfo controller
            ) {
                return MediaSession.ConnectionResult.accept(
                    MediaSession.ConnectionResult.DEFAULT_SESSION_AND_LIBRARY_COMMANDS,
                    MediaSession.ConnectionResult.DEFAULT_PLAYER_COMMANDS
                );
            }
        };
        CrateLibraryCallback gated = new CrateLibraryCallback(
            session,
            new DeviceLibraryRepository(store, new DeviceApiClient(store, transport, () -> 0L), () -> true, () -> 0L),
            MoreExecutors.newDirectExecutorService(),
            Runnable::run,
            host,
            new CrateLibraryCallback.Strings("Crate", "Sign in", "Offline")
        );

        MediaSession.ConnectionResult car =
            gated.onConnect(null, controller("com.google.android.projection.gearhead", false));
        MediaSession.ConnectionResult system = gated.onConnect(null, controller("com.example.system", true));
        MediaSession.ConnectionResult other = gated.onConnect(null, controller("com.example.reader", false));

        int root = androidx.media3.session.SessionCommand.COMMAND_CODE_LIBRARY_GET_LIBRARY_ROOT;
        assertTrue(car.availableSessionCommands.contains(root));
        assertTrue(system.availableSessionCommands.contains(root));
        assertTrue(other.isAccepted);
        assertFalse(other.availableSessionCommands.contains(root));
        assertTrue(other.availablePlayerCommands.contains(androidx.media3.common.Player.COMMAND_PLAY_PAUSE));
    }

    // ── AA6: containers open, artwork never shows a warning ──────────

    static final CarArtwork ARTWORK = new CarArtwork(
        "app.cratemusic.crate.artwork",
        name -> android.net.Uri.parse("android.resource://app.cratemusic.crate/drawable/ic_car_" + name)
    );

    private CrateLibraryCallback withArtwork() {
        return new CrateLibraryCallback(
            new MediaSession.Callback() {},
            new DeviceLibraryRepository(store, new DeviceApiClient(store, transport, () -> 0L), () -> true, () -> 0L),
            MoreExecutors.newDirectExecutorService(),
            Runnable::run,
            host,
            new CrateLibraryCallback.Strings("Crate", "Sign in", "Offline", "Nothing", "Todo", "Aleatorio"),
            ARTWORK
        );
    }

    @Test
    public void containersOpenInsteadOfPlaying() throws Exception {
        transport.answer(200, page(
            "home",
            item(ALBUM, "album", true, true),
            item("playlist:4", "playlist", true, true),
            item("artist:3f0c1e9a-7b6d-4c2e-8a5f-1d9b7e3c2a41", "artist", true, true),
            item("mix:daily", "mix", true, false),
            item("station:artist:7", "station", true, false)
        ));

        List<MediaItem> home = children(callback.onGetChildren(null, null, "home", 0, 50, null));

        for (MediaItem container : home.subList(0, 3)) {
            assertTrue(container.mediaId, container.mediaMetadata.isBrowsable);
            assertFalse(container.mediaId, container.mediaMetadata.isPlayable);
        }
        // Mixes and stations have no children: they keep playing on tap.
        for (MediaItem playable : home.subList(3, 5)) {
            assertTrue(playable.mediaId, playable.mediaMetadata.isPlayable);
            assertFalse(playable.mediaId, playable.mediaMetadata.isBrowsable);
        }
    }

    @Test
    public void containerChildrenStartWithLocalizedPlayAllAndShuffle() throws Exception {
        CrateLibraryCallback car = withArtwork();
        transport.answer(200, page(
            ALBUM,
            item(TRACK, "track", true, false),
            item("track:7a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d", "track", true, false)
        ));

        List<MediaItem> rows = children(car.onGetChildren(null, null, ALBUM, 0, 50, null));

        assertEquals(4, rows.size());
        MediaItem playAll = rows.get(0);
        MediaItem shuffle = rows.get(1);
        assertEquals(CrateLibraryCallback.PLAY_ALL_PREFIX + ALBUM, playAll.mediaId);
        assertEquals("Todo", playAll.mediaMetadata.title.toString());
        assertEquals(CrateLibraryCallback.SHUFFLE_PREFIX + ALBUM, shuffle.mediaId);
        assertEquals("Aleatorio", shuffle.mediaMetadata.title.toString());
        for (MediaItem action : rows.subList(0, 2)) {
            assertTrue(action.mediaMetadata.isPlayable);
            assertFalse(action.mediaMetadata.isBrowsable);
            assertTrue(action.mediaMetadata.artworkUri.toString().startsWith("android.resource://"));
        }
        assertEquals(ALBUM + "|" + TRACK, rows.get(2).mediaId);
        // onGetItem knows the action rows without a request.
        assertEquals("Todo", car.onGetItem(null, null, playAll.mediaId).get().value.mediaMetadata.title.toString());

        // The API pages shift by the two rows: page 1 of size 2 is the tracks.
        List<MediaItem> second = children(car.onGetChildren(null, null, ALBUM, 1, 2, null));
        assertEquals(ALBUM + "|" + TRACK, second.get(0).mediaId);
        assertEquals(1, transport.requests.size());
    }

    @Test
    public void emptyContainersAndOtherNodesGetNoActionRows() throws Exception {
        transport
            .answer(200, page("playlist:4"))
            .answer(200, page("radio", item("station:artist:7", "station", true, false)));

        assertTrue(children(callback.onGetChildren(null, null, "playlist:4", 0, 50, null)).isEmpty());
        List<MediaItem> radio = children(callback.onGetChildren(null, null, "radio", 0, 50, null));
        assertEquals(1, radio.size());
        assertEquals("station:artist:7", radio.get(0).mediaId);
    }

    @Test
    public void playAllAndShuffleStartTheContainer() throws Exception {
        transport.answer(200, queue("u1", "u2")).answer(200, queue("u1", "u2"));

        callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(request(CrateLibraryCallback.PLAY_ALL_PREFIX + "liked")),
            0,
            0L
        ).get();
        JSONObject playAll = new JSONObject(transport.last().body);
        assertEquals("liked", playAll.getString("node"));
        assertFalse(playAll.has("shuffle"));
        assertFalse(playAll.has("start_item_id"));

        callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(request(CrateLibraryCallback.SHUFFLE_PREFIX + ALBUM)),
            0,
            0L
        ).get();
        JSONObject shuffle = new JSONObject(transport.last().body);
        assertEquals(ALBUM, shuffle.getString("node"));
        assertTrue(shuffle.getBoolean("shuffle"));

        // Not a container: refused without a request.
        assertTrue(
            CrateLibraryCallback.playRequest(
                Collections.singletonList(request(CrateLibraryCallback.SHUFFLE_PREFIX + "mix:daily")),
                0
            ).rejected
        );
        assertEquals(2, transport.requests.size());
    }

    @Test
    public void itemsCarryProviderArtworkOrABundledIcon() throws Exception {
        CrateLibraryCallback car = withArtwork();
        String uid = TRACK.substring("track:".length());
        transport.answer(200, page(
            "search",
            item(ALBUM, "album", true, true)
                .put("artwork_url", "/api/albums/by-entity/" + uid + "/cover?size=512"),
            item("artist:" + uid, "artist", true, true),
            item("track:x", "track", true, false)
                .put("artwork_url", "https://elsewhere.example/cover.jpg")
        ));

        List<MediaItem> results = children(car.onGetSearchResult(null, null, "abba", 0, 10, null));

        assertEquals(
            "content://app.cratemusic.crate.artwork/api/albums/by-entity/" + uid + "/cover?size=512",
            results.get(0).mediaMetadata.artworkUri.toString()
        );
        // No artwork, or artwork the provider will not fetch: the kind's icon.
        assertEquals(
            "android.resource://app.cratemusic.crate/drawable/ic_car_artist",
            results.get(1).mediaMetadata.artworkUri.toString()
        );
        assertEquals(
            "android.resource://app.cratemusic.crate/drawable/ic_car_track",
            results.get(2).mediaMetadata.artworkUri.toString()
        );
    }
}
