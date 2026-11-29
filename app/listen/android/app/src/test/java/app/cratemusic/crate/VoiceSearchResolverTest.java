package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.os.Bundle;

import java.util.Arrays;
import java.util.List;

import org.json.JSONObject;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, manifest = Config.NONE)
public class VoiceSearchResolverTest {
    static final String ARTIST = "artist:3f0c1e9a-7b6d-4c2e-8a5f-1d9b7e3c2a41";
    static final String ALBUM = DeviceLibraryRepositoryTest.ALBUM;

    final DeviceLibraryRepositoryTest.ScriptedTransport transport =
        new DeviceLibraryRepositoryTest.ScriptedTransport();
    DeviceProfileStore store;
    DeviceLibraryRepository repository;

    @Before
    public void setUp() throws Exception {
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile("https://api.example/", "crv_device"));
        repository = new DeviceLibraryRepository(
            store,
            new DeviceApiClient(store, transport, () -> 0L),
            () -> true,
            () -> 0L
        );
    }

    static DeviceLibraryRepository.Item item(String id, String kind, String title, String subtitle) {
        return new DeviceLibraryRepository.Item(id, kind, title, subtitle, "", true, !"track".equals(kind), 0L, "");
    }

    static JSONObject json(String id, String kind, String title, String subtitle) throws Exception {
        return CrateLibraryCallbackTest.item(id, kind, true, !"track".equals(kind))
            .put("title", title)
            .put("subtitle", subtitle);
    }

    static Bundle focus(String type, String key, String value) {
        Bundle extras = new Bundle();
        extras.putString(VoiceSearchResolver.EXTRA_FOCUS, type);
        if (key != null) extras.putString(key, value);
        return extras;
    }

    final List<DeviceLibraryRepository.Item> results = Arrays.asList(
        item(ARTIST, "artist", "Radiohead", ""),
        item(ALBUM, "album", "OK Computer", "Radiohead"),
        item("track:t1", "track", "Paranoid Android", "Radiohead"),
        item("track:t2", "track", "Radiohead Song", "Cover Band")
    );

    @Test
    public void playsTheFirstTrackThenAlbumThenArtist() {
        assertEquals(
            "track:t1",
            VoiceSearchResolver.bestMatch(results, "android", VoiceSearchResolver.Focus.ANY, null).id
        );
        assertEquals(
            ALBUM,
            VoiceSearchResolver.bestMatch(results.subList(0, 2), "comp", VoiceSearchResolver.Focus.ANY, null).id
        );
        assertEquals(
            ARTIST,
            VoiceSearchResolver.bestMatch(results.subList(0, 1), "radio", VoiceSearchResolver.Focus.ANY, null).id
        );
        assertNull(VoiceSearchResolver.bestMatch(Arrays.asList(), "x", VoiceSearchResolver.Focus.ANY, null));
    }

    @Test
    public void anExactTitleBeatsAPartialMatch() {
        // "play Radiohead" is the artist, not a track that mentions them.
        assertEquals(
            ARTIST,
            VoiceSearchResolver.bestMatch(results, "radiohead", VoiceSearchResolver.Focus.ANY, null).id
        );
        // Accents, case and punctuation do not matter.
        assertEquals(
            ALBUM,
            VoiceSearchResolver.bestMatch(results, "ok-computer!", VoiceSearchResolver.Focus.ANY, null).id
        );
        assertEquals("beyonce ac dc", VoiceSearchResolver.normalized("  Beyoncé / AC/DC "));
    }

    @Test
    public void aFocusAsksForItsKindAndTheNamedArtist() {
        List<DeviceLibraryRepository.Item> songs = Arrays.asList(
            item("track:cover", "track", "Creep", "Cover Band"),
            item("track:real", "track", "Creep", "Radiohead"),
            item(ARTIST, "artist", "Creep", "")
        );
        assertEquals(
            "track:real",
            VoiceSearchResolver.bestMatch(songs, "Creep", VoiceSearchResolver.Focus.TRACK, "radiohead").id
        );
        assertEquals(
            ARTIST,
            VoiceSearchResolver.bestMatch(songs, "Creep", VoiceSearchResolver.Focus.ARTIST, null).id
        );
        // Nothing of the focused kind: the best other match still plays.
        assertEquals(
            "track:cover",
            VoiceSearchResolver.bestMatch(songs.subList(0, 1), "Creep", VoiceSearchResolver.Focus.ALBUM, null).id
        );

        Bundle song = focus(VoiceSearchResolver.FOCUS_AUDIO, VoiceSearchResolver.EXTRA_TITLE, "Creep");
        assertEquals(VoiceSearchResolver.Focus.TRACK, VoiceSearchResolver.focus(song));
        assertEquals("Creep", VoiceSearchResolver.searchText("creep by radiohead", song, VoiceSearchResolver.Focus.TRACK));
        assertEquals(VoiceSearchResolver.Focus.ANY, VoiceSearchResolver.focus(focus(VoiceSearchResolver.FOCUS_ANY, null, null)));
        assertEquals(VoiceSearchResolver.Focus.ANY, VoiceSearchResolver.focus(null));
        assertEquals("abba", VoiceSearchResolver.searchText(" abba ", null, VoiceSearchResolver.Focus.ANY));
    }

    // "pon Pendulum": a track and an album titled like the artist, listed
    // before the artist the way the device search groups its results.
    final List<DeviceLibraryRepository.Item> pendulum = Arrays.asList(
        item(ALBUM, "album", "Pendulum", "Creedence Clearwater Revival"),
        item("track:title", "track", "Pendulum", "FKA twigs"),
        item(ARTIST, "artist", "Pendulum", "")
    );

    @Test
    public void anArtistNamedExactlyTheQueryBeatsTitlesWithoutAFocus() {
        assertEquals(
            ARTIST,
            VoiceSearchResolver.bestMatch(pendulum, "Pendulum", VoiceSearchResolver.Focus.ANY, null).id
        );
        // Case, accents and punctuation are folded on both sides.
        List<DeviceLibraryRepository.Item> accented = Arrays.asList(
            item("track:t", "track", "Beyoncé", "Someone"),
            item(ARTIST, "artist", "Beyoncé", "")
        );
        assertEquals(
            ARTIST,
            VoiceSearchResolver.bestMatch(accented, "  beyonce! ", VoiceSearchResolver.Focus.ANY, null).id
        );
        // The artist plays their radio.
        VoiceSearchResolver.Match match = VoiceSearchResolver.matchFor(
            VoiceSearchResolver.bestMatch(pendulum, "pendulum", VoiceSearchResolver.Focus.ANY, null)
        );
        assertEquals("station:" + ARTIST, match.request.node);
    }

    @Test
    public void songAndAlbumFocusStillPickTheirKind() {
        assertEquals(
            "track:title",
            VoiceSearchResolver.bestMatch(pendulum, "Pendulum", VoiceSearchResolver.Focus.TRACK, null).id
        );
        assertEquals(
            ALBUM,
            VoiceSearchResolver.bestMatch(pendulum, "Pendulum", VoiceSearchResolver.Focus.ALBUM, null).id
        );
        // A request naming another artist means the title by that artist.
        assertEquals(
            "track:title",
            VoiceSearchResolver.bestMatch(pendulum, "Pendulum", VoiceSearchResolver.Focus.ANY, "FKA twigs").id
        );
        // A partial artist name keeps the existing order (exact titles first).
        List<DeviceLibraryRepository.Item> partial = Arrays.asList(
            item("track:title", "track", "Pendulum", "FKA twigs"),
            item(ARTIST, "artist", "Pendulum Live", "")
        );
        assertEquals(
            "track:title",
            VoiceSearchResolver.bestMatch(partial, "Pendulum", VoiceSearchResolver.Focus.ANY, null).id
        );
    }

    @Test
    public void aVoiceArtistMatchStartsTheArtistStation() throws Exception {
        transport.answer(200, CrateLibraryCallbackTest.page(
            "search",
            json(ALBUM, "album", "Pendulum", "Creedence Clearwater Revival"),
            json("track:title", "track", "Pendulum", "FKA twigs"),
            json(ARTIST, "artist", "Pendulum", "")
        ));

        VoiceSearchResolver.Match match = VoiceSearchResolver.resolve(repository, "Pendulum", null);

        assertEquals("station:" + ARTIST, match.request.node);
        assertEquals(ARTIST, match.fallback.node);
    }

    @Test
    public void eachKindPlaysTheRightQueue() {
        VoiceSearchResolver.Match track = VoiceSearchResolver.matchFor(results.get(2));
        assertEquals(Arrays.asList("track:t1"), track.request.itemIds);
        assertNull(track.request.node);

        VoiceSearchResolver.Match album = VoiceSearchResolver.matchFor(results.get(1));
        assertEquals(ALBUM, album.request.node);
        assertNull(album.fallback);

        VoiceSearchResolver.Match artist = VoiceSearchResolver.matchFor(results.get(0));
        assertEquals("station:" + ARTIST, artist.request.node);
        assertEquals(ARTIST, artist.fallback.node);
    }

    @Test
    public void searchesTheDeviceApiAndPlaysTheBestMatch() throws Exception {
        transport.answer(200, CrateLibraryCallbackTest.page(
            "search",
            json(ARTIST, "artist", "Abba", ""),
            json("track:t9", "track", "Dancing Queen", "Abba")
        ));

        VoiceSearchResolver.Match match = VoiceSearchResolver.resolve(repository, "dancing queen", null);

        assertEquals(DeviceLibraryRepository.Status.OK, match.status);
        assertEquals(Arrays.asList("track:t9"), match.request.itemIds);
        assertTrue(transport.last().url.contains("/api/me/device/search?q=dancing%20queen"));
    }

    @Test
    public void nothingFoundAndFailuresAreReported() throws Exception {
        transport.answer(200, CrateLibraryCallbackTest.page("search"));
        VoiceSearchResolver.Match none = VoiceSearchResolver.resolve(repository, "zzz", null);
        assertEquals(DeviceLibraryRepository.Status.NOT_FOUND, none.status);
        assertNull(none.request);

        transport.answer(500, "");
        assertEquals(
            DeviceLibraryRepository.Status.UNAVAILABLE,
            VoiceSearchResolver.resolve(repository, "other", null).status
        );

        transport.answer(403, "{\"detail\":\"forbidden\"}");
        assertEquals(
            DeviceLibraryRepository.Status.UNSUPPORTED,
            VoiceSearchResolver.resolve(repository, "third", null).status
        );
    }

    @Test
    public void anEmptyQueryPlaysSomethingFromHome() throws Exception {
        transport.answer(200, CrateLibraryCallbackTest.page(
            "home",
            CrateLibraryCallbackTest.item("radio", "folder", false, true),
            json("mix:daily", "mix", "Daily", "")
        ));

        VoiceSearchResolver.Match match = VoiceSearchResolver.resolve(repository, "", null);

        assertNotNull(match.request);
        assertEquals("mix:daily", match.request.node);
        assertTrue(transport.last().url.contains("/api/me/device/browse/home"));
    }

    @Test
    public void anEmptyHomeFallsBackToRecentThenLiked() throws Exception {
        transport.answer(200, CrateLibraryCallbackTest.page("home"));
        transport.answer(200, CrateLibraryCallbackTest.page("recent"));

        VoiceSearchResolver.Match match = VoiceSearchResolver.resolve(repository, "  ", null);

        assertEquals("liked", match.request.node);
        assertEquals(2, transport.requests.size());
    }

    @Test
    public void anEmptyQuerySignedOutAsksToSignIn() throws Exception {
        transport.answer(401, "{\"detail\":\"expired\"}");
        VoiceSearchResolver.Match match = VoiceSearchResolver.resolve(repository, "", null);
        assertEquals(DeviceLibraryRepository.Status.SIGNED_OUT, match.status);
        assertNull(match.request);
    }
}
