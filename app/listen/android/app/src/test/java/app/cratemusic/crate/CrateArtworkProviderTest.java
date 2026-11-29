package app.cratemusic.crate;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import android.content.Context;
import android.net.Uri;

import org.robolectric.RuntimeEnvironment;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

// Android Auto artwork (AA6): the content URIs items carry, the provider's
// caller and path checks, and the bounded cache behind it.
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35)
public class CrateArtworkProviderTest {
    static final String AUTHORITY = "app.cratemusic.crate.artwork";
    static final String UID = "0b9f1c53-7d3e-4a8e-9a55-3f5e2b1c9d01";
    static final String COVER = "/api/albums/by-entity/" + UID + "/cover?size=512";
    static final byte[] PNG = {
        (byte) 0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 0x0D, 'I', 'H', 'D', 'R'
    };

    @Rule
    public TemporaryFolder folder = new TemporaryFolder();

    final List<String> fetched = new ArrayList<>();
    final List<DeviceApiClient.BinaryResult> answers = new ArrayList<>();
    long now = 1_000L;
    String server = "https://api.example";
    CarArtworkCache cache;
    File directory;

    @Before
    public void setUp() throws Exception {
        directory = folder.newFolder("car-artwork");
        cache = cache(400, 64L * 1024L * 1024L);
    }

    private CarArtworkCache cache(int maxFiles, long maxBytes) {
        return new CarArtworkCache(
            directory,
            (path, maxImageBytes) -> {
                fetched.add(path);
                assertEquals(CarArtworkCache.MAX_IMAGE_BYTES, maxImageBytes);
                return answers.isEmpty()
                    ? new DeviceApiClient.BinaryResult(DeviceApiClient.Outcome.NETWORK_ERROR, 0, null)
                    : answers.remove(0);
            },
            () -> server,
            () -> now,
            maxFiles,
            maxBytes
        );
    }

    private static DeviceApiClient.BinaryResult ok(byte[] body) {
        return new DeviceApiClient.BinaryResult(DeviceApiClient.Outcome.OK, 200, body);
    }

    private static DeviceApiClient.BinaryResult status(int code) {
        return new DeviceApiClient.BinaryResult(DeviceApiClient.Outcome.HTTP_ERROR, code, null);
    }

    // ── URIs ─────────────────────────────────────────────────────────

    @Test
    public void deviceApiArtworkBecomesAProviderUriAndBack() {
        Uri uri = CarArtwork.contentUri(AUTHORITY, COVER);
        assertNotNull(uri);
        assertEquals("content://" + AUTHORITY + COVER, uri.toString());
        assertEquals(COVER, CarArtwork.apiPath(uri, AUTHORITY));

        assertEquals(
            "/api/albums/12/cover?size=512",
            CarArtwork.apiPathOf("/api/albums/12/cover?size=512")
        );
        assertEquals(
            "/api/artists/by-entity/" + UID + "/photo?size=1024",
            CarArtwork.apiPathOf("/api/artists/by-entity/" + UID + "/photo?size=4096")
        );
        assertEquals("/api/albums/12/cover", CarArtwork.apiPathOf("/api/albums/12/cover?size=big"));
    }

    @Test
    public void onlyDeviceApiArtworkPathsAreServed() {
        for (String url : Arrays.asList(
            null,
            "",
            "https://elsewhere.example/api/albums/12/cover",
            "//elsewhere.example/api/albums/12/cover",
            "/api/me/device/browse/root",
            "/api/tracks/by-entity/" + UID + "/stream",
            "/api/albums/by-entity/../../me/cover",
            "/api/albums/by-entity/%2e%2e/cover",
            "/api/artists/12/background"
        )) {
            assertNull(url, CarArtwork.apiPathOf(url));
            assertNull(url, CarArtwork.contentUri(AUTHORITY, url));
        }
        // Another app's authority or scheme is not ours.
        assertNull(CarArtwork.apiPath(Uri.parse("content://other.artwork" + COVER), AUTHORITY));
        assertNull(CarArtwork.apiPath(Uri.parse("https://" + AUTHORITY + COVER), AUTHORITY));
    }

    @Test
    public void itemsWithoutArtworkGetTheirKindsIcon() {
        CarArtwork artwork = new CarArtwork(AUTHORITY, name -> Uri.parse("android.resource://pkg/drawable/ic_car_" + name));
        assertEquals(
            "android.resource://pkg/drawable/ic_car_playlist",
            artwork.forItem(new DeviceLibraryRepository.Item("mix:daily", "mix", "Daily", "", "", true, false, 0L, ""))
                .toString()
        );
        assertEquals(
            "android.resource://pkg/drawable/ic_car_radio",
            artwork.forItem(new DeviceLibraryRepository.Item("radio", "folder", "Radio", "", "", false, true, 0L, ""))
                .toString()
        );
        assertEquals(
            "content://" + AUTHORITY + COVER,
            artwork.forItem(new DeviceLibraryRepository.Item("album:x", "album", "A", "", COVER, true, true, 0L, ""))
                .toString()
        );
        assertNull(CarArtwork.NONE.forItem(
            new DeviceLibraryRepository.Item("album:x", "album", "A", "", COVER, true, true, 0L, "")
        ));
    }

