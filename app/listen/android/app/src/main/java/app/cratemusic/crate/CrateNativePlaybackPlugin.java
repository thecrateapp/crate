package app.cratemusic.crate;

import android.Manifest;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Log;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;

import androidx.media3.common.util.UnstableApi;

import org.json.JSONException;
import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

@CapacitorPlugin(
    name = "CrateNativePlayback",
    permissions = {
        @Permission(alias = "notifications", strings = { Manifest.permission.POST_NOTIFICATIONS })
    }
)
@UnstableApi
public class CrateNativePlaybackPlugin extends Plugin {
    private static final String TAG = "CrateNativePlaybackPlugin";
    // Bumped when a method or event changes incompatibly; JS reads it from
    // getCapabilities (native-playback-contract.fixtures.json).
    static final int CONTRACT_VERSION = 1;

    private CrateNativePlaybackService service;
    private boolean binding = false;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    private final ServiceConnection connection = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            CrateNativePlaybackService.LocalBinder localBinder =
                (CrateNativePlaybackService.LocalBinder) binder;
            service = localBinder.getService();
            service.setEventSink((eventName, payload) -> notifyListeners(eventName, payload, true));
            binding = false;
            notifyListeners("ready", service.getSnapshot(), true);
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            if (service != null) {
                service.setEventSink(null);
            }
            service = null;
            binding = false;
        }
    };

    @Override
    public void load() {
        super.load();
        bindPlaybackService();
    }

    // What this engine supports, so JS stops inferring it from the platform.
    // Server rollout flags still gate Smart Mix modes on top of this.
    @PluginMethod
    public void getCapabilities(PluginCall call) {
        call.resolve(capabilities());
    }

    static JSObject capabilities() {
        JSObject payload = new JSObject();
        payload.put("platform", "android");
        payload.put("contractVersion", CONTRACT_VERSION);
        payload.put("crossfade", true);
        payload.put("eq", true);
        payload.put("beatmatch", true);
        payload.put("bassHandoff", true);
        payload.put("streamCache", true);
        payload.put("nativePlayReporting", true);
        return payload;
    }

    @PluginMethod
    public void getState(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> call.resolve(service.getSnapshot()));
    }

    // The queue native holds, with track metadata when native started it
    // itself (a car), so JS can adopt it on app open (AA4).
    @PluginMethod
    public void getQueue(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> call.resolve(service.getQueue()));
    }

    @PluginMethod
    public void drainEvents(PluginCall call) {
        mainHandler.post(() -> {
            JSObject payload = new JSObject();
            payload.put("events", service == null ? new JSArray() : service.drainEvents());
            call.resolve(payload);
        });
    }

    @PluginMethod
    public void getDurableEvents(PluginCall call) {
        mainHandler.post(() -> {
            JSObject payload = new JSObject();
            payload.put("events", service == null ? new JSArray() : service.getDurableEvents());
            call.resolve(payload);
        });
    }

    @PluginMethod
    public void ackEvents(PluginCall call) {
        // getLong() ignores numbers small enough to arrive as Integer.
        long sequence = call.getData().optLong("sequence", 0L);
        mainHandler.post(() -> {
            if (service != null && sequence > 0L) {
                service.acknowledgeDurableEvents(sequence);
            }
            call.resolve();
        });
    }

    @PluginMethod
    public void setQueue(PluginCall call) {
        if (!ensureService(call)) return;
        JSArray tracks = call.getArray("tracks");
        List<NativeTrack> parsedTracks;
        List<JSONObject> parsedTransitionPlans;
        try {
            parsedTracks = parseTracks(tracks);
            parsedTransitionPlans = parseTransitionPlans(
                call.getArray("transitionPlans")
            );
        } catch (JSONException e) {
            call.reject("Invalid queue payload");
            return;
        }
        runOnMain(call, () -> {
            service.setQueue(
                call.getString("revision", ""),
                parsedTracks,
                call.getInt("currentIndex", 0),
                Math.round(call.getDouble("positionMs", 0.0)),
                call.getBoolean("autoplay", true),
                call.getString("repeat", "off"),
                call.getInt("crossfadeMs", 0),
                (float) call.getDouble("volume", 1.0).doubleValue(),
                parsedTransitionPlans
            );
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void setTransitionPlans(PluginCall call) {
        if (!ensureService(call)) return;
        List<JSONObject> parsedTransitionPlans;
        try {
            parsedTransitionPlans = parseTransitionPlans(
                call.getArray("transitionPlans")
            );
        } catch (JSONException e) {
            call.reject("Invalid transition plans payload");
            return;
        }
        runOnMain(call, () -> {
            JSObject result = new JSObject();
            result.put(
                "accepted",
                service.setTransitionPlans(
                    call.getString("revision", ""),
                    parsedTransitionPlans
                )
            );
            call.resolve(result);
        });
    }

    @PluginMethod
    public void appendTracks(PluginCall call) {
        if (!ensureService(call)) return;
        try {
            List<NativeTrack> tracks = parseTracks(call.getArray("tracks"));
            runOnMain(call, () -> {
                service.appendTracks(call.getString("revision", ""), tracks);
                call.resolve(service.getSnapshot());
            });
        } catch (JSONException e) {
            call.reject("Invalid tracks payload");
        }
    }

    @PluginMethod
    public void insertTrack(PluginCall call) {
        if (!ensureService(call)) return;
        try {
            JSONObject track = call.getObject("track");
            NativeTrack parsedTrack = parseTrack(track);
            runOnMain(call, () -> {
                service.insertTrack(call.getString("revision", ""), call.getInt("index", 0), parsedTrack);
                call.resolve(service.getSnapshot());
            });
        } catch (JSONException e) {
            call.reject("Invalid track payload");
        }
    }

    @PluginMethod
    public void removeTrack(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.removeTrack(call.getString("revision", ""), call.getInt("index", -1));
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void reorderTrack(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.reorderTrack(call.getString("revision", ""), call.getInt("fromIndex", -1), call.getInt("toIndex", -1));
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void play(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.play();
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void pause(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.pause();
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void stop(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.stopPlayback();
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void seekTo(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.seekTo(Math.round(call.getDouble("positionMs", 0.0)));
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void jumpTo(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.jumpTo(call.getInt("index", 0), call.getBoolean("autoplay", true));
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void next(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.next();
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void previous(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.previous();
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void setRepeat(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.setRepeat(call.getString("repeat", "off"));
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void setCrossfadeMs(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.setCrossfadeMs(call.getInt("crossfadeMs", 0));
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void setVolume(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.setAppVolume((float) call.getDouble("volume", 1.0).doubleValue());
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void setPlaybackRate(PluginCall call) {
        if (!ensureService(call)) return;
        runOnMain(call, () -> {
            service.setPlaybackRate((float) call.getDouble("rate", 1.0).doubleValue());
            call.resolve(service.getSnapshot());
        });
    }

    @PluginMethod
    public void setEq(PluginCall call) {
        if (!ensureService(call)) return;
        try {
            float[] gains = parseGains(call.getArray("gains"));
            runOnMain(call, () -> {
                service.setEq(
                    call.getBoolean("enabled", false),
                    gains,
                    call.getInt("rampMs", (int) CrateNativePlaybackService.DEFAULT_EQ_RAMP_MS)
                );
                call.resolve(service.getSnapshot());
            });
        } catch (JSONException e) {
            call.reject("Invalid EQ gains payload");
        }
    }

    @PluginMethod
    public void getAppendedTracks(PluginCall call) {
        if (!ensureService(call)) return;
        String revision = call.getString("revision", "");
        long afterSequence = call.getData().optLong("afterSequence", 0L);
        runOnMain(call, () -> call.resolve(service.getAppendedTracks(revision, afterSequence)));
    }

    @PluginMethod
    public void setContinuation(PluginCall call) {
        if (!ensureService(call)) return;
        NativeContinuationClient.Config config =
            NativeContinuationClient.Config.fromJson(call.getData());
        runOnMain(call, () -> {
            service.setContinuationConfig(config);
            call.resolve();
        });
    }

    @Override
    protected void handleOnStart() {
        super.handleOnStart();
        if (service != null) {
            service.setAppInForeground(true);
        }
    }

    @Override
    protected void handleOnStop() {
        super.handleOnStop();
        if (service != null) {
            service.setAppInForeground(false);
        }
    }

    @Override
    protected void handleOnDestroy() {
        if (service != null) {
            service.setEventSink(null);
        }
        try {
            getContext().unbindService(connection);
        } catch (IllegalArgumentException error) {
            Log.w(TAG, "Playback service was not bound during bridge teardown.", error);
        }
        service = null;
        binding = false;
        super.handleOnDestroy();
    }

    private boolean ensureService(PluginCall call) {
        if (service != null) return true;
        bindPlaybackService();
        call.reject("Native playback service is not ready");
        return false;
    }

    private interface MainThreadAction {
        void run();
    }

    private void runOnMain(PluginCall call, MainThreadAction action) {
        mainHandler.post(() -> {
            if (service == null) {
                bindPlaybackService();
                call.reject("Native playback service is not ready");
                return;
            }
            try {
                action.run();
            } catch (RuntimeException e) {
                call.reject("Native playback command failed", e);
            }
        });
    }

    private void bindPlaybackService() {
        if (binding || service != null) return;
        binding = true;
        Intent intent = new Intent(getContext(), CrateNativePlaybackService.class);
        getContext().bindService(intent, connection, Context.BIND_AUTO_CREATE);
    }

    static List<NativeTrack> parseTracks(JSONArray tracks)
        throws JSONException {
        List<NativeTrack> parsed = new ArrayList<>();
        if (tracks == null) return parsed;
        for (int i = 0; i < tracks.length(); i++) {
            parsed.add(parseTrack(tracks.getJSONObject(i)));
        }
        return parsed;
    }

    static List<JSONObject> parseTransitionPlans(JSONArray plans)
        throws JSONException {
        List<JSONObject> parsed = new ArrayList<>();
        if (plans == null) return parsed;
        for (int i = 0; i < plans.length(); i++) {
            JSONObject plan = plans.getJSONObject(i);
            if (plan == null) throw new JSONException("Missing transition plan");
            parsed.add(plan);
        }
        return parsed;
    }

    static NativeTrack parseTrack(JSONObject track)
        throws JSONException {
        if (track == null) throw new JSONException("Missing track");
        return new NativeTrack(
            track.optString("id", ""),
            track.optString("entityUid", ""),
            track.optString("url", ""),
            track.optString("authorization", ""),
            track.optString("title", "Unknown"),
            track.optString("artist", ""),
            track.optString("album", ""),
            track.optString("artwork", ""),
            track.optString("artworkAuthorization", ""),
            Math.round(track.optDouble("durationMs", 0.0)),
            parseGains(track.optJSONArray("eqGains"))
        );
    }

    static float[] parseGains(JSONArray gains) throws JSONException {
        if (gains == null) return null;
        float[] parsed = new float[10];
        int limit = Math.min(10, gains.length());
        for (int i = 0; i < limit; i++) {
            parsed[i] = (float) gains.getDouble(i);
        }
        return parsed;
    }
}
