package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertSame;
import static org.junit.Assert.assertTrue;

import android.content.Intent;

import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.Player;
import androidx.media3.session.MediaLibraryService;
import androidx.media3.session.MediaSession;

import com.getcapacitor.JSObject;
import com.google.common.util.concurrent.MoreExecutors;

import java.lang.reflect.Field;
import java.util.Collections;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ServiceController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.LooperMode;

import static org.robolectric.Shadows.shadowOf;
import android.os.Looper;

// The service end to end without the WebView: a browse id resolved by the
// library callback loads through the session's player as a native-owned
// queue (AA1).
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35)
@LooperMode(LooperMode.Mode.PAUSED)
public class NativeLibraryServiceTest {
    private ServiceController<CrateNativePlaybackService> controller;
    private CrateNativePlaybackService service;
    private final DeviceLibraryRepositoryTest.ScriptedTransport transport =
        new DeviceLibraryRepositoryTest.ScriptedTransport();

    private Object field(String name) throws Exception {
        Field field = CrateNativePlaybackService.class.getDeclaredField(name);
        field.setAccessible(true);
        return field.get(service);
    }

    private void setField(String name, Object value) throws Exception {
        Field field = CrateNativePlaybackService.class.getDeclaredField(name);
        field.setAccessible(true);
        field.set(service, value);
    }

    @Before
    public void setUp() throws Exception {
        controller = Robolectric.buildService(CrateNativePlaybackService.class).create();
        service = controller.get();
        DeviceProfileStoreTest.preferences().edit().clear().commit();
        DeviceProfileStore store = new DeviceProfileStore(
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
        setField("libraryRepository", repository);
        setField(
            "libraryCallback",
            new CrateLibraryCallback(
                new MediaSession.Callback() {},
                repository,
                MoreExecutors.newDirectExecutorService(),
                Runnable::run,
                new CrateLibraryCallbackTest.FakeHost(),
                new CrateLibraryCallback.Strings("Crate", "Sign in", "Offline")
            )
        );
    }

    @After
    public void tearDown() {
        controller.destroy();
    }

    @Test
    public void servesAMediaLibrarySessionToBrowsers() throws Exception {
        MediaSession session = service.onGetSession(null);
        assertTrue(session instanceof MediaLibraryService.MediaLibrarySession);
        assertNotNull(service.onBind(new Intent(MediaLibraryService.SERVICE_INTERFACE)));
        assertNotNull(service.onBind(new Intent("android.media.browse.MediaBrowserService")));
        assertSame(session, field("mediaSession"));
    }

    @Test
    public void aCarPlayRequestLoadsANativeOwnedQueue() throws Exception {
        JSONArray tracks = new JSONArray();
        for (String uid : new String[] {"u1", "u2"}) {
            tracks.put(new JSONObject()
                .put("id", uid)
                .put("entityUid", uid)
                .put("url", "/api/tracks/by-entity/" + uid + "/stream")
                .put("title", "Song " + uid)
                .put("artist", "Artist")
                .put("durationMs", 1000));
        }
        transport.answer(200, new JSONObject().put("tracks", tracks).put("start_index", 1).toString());
        CrateLibraryCallback callback = (CrateLibraryCallback) field("libraryCallback");
        MediaSession.MediaItemsWithStartPosition resolved = callback.onSetMediaItems(
            null,
            null,
            Collections.singletonList(
                new MediaItem.Builder().setMediaId(DeviceLibraryRepositoryTest.ALBUM).build()
            ),
            C.INDEX_UNSET,
            C.TIME_UNSET
        ).get();
        Player player = (Player) field("player");

        player.setMediaItems(resolved.mediaItems, resolved.startIndex, resolved.startPositionMs);
        shadowOf(Looper.getMainLooper()).idle();

        JSObject snapshot = service.getSnapshot();
        assertTrue(snapshot.getString("revision").startsWith(CrateNativePlaybackService.NATIVE_REVISION_PREFIX));
        assertEquals(2, snapshot.getInt("queueSize"));
        assertEquals(1, player.getCurrentMediaItemIndex());
        assertEquals(2, player.getMediaItemCount());
        assertFalse((boolean) field("resumeAuthorizationPending"));

        // The Cast queue refill (CQ) follows whatever queue native plays, a
        // car-started one included: entity uids let it mint receiver tickets.
        NativeCastQueueSource.Snapshot cast = NativeCastQueueSource.current();
        assertNotNull(cast);
        assertEquals(snapshot.getString("revision"), cast.revision);
        assertEquals(2, cast.tracks.size());
        assertEquals("u1", cast.tracks.get(0).entityUid);
        assertEquals(
            "https://api.example/api/tracks/by-entity/u2/stream",
            cast.tracks.get(1).url
        );
    }
}