    @Test
    public void theRealIconsAreBundledVectors() {
        Context context = RuntimeEnvironment.getApplication();
        CarArtwork artwork = CarArtwork.forContext(context);
        Uri play = artwork.icon(CarArtwork.ICON_PLAY);
        assertNotNull(play);
        assertEquals("android.resource", play.getScheme());
        assertEquals("drawable", play.getPathSegments().get(0));
        assertEquals("ic_car_play", play.getPathSegments().get(1));
        for (String name : Arrays.asList(
            CarArtwork.ICON_ALBUM, CarArtwork.ICON_ARTIST, CarArtwork.ICON_PLAYLIST,
            CarArtwork.ICON_TRACK, CarArtwork.ICON_RADIO, CarArtwork.ICON_HOME,
            CarArtwork.ICON_LIBRARY, CarArtwork.ICON_RECENT, CarArtwork.ICON_LIKED,
            CarArtwork.ICON_SHUFFLE
        )) {
            assertNotNull(name, artwork.icon(name));
        }
        assertEquals(context.getPackageName() + ".artwork", CrateArtworkProvider.authority(context));
    }

    // ── Provider ─────────────────────────────────────────────────────

    @Test
    public void onlyMediaBrowsersAndCrateMayOpenArtwork() {
        String own = "app.cratemusic.crate.debug";
        assertTrue(CrateArtworkProvider.isAllowedCaller("com.google.android.projection.gearhead", own));
        assertTrue(CrateArtworkProvider.isAllowedCaller("com.android.car.media", own));
        assertTrue(CrateArtworkProvider.isAllowedCaller(own, own));
        assertFalse(CrateArtworkProvider.isAllowedCaller("com.example.reader", own));
        assertFalse(CrateArtworkProvider.isAllowedCaller(null, own));
        assertFalse(CrateArtworkProvider.isAllowedCaller("", own));
    }

    @Test
    public void aMissingImageIsANeutralIconNotAnError() {
        Context context = RuntimeEnvironment.getApplication();
        File album = CrateArtworkProvider.fallbackFile(context, COVER);
        File artist = CrateArtworkProvider.fallbackFile(context, "/api/artists/by-entity/" + UID + "/photo");
        assertNotNull(album);
        assertNotNull(artist);
        assertTrue(album.length() > 0);
        assertEquals("album.png", album.getName());
        assertEquals("artist.png", artist.getName());
        // Rendered once, then reused.
        assertEquals(album.lastModified(), CrateArtworkProvider.fallbackFile(context, COVER).lastModified());
    }

    // ── Cache ────────────────────────────────────────────────────────

    @Test
    public void anImageIsFetchedOnceAndServedFromDisk() throws Exception {
        answers.add(ok(PNG));

        CarArtworkCache.Lookup first = cache.get(COVER);
        CarArtworkCache.Lookup second = cache.get(COVER);

        assertEquals(CarArtworkCache.Outcome.IMAGE, first.outcome);
        assertEquals(first.file, second.file);
        assertArrayEquals(PNG, Files.readAllBytes(first.file.toPath()));
        assertEquals(Arrays.asList(COVER), fetched);
        // The file name never carries the path, the server or a token.
        assertFalse(first.file.getName().contains("api"));
        assertEquals(64, first.file.getName().length());
    }

    @Test
    public void eachServerHasItsOwnCopy() {
        answers.add(ok(PNG));
        answers.add(ok(PNG));

        File first = cache.get(COVER).file;
        server = "https://other.example";
        File second = cache.get(COVER).file;

        assertFalse(first.equals(second));
        assertEquals(2, fetched.size());
    }

    @Test
    public void failuresAreRememberedForAWhile() {
        answers.add(status(404));
        assertEquals(CarArtworkCache.Outcome.MISSING, cache.get(COVER).outcome);
        assertEquals(CarArtworkCache.Outcome.MISSING, cache.get(COVER).outcome);
        assertEquals(1, fetched.size());

        now += CarArtworkCache.MISSING_RETRY_MS;
        answers.add(ok(PNG));
        assertEquals(CarArtworkCache.Outcome.IMAGE, cache.get(COVER).outcome);
        assertEquals(2, fetched.size());

        String other = "/api/albums/12/cover?size=512";
        assertEquals(CarArtworkCache.Outcome.UNAVAILABLE, cache.get(other).outcome);
        assertEquals(CarArtworkCache.Outcome.UNAVAILABLE, cache.get(other).outcome);
        now += CarArtworkCache.NETWORK_RETRY_MS;
        cache.get(other);
        assertEquals(4, fetched.size());
    }

    @Test
    public void notAnImageIsNeverCached() {
        answers.add(ok("<html>proxy error</html>".getBytes()));
        assertEquals(CarArtworkCache.Outcome.MISSING, cache.get(COVER).outcome);
        assertEquals(0, directory.listFiles().length);
        assertFalse(CarArtworkCache.isImage(null));
        assertFalse(CarArtworkCache.isImage(new byte[] {(byte) 0xFF, (byte) 0xD8}));
        assertTrue(CarArtworkCache.isImage(new byte[] {
            (byte) 0xFF, (byte) 0xD8, (byte) 0xFF, 0, 0, 0, 0, 0, 0, 0, 0, 0
        }));
        assertTrue(CarArtworkCache.isImage("RIFF0000WEBPVP8 ".getBytes()));
    }

