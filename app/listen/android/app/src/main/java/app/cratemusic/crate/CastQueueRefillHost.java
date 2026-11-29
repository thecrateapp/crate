package app.cratemusic.crate;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import androidx.annotation.Nullable;

import com.google.android.gms.cast.framework.CastContext;
import com.google.android.gms.cast.framework.CastSession;
import com.google.android.gms.cast.framework.SessionManager;
import com.google.android.gms.cast.framework.SessionManagerListener;
import com.google.android.gms.cast.framework.media.RemoteMediaClient;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

// One process-wide CastQueueRefill, bound to whichever Cast session is
// connected. It follows the SessionManager itself rather than the Capacitor
// bridge, so the refill survives a frozen WebView and an activity teardown.
// Main thread.
final class CastQueueRefillHost {
    private static final String TAG = "CrateCastQueue";

    @Nullable
    private static CastQueueRefillHost shared;

    private final CastQueueRefill refill;
    @Nullable
    private RemoteCastReceiverQueue receiver;

    private final SessionManagerListener<CastSession> sessionListener =
        new SessionManagerListener<CastSession>() {
            @Override
            public void onSessionStarted(CastSession session, String sessionId) {
                bind(session);
            }

            @Override
            public void onSessionResumed(CastSession session, boolean wasSuspended) {
                bind(session);
            }

            @Override
            public void onSessionEnded(CastSession session, int error) {
                unbind();
            }

            @Override
            public void onSessionSuspended(CastSession session, int reason) {
                unbind();
            }

            @Override
            public void onSessionStarting(CastSession session) {}

            @Override
            public void onSessionStartFailed(CastSession session, int error) {}

            @Override
            public void onSessionEnding(CastSession session) {}

            @Override
            public void onSessionResuming(CastSession session, String sessionId) {}

            @Override
            public void onSessionResumeFailed(CastSession session, int error) {}
        };

    private CastQueueRefillHost(CastQueueRefill refill) {
        this.refill = refill;
    }

    // Null when Cast is unavailable in this build or on this device.
    @Nullable
    static CastQueueRefillHost get(Context context) {
        if (shared != null) return shared;
        Context appContext = context.getApplicationContext();
        try {
            SessionManager sessions = CastContext.getSharedInstance(appContext).getSessionManager();
            DeviceProfileStore profiles = DeviceProfileStore.get(appContext);
            DeviceApiClient api = new DeviceApiClient(profiles);
            CastTicketClient tickets = new CastTicketClient(api);
            CastArtworkClient artwork = new CastArtworkClient(api);
            Handler main = new Handler(Looper.getMainLooper());
            ExecutorService background = Executors.newSingleThreadExecutor(runnable -> {
                Thread thread = new Thread(runnable, "crate-cast-queue");
                thread.setDaemon(true);
                return thread;
            });
            CastQueueRefill refill = new CastQueueRefill(
                NativeCastQueueSource::current,
                tickets::request,
                artwork::request,
                new CastQueueRefill.Scheduler() {
                    @Override
                    public void post(Runnable task) {
                        main.post(task);
                    }

                    @Override
                    public void postDelayed(Runnable task, long delayMs) {
                        main.postDelayed(task, Math.max(0L, delayMs));
                    }

                    @Override
                    public void cancel(Runnable task) {
                        main.removeCallbacks(task);
                    }

                    @Override
                    public long nowMs() {
                        return SystemClock.elapsedRealtime();
                    }
                },
                background
            );
            CastQueueRefillHost host = new CastQueueRefillHost(refill);
            NativeCastQueueSource.addListener(refill::requestReconcile);
            profiles.addListener((profile, reason) -> refill.onProfileChanged(profile != null));
            sessions.addSessionManagerListener(host.sessionListener, CastSession.class);
            host.bind(sessions.getCurrentCastSession());
            shared = host;
            return host;
        } catch (RuntimeException error) {
            Log.w(TAG, "Cast queue refill is unavailable.", error);
            return null;
        }
    }

    // A queue the window path just loaded: plan its refill now.
    void onWindowLoaded(@Nullable CastSession session) {
        bind(session);
        refill.requestReconcile();
    }

    private void bind(@Nullable CastSession session) {
        RemoteMediaClient client = session == null || !session.isConnected()
            ? null
            : session.getRemoteMediaClient();
        if (client == null) {
            unbind();
            return;
        }
        if (receiver != null && receiver.wraps(client)) return;
        unbind();
        receiver = new RemoteCastReceiverQueue(client, refill::requestReconcile);
        receiver.register();
        refill.bind(receiver);
    }

    private void unbind() {
        if (receiver == null) return;
        receiver.unregister();
        refill.unbind(receiver);
        receiver = null;
    }
}
