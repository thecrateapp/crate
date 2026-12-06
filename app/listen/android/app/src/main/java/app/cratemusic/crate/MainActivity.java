package app.cratemusic.crate;

import android.app.SearchManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.media.AudioManager;
import android.os.Bundle;
import android.os.IBinder;
import android.provider.MediaStore;
import android.util.Log;

import androidx.annotation.Nullable;
import androidx.media3.common.util.UnstableApi;

import com.getcapacitor.BridgeActivity;

@UnstableApi
public class MainActivity extends BridgeActivity {
    private static final String TAG = "CrateMainActivity";
    private static final String EXTRA_HANDLED = BuildConfig.APPLICATION_ID + ".VOICE_SEARCH_HANDLED";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(CrateMediaSessionPlugin.class);
        registerPlugin(CrateCastPlugin.class);
        registerPlugin(CrateNativePlaybackPlugin.class);
        registerPlugin(CrateSocialSharePlugin.class);
        registerPlugin(CrateSecureSessionPlugin.class);
        registerPlugin(CrateDevicePlugin.class);
        registerPlugin(CrateOfflineIntegrityPlugin.class);
        registerPlugin(CrateAppUpdatePlugin.class);
        super.onCreate(savedInstanceState);
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
    }

    // BridgeActivity also hands the launch intent here from onCreate.
    @Override
    protected void onNewIntent(Intent intent) {
        handlePlayFromSearch(intent);
        super.onNewIntent(intent);
    }

    @Override
    public void onResume() {
        super.onResume();
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
    }

    // "Play <query> on Crate" from Assistant on the phone (AA4): the playback
    // service resolves it through the device API like a car's voice request;
    // the WebView then adopts the queue it starts.
    private void handlePlayFromSearch(@Nullable Intent intent) {
        if (!isPlayFromSearch(intent) || intent.getBooleanExtra(EXTRA_HANDLED, false)) return;
        // A recreated activity gets the same launch intent again.
        intent.putExtra(EXTRA_HANDLED, true);
        String query = intent.getStringExtra(SearchManager.QUERY);
        Bundle extras = intent.getExtras() == null ? new Bundle() : new Bundle(intent.getExtras());
        Context context = getApplicationContext();
        ServiceConnection connection = new ServiceConnection() {
            @Override
            public void onServiceConnected(ComponentName name, IBinder binder) {
                if (binder instanceof CrateNativePlaybackService.LocalBinder) {
                    ((CrateNativePlaybackService.LocalBinder) binder)
                        .getService()
                        .playFromSearch(query, extras);
                }
                try {
                    context.unbindService(this);
                } catch (IllegalArgumentException error) {
                    Log.w(TAG, "Playback service was already unbound.", error);
                }
            }

            @Override
            public void onServiceDisconnected(ComponentName name) {}
        };
        context.bindService(
            new Intent(context, CrateNativePlaybackService.class),
            connection,
            Context.BIND_AUTO_CREATE
        );
    }

    static boolean isPlayFromSearch(@Nullable Intent intent) {
        return intent != null &&
            MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH.equals(intent.getAction());
    }
}