    @Test
    public void withoutAProfileNothingIsFetched() {
        server = null;
        assertEquals(CarArtworkCache.Outcome.UNAVAILABLE, cache.get(COVER).outcome);
        assertTrue(fetched.isEmpty());
    }

    @Test
    public void theCacheDropsTheLeastRecentlyUsedFiles() {
        CarArtworkCache small = cache(2, 1024L);
        for (int index = 1; index <= 3; index++) {
            answers.add(ok(PNG));
            now += 10_000L;
            assertEquals(CarArtworkCache.Outcome.IMAGE, small.get("/api/albums/" + index + "/cover").outcome);
            if (index == 2) {
                // Album 1 is used again, so album 2 is the oldest.
                now += 10_000L;
                small.get("/api/albums/1/cover");
            }
        }
        assertEquals(2, directory.listFiles().length);
        int before = fetched.size();
        small.get("/api/albums/1/cover");
        small.get("/api/albums/3/cover");
        assertEquals(before, fetched.size());
    }

    @Test
    public void serverErrorsAreTransientAndRefusalsAreMissing() {
        assertEquals(CarArtworkCache.Outcome.UNAVAILABLE, CarArtworkCache.failureOutcome(status(503)));
        assertEquals(CarArtworkCache.Outcome.MISSING, CarArtworkCache.failureOutcome(status(413)));
        assertEquals(
            CarArtworkCache.Outcome.MISSING,
            CarArtworkCache.failureOutcome(
                new DeviceApiClient.BinaryResult(DeviceApiClient.Outcome.FORBIDDEN, 403, null)
            )
        );
        assertEquals(
            CarArtworkCache.Outcome.UNAVAILABLE,
            CarArtworkCache.failureOutcome(
                new DeviceApiClient.BinaryResult(DeviceApiClient.Outcome.UNAUTHORIZED, 401, null)
            )
        );
    }

    // ── Binary device API requests ───────────────────────────────────

    @Test
    public void binaryReadsAreBounded() throws IOException {
        DeviceApiClient.BinaryResponse small =
            DeviceApiClient.readBounded(200, new ByteArrayInputStream(PNG), 64);
        assertArrayEquals(PNG, small.body);
        assertFalse(small.tooLarge);

        DeviceApiClient.BinaryResponse large =
            DeviceApiClient.readBounded(200, new ByteArrayInputStream(new byte[100]), 64);
        assertTrue(large.tooLarge);
        assertEquals(0, large.body.length);
    }

    @Test
    public void binaryRequestsCarryTheDeviceTokenAndHonourItsRefusal() throws Exception {
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        DeviceProfileStore store = new DeviceProfileStore(
            DeviceProfileStoreTest.preferences(),
            new DeviceProfileStoreTest.FakeCodec(),
            false
        );
        store.save(DeviceProfileStoreTest.profile("https://api.example/", "crv_device"));
        List<DeviceApiClient.Request> requests = new ArrayList<>();
        List<DeviceApiClient.BinaryResponse> responses = new ArrayList<>(Arrays.asList(
            new DeviceApiClient.BinaryResponse(200, PNG, false),
            new DeviceApiClient.BinaryResponse(200, null, true),
            new DeviceApiClient.BinaryResponse(401, null, false)
        ));
        DeviceApiClient client = new DeviceApiClient(
            store,
            request -> {
                throw new AssertionError("JSON transport used for artwork");
            },
            (request, maxBytes) -> {
                requests.add(request);
                return responses.remove(0);
            },
            () -> 0L
        );

        DeviceApiClient.BinaryResult image = client.getBinary(COVER, CarArtworkCache.MAX_IMAGE_BYTES);
        assertTrue(image.isOk());
        assertEquals("https://api.example" + COVER, requests.get(0).url);
        assertEquals("Bearer crv_device", requests.get(0).headers.get("Authorization"));
        assertEquals("image/*", requests.get(0).headers.get("Accept"));
        // The token never reaches a log line.
        assertFalse(requests.get(0).toString().contains("crv_device"));

        DeviceApiClient.BinaryResult tooLarge = client.getBinary(COVER, CarArtworkCache.MAX_IMAGE_BYTES);
        assertEquals(DeviceApiClient.Outcome.HTTP_ERROR, tooLarge.outcome);
        assertEquals(413, tooLarge.status);

        DeviceApiClient.BinaryResult refused = client.getBinary(COVER, CarArtworkCache.MAX_IMAGE_BYTES);
        assertEquals(DeviceApiClient.Outcome.UNAUTHORIZED, refused.outcome);
        assertNull(store.current());
        assertEquals(
            DeviceApiClient.Outcome.NO_PROFILE,
            client.getBinary(COVER, CarArtworkCache.MAX_IMAGE_BYTES).outcome
        );
    }
}
