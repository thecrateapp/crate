package app.cratemusic.crate;

import android.app.PendingIntent;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.Binder;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import androidx.annotation.Nullable;
import androidx.annotation.OptIn;
import androidx.core.content.ContextCompat;
import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.audio.AudioProcessor;
import androidx.media3.common.util.ExperimentalApi;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.DefaultDataSource;
import androidx.media3.datasource.DefaultHttpDataSource;
import androidx.media3.datasource.DataSource;
import androidx.media3.datasource.DataSourceBitmapLoader;
import androidx.media3.datasource.DataSpec;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.datasource.ResolvingDataSource;
import androidx.media3.datasource.cache.Cache;
import androidx.media3.exoplayer.DefaultRenderersFactory;
import androidx.media3.exoplayer.DefaultLoadControl;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.analytics.AnalyticsListener;
import androidx.media3.exoplayer.audio.AudioSink;
import androidx.media3.exoplayer.audio.DefaultAudioSink;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.session.CommandButton;
import androidx.media3.session.CacheBitmapLoader;
import androidx.media3.session.DefaultMediaNotificationProvider;
import androidx.media3.session.MediaLibraryService;
import androidx.media3.session.MediaSession;
import androidx.media3.session.MediaSessionService;
import androidx.media3.session.SessionError;
import androidx.media3.session.SessionResult;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.google.common.util.concurrent.ListeningExecutorService;
import com.google.common.util.concurrent.MoreExecutors;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Predicate;

@UnstableApi
public class CrateNativePlaybackService extends MediaLibraryService {
    private static final String TAG = "CrateNativePlayback";
    private static final String CHANNEL_ID = "crate_playback";
    private static final int NOTIFICATION_ID = 7301;

    private static final int PLAY_EVENT_CHECKPOINT_MS = 5000;
    private static final int MAX_BUFFERED_EVENTS = 1000;
    // About two hours of 5 s play checkpoints with the WebView frozen.
    private static final int MAX_DURABLE_EVENTS = 1500;
    private static final String DURABLE_EVENTS_FILE = "native_playback_events.jsonl";
    // After the load policy's own retries give up, keep trying to resume for
    // this long, at most once per interval.
    private static final long NETWORK_RECOVERY_WINDOW_MS = 15 * 60_000L;
    private static final long NETWORK_RECOVERY_INTERVAL_MS = 5_000L;
    private static final long MIX_PROGRESS_EVENT_INTERVAL_MS = 250L;

    private final IBinder binder = new LocalBinder();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Runnable positionTicker = new Runnable() {
        @Override
        public void run() {
            if (!positionTickerStarted) return;
            emitPosition();
            emitPlayEventCheckpointIfNeeded();
            positionTickerStarted = false;
            syncPositionTicker();
        }
    };
    private final Runnable nativeMixTicker = new Runnable() {
        @Override
        public void run() {
            nativeMixTickerStarted = false;
            evaluateNativeMix();
            syncNativeMixTicker();
        }
    };
    static final boolean USE_PCM_BUS = true;
    static final long DEFAULT_EQ_RAMP_MS = 80L;
    static final int DECK_BACK_BUFFER_MS = 5_000;
    private final PcmBusMixer pcmBusMixer = new PcmBusMixer();
    private final NativeQueueState queueState = new NativeQueueState();
    private final NativeContinuationPolicy continuationPolicy =
        new NativeContinuationPolicy();
    private final NativeContinuationPolicy refillPolicy = new NativeContinuationPolicy();
    private final Runnable refillRetry = this::maybeRefillQueue;
    private final Runnable planRetry = this::maybeRequestContinuation;
    private final Runnable endedPlaybackTimeout = this::settleEndedPlayback;
    private String refillSessionId = "";
    private int refillBatchIndex;
    private static final int REFILL_BATCH = 10;
    private static final int MAX_APPENDED_LOG = 200;
    private final List<JSObject> appendedLog = new ArrayList<>();
    private String appendedLogRevision = "";
    private long appendSequence = 0L;
    private final NativeContinuationClient continuationClient =
        new NativeContinuationClient(NativeContinuationClient.httpTransport());
    private final ExecutorService continuationExecutor =
        Executors.newSingleThreadExecutor();
    @Nullable
    private volatile NativeContinuationClient.Config continuationConfig;
    // The last configuration JS sent: its Smart Mix modes also shape the
    // continuation of queues native starts itself.
    @Nullable
    private volatile NativeContinuationClient.Config continuationModes;
    // Set while the current queue is one native started from the device API
    // (a car, AA4); null for queues JS loaded.
    @Nullable
    private volatile LibraryContinuation libraryContinuation;
    // A restored native-owned checkpoint whose radio or mix refilled through
    // the device token before process death.
    private boolean restoredLibraryRefill = false;
    private boolean appInForeground = true;
    private final NativePlaybackTelemetry telemetry =
        new NativePlaybackTelemetry(MAX_BUFFERED_EVENTS);

    private final NativeEventSequence nativeEventSequence = new NativeEventSequence();
    private final NativeMixStateReporter mixStateReporter = new NativeMixStateReporter(
        payload -> emit("mixStateChanged", payload)
    );

    private ExoPlayer deckAPlayer;
    private ExoPlayer deckBPlayer;
    private CrateMixPlayer player;
    private ExoPlayerNativePlaybackDeck deckA;
    private ExoPlayerNativePlaybackDeck deckB;
    private NativeMixController mixController;
    private NativeMixAudioProcessor deckAAudioProcessor;
    private NativeMixAudioProcessor deckBAudioProcessor;
    private NativeInterruptionCoordinator interruptionCoordinator;
    private NativeEqController eqController;
    private volatile Map<String, String> streamAuthorizationByOrigin =
        Collections.emptyMap();
    private volatile Map<String, String> artworkAuthorizationByOrigin =
        Collections.emptyMap();
    private DataSource.Factory artworkDataSourceFactory;
    @Nullable
    private volatile DeviceProfileStore deviceProfileStore;
    private AudioManager audioManager;
    private AudioFocusRequest audioFocusRequest;
    private MediaLibrarySession mediaSession;
    // The media library (Android Auto, phase AA1): browse, search and play
    // requests resolved through the device API without the WebView.
    static final String NATIVE_REVISION_PREFIX = "native:";
    private final ListeningExecutorService libraryExecutor =
        MoreExecutors.listeningDecorator(Executors.newFixedThreadPool(2));
    @Nullable
    private DeviceLibraryRepository libraryRepository;
    @Nullable
    private CrateLibraryCallback libraryCallback;
    @Nullable
    private DeviceProfileStore.Listener libraryProfileListener;
    private boolean nativeResumeInFlight = false;
    private PlaybackCheckpointStore checkpointStore;
    @Nullable
    private NativeDurableEventLog durableEventLog;
    // Plays of native-owned queues, reported by native (AA5, D4).
    @Nullable
    private NativePlayReporting playReporting;
    private final ExecutorService playEventExecutor = Executors.newSingleThreadExecutor();
    @Nullable
    private ConnectivityManager.NetworkCallback playReportingNetworkCallback;
    @Nullable
    private Cache streamCache;
    @Nullable
    private NativeStreamCache.Prefetcher streamPrefetcher;
    private final NativeNetworkRecoveryPolicy networkRecovery =
        new NativeNetworkRecoveryPolicy(
            NETWORK_RECOVERY_WINDOW_MS,
            NETWORK_RECOVERY_INTERVAL_MS
        );
    private final Runnable networkRecoveryAttempt = this::attemptNetworkRecovery;
    @Nullable
    private ConnectivityManager.NetworkCallback networkRecoveryCallback;
    private int crossfadeMs = 0;
    private boolean positionTickerStarted = false;
    private boolean nativeMixTickerStarted = false;
    private final NativePlayEventCheckpoints playEventCheckpoints =
        new NativePlayEventCheckpoints(PLAY_EVENT_CHECKPOINT_MS);
    private final NativeDeckErrorRouter deckErrorRouter = new NativeDeckErrorRouter(
        deck -> mixController != null && mixController.onDeckError(deck)
    );
    private float[] currentEqGains = new float[10];
    private boolean eqEnabled = false;
    private long eqRampMs = DEFAULT_EQ_RAMP_MS;
    private boolean sessionRegistered = false;
    private boolean resumeAuthorizationPending = false;
    private boolean restoredPlayWhenReady = false;
    private ResumeAuthorizationIntent resumeAuthorizationIntent;
    private boolean audioFocusHeld = false;
    private boolean handlingInterruption = false;
    private boolean noisyReceiverRegistered = false;
    private NativeTransitionPlan activeTransitionPlan;
    private ExoPlayerNativePlaybackDeck transitionOutgoingDeck;
    private String fallenBackEdge = "";
    private String lastMixDiagnostic = "";
    private int transitionOutgoingIndex = -1;
    private long transitionStartedWallMs;
    private long lastTransitionProgressEventElapsedMs;
    private final AudioManager.OnAudioFocusChangeListener
        audioFocusChangeListener = this::handleAudioFocusChange;
    static final String CAPTURE_START_ACTION = BuildConfig.APPLICATION_ID + ".BUS_CAPTURE_START";
    static final String CAPTURE_STOP_ACTION = BuildConfig.APPLICATION_ID + ".BUS_CAPTURE_STOP";
    static final String SEEK_TO_CUE_ACTION = BuildConfig.APPLICATION_ID + ".BUS_SEEK_TO_CUE";
    private boolean captureReceiverRegistered;
    private final BroadcastReceiver captureReceiver =
        new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (intent != null) handleCaptureIntent(intent);
            }
        };
    private final BroadcastReceiver noisyAudioReceiver =
        new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (
                    intent == null ||
                    !AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(
                        intent.getAction()
                    )
                ) {
                    return;
                }
                if (interruptionCoordinator != null) {
                    interruptionCoordinator.onNoisyRoute();
                }
                abandonPlaybackFocus();
            }
        };

    // The Cast queue refill (CQ) reads the queue through this provider.
    private final NativeCastQueueSource.Provider castQueueProvider = this::castQueueSnapshot;
    // While a Cast session is connected the receiver's plays are
    // CastPlayReporter's: the local reporter hands over (phase CR).
    private final CastPlayReportingHost.RemotePlaybackListener castPlaybackListener =
        active -> {
            NativePlayReporting reporting = playReporting;
            if (reporting != null) reporting.onRemotePlaybackChanged(active);
        };

    public final class LocalBinder extends Binder {
        CrateNativePlaybackService getService() {
            return CrateNativePlaybackService.this;
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        stopLegacyPlaybackService();
        deviceProfileStore = DeviceProfileStore.get(this);
        NativeCastQueueSource.attach(castQueueProvider);
        streamCache = NativeStreamCache.shared(this);
        if (streamCache != null) {
            streamPrefetcher = new NativeStreamCache.Prefetcher(
                streamCache,
                authorizedStreamDataSourceFactory()
            );
        }
        createNotificationChannel();
        DefaultMediaNotificationProvider notificationProvider =
            new DefaultMediaNotificationProvider.Builder(this)
                .setChannelId(CHANNEL_ID)
                .setChannelName(R.string.crate_playback_channel_name)
                .setNotificationId(NOTIFICATION_ID)
                .build();
        notificationProvider.setSmallIcon(R.drawable.ic_stat_crate);
        setMediaNotificationProvider(notificationProvider);
        deckAAudioProcessor = new NativeMixAudioProcessor();
        deckBAudioProcessor = new NativeMixAudioProcessor();
        deckAAudioProcessor.setEnvelopeReporter(
            summary -> Log.i(NativeMixAudioProcessor.QOE_TAG, summary)
        );
        deckBAudioProcessor.setEnvelopeReporter(
            summary -> Log.i(NativeMixAudioProcessor.QOE_TAG, summary)
        );
        eqController = new NativeEqController();
        deckAPlayer = buildPlayer(deckAAudioProcessor, 0);
        deckBPlayer = buildPlayer(deckBAudioProcessor, 1);
        configurePhysicalPlayer(deckAPlayer);
        configurePhysicalPlayer(deckBPlayer);
        deckA = new ExoPlayerNativePlaybackDeck(
            deckAPlayer,
            deckAAudioProcessor,
            USE_PCM_BUS ? pcmBusMixer : null,
            0
        );
        deckB = new ExoPlayerNativePlaybackDeck(
            deckBPlayer,
            deckBAudioProcessor,
            USE_PCM_BUS ? pcmBusMixer : null,
            1
        );
        player = new CrateMixPlayer(
            deckAPlayer,
            new CrateMixPlayer.CommandInterceptor() {
                @Override
                public boolean beforePlay() {
                    return requestPlaybackFocus();
                }

                @Override
                public void beforePause() {
                    cancelContinuationRequests();
                    cancelNativeTransition("media_session_pause");
                    if (!handlingInterruption) {
                        if (interruptionCoordinator != null) {
                            interruptionCoordinator.onUserPause();
                        }
                        abandonPlaybackFocus();
                    }
                }

                @Override
                public void beforeStop() {
                    cancelContinuationRequests();
                    cancelNativeTransition("media_session_stop");
                    if (interruptionCoordinator != null) {
                        interruptionCoordinator.onUserPause();
                    }
                    abandonPlaybackFocus();
                }

                @Override
                public void beforeSeek(
                    int mediaItemIndex,
                    long positionMs,
                    int seekCommand
                ) {
                    cancelNativeTransition("media_session_seek");
                }

                @Override
                public void beforeRepeatModeChange(int repeatMode) {
                    mainHandler.removeCallbacks(refillRetry);
                    mainHandler.removeCallbacks(planRetry);
                    refillPolicy.invalidateInFlight();
                    continuationPolicy.invalidateInFlight();
                    deckAPlayer.setRepeatMode(repeatMode);
                    deckBPlayer.setRepeatMode(repeatMode);
                    if (mixController != null) {
                        mixController.setRepeatOne(
                            repeatMode == Player.REPEAT_MODE_ONE
                        );
                    }
                    settleEndedPlayback();
                    syncNativeMixTicker();
                }

                @Override
                public boolean interceptSetMediaItems(
                    List<MediaItem> mediaItems,
                    int startIndex,
                    long startPositionMs
                ) {
                    return loadLibraryItems(mediaItems, startIndex, startPositionMs);
                }

                @Override
                public boolean interceptAddMediaItems(int index, List<MediaItem> mediaItems) {
                    return addLibraryItems(mediaItems);
                }
            }
        );
        mixController = new NativeMixController(
            deckA,
            deckB,
            new NativeMixController.Listener() {
                @Override
                public void onHandoff(
                    long executionId,
                    int newIndex,
                    NativePlaybackDeck activeDeck
                ) {
                    ExoPlayerNativePlaybackDeck promoted =
                        (ExoPlayerNativePlaybackDeck) activeDeck;
                    player.promote(promoted.player());
                    applyEqForCurrentTrack();
                    requestNotificationUpdate();
                }

                @Override
                public void onCompleted(long executionId, int finalIndex) {
                    if (activeTransitionPlan == null) return;
                    if (activeTransitionPlan.isBeatmatch()) {
                        Log.i(
                            NativeMixAudioProcessor.QOE_TAG,
                            "beatmatch completed ratio=" + activeTransitionPlan.incomingTempoRatio
                                + " phaseErrorMs=" + mixController.medianPhaseErrorMs()
                        );
                    }
                    pcmBusMixer.markCapture("completed");
                    startTempoRestore();
                    JSObject payload = transitionPayload(activeTransitionPlan, 1.0f);
                    payload.put("finalIndex", finalIndex);
                    clearNativeTransitionState();
                    emit("transitionEnded", payload);
                }

                @Override
                public void onCancelled(
                    long executionId,
                    String reason,
                    boolean afterHandoff
                ) {
                    pcmBusMixer.markCapture("cancelled " + reason);
                    startTempoRestore();
                    clearNativeTransitionState();
                    JSObject payload = basePayload();
                    payload.put("executionId", executionId);
                    payload.put("reason", reason);
                    payload.put("afterHandoff", afterHandoff);
                    emit("transitionCancelled", payload);
                }

                @Override
                public void onFailed(String reason) {
                    clearNativeTransitionState();
                    JSObject payload = basePayload();
                    payload.put("reason", reason);
                    payload.put("afterHandoff", false);
                    emit("transitionCancelled", payload);
                }
            }
        );
        watchDeckErrors(deckAPlayer, deckA);
        watchDeckErrors(deckBPlayer, deckB);
        interruptionCoordinator = new NativeInterruptionCoordinator(
            new NativeInterruptionCoordinator.Playback() {
                @Override
                public boolean isPlaying() {
                    return player != null && player.isPlaying();
                }

                @Override
                public void cancelTransition(String reason) {
                    cancelNativeTransition(reason);
                }

                @Override
                public void pause() {
                    pauseForInterruption();
                }

                @Override
                public void play() {
                    if (player != null) {
                        player.play();
                    }
                }

                @Override
                public void setDuckMultiplier(float multiplier) {
                    if (mixController != null) {
                        mixController.setDuckMultiplier(multiplier);
                    }
                }

                @Override
                public void checkpoint() {
                    persistCheckpoint();
                }
            }
        );
        audioManager = getSystemService(AudioManager.class);
        registerNoisyAudioReceiver();
        registerCaptureReceiver();
        player.addListener(new Player.Listener() {
            @Override
            public void onIsPlayingChanged(boolean isPlaying) {
                if (isPlaying) {
                    maybeRefillQueue();
                    maybeRequestContinuation();
                }
                emitPosition();
                syncPositionTicker();
                syncNativeMixTicker();
                persistCheckpoint();
                emitState("stateChanged");
                requestNotificationUpdate();
            }

            @Override
            public void onPlaybackStateChanged(int playbackState) {
                emitState("stateChanged");
                requestNotificationUpdate();
                syncNativeMixTicker();
                if (playbackState == Player.STATE_READY) {
                    applyEqForCurrentTrack();
                    if (networkRecovery.isArmed()) disarmNetworkRecovery();
                    // Retries a prefetch a lost network failed.
                    schedulePrefetch();
                }
                if (
                    playbackState == Player.STATE_BUFFERING ||
                    playbackState == Player.STATE_READY ||
                    playbackState == Player.STATE_ENDED ||
                    playbackState == Player.STATE_IDLE
                ) {
                    JSObject payload = basePayload();
                    payload.put("isBuffering", playbackState == Player.STATE_BUFFERING);
                    emit("bufferingChanged", payload);
                }
                if (playbackState == Player.STATE_ENDED) {
                    refillPolicy.onPlaybackEnded(SystemClock.elapsedRealtime());
                    maybeRefillQueue();
                    settleEndedPlayback();
                    mainHandler.removeCallbacks(endedPlaybackTimeout);
                    long waitMs = refillPolicy.remainingEndedWaitMs(SystemClock.elapsedRealtime());
                    if (waitMs > 0L && canContinuePlayback()) {
                        mainHandler.postDelayed(endedPlaybackTimeout, waitMs);
                    }
                    emit("queueEnded", basePayload());
                } else {
                    mainHandler.removeCallbacks(endedPlaybackTimeout);
                    refillPolicy.clearEndedDeadline();
                }
            }

            @Override
            public void onMediaItemTransition(@Nullable MediaItem mediaItem, int reason) {
                if (
                    mixController != null &&
                    !mixController.isTransitionActive()
                ) {
                    mixController.onActiveTrackChanged(
                        mediaItem == null ? "" : mediaItem.mediaId
                    );
                }
                resetPlayEventCheckpoint();
                applyEqForCurrentTrack();
                requestNotificationUpdate();
                emitPosition();
                persistCheckpoint();
                JSObject payload = basePayload();
                payload.put("index", player.getCurrentMediaItemIndex());
                payload.put("reason", transitionReason(reason));
                payload.put("trackId", mediaItem == null ? "" : mediaItem.mediaId);
                payload.put("positionMs", Math.max(0L, player.getCurrentPosition()));
                payload.put("durationMs", safeDuration(player.getDuration()));
                payload.put("isPlaying", player.isPlaying());
                emit("trackChanged", payload);
                maybeRequestContinuation();
                maybeRefillQueue();
                emitNearQueueEndIfNeeded();
                syncNativeMixTicker();
            }

            @Override
            public void onPositionDiscontinuity(
                Player.PositionInfo oldPosition,
                Player.PositionInfo newPosition,
                int reason
            ) {
                NativePlayReporting reporting = playReporting;
                if (reporting != null && reason == Player.DISCONTINUITY_REASON_SEEK) {
                    // The jump is not listening time.
                    reporting.markSeek(newPosition.positionMs);
                }
                if (
                    mixController != null &&
                    !mixController.isTransitionActive()
                ) {
                    mixController.updateQueue(
                        queueState.snapshot(),
                        currentMediaItemId()
                    );
                }
                resetPlayEventCheckpoint();
                if (resumeAuthorizationPending) {
                    ResumeAuthorizationIntent current = currentResumeAuthorizationIntent();
                    resumeAuthorizationIntent = new ResumeAuthorizationIntent(
                        newPosition.mediaItemIndex,
                        newPosition.positionMs,
                        current.playWhenReady,
                        queueState.size()
                    );
                    requestResumeAuthorization(resumeAuthorizationIntent);
                }
                emitPosition();
                persistCheckpoint();
                emitState("stateChanged");
                syncNativeMixTicker();
            }

            @Override
            public void onPlayerError(PlaybackException error) {
                if (
                    mixController != null &&
                    deckErrorRouter.onFacadeError(error, mixController.activeDeck())
                ) {
                    Log.w(TAG, "Deck error resolved by the active Smart Mix transition", error);
                    return;
                }
                JSObject payload = basePayload();
                NativeTrack currentTrack = getCurrentNativeTrack();
                Throwable rootCause = rootCause(error);
                Integer httpStatus = httpStatus(error);
                boolean networkRecoverable = NativeNetworkErrors.isConnectivityError(error);
                payload.put("code", error.errorCode);
                payload.put("networkRecoverable", networkRecoverable);
                payload.put("message", error.getMessage());
                payload.put("trackId", currentTrack == null ? "" : currentTrack.id);
                payload.put("index", player.getCurrentMediaItemIndex());
                payload.put("url", currentTrack == null ? "" : redactUrl(currentTrack.url));
                payload.put("cause", rootCause == null ? "" : rootCause.getClass().getName());
                payload.put("causeMessage", rootCause == null ? "" : valueOrDefault(rootCause.getMessage(), ""));
                if (httpStatus != null) {
                    payload.put("httpStatus", httpStatus);
                }
                Log.e(
                    TAG,
                    "Playback error"
                        + " code=" + error.errorCode
                        + " httpStatus=" + (httpStatus == null ? "n/a" : httpStatus)
                        + " track=" + (currentTrack == null ? "" : currentTrack.id)
                        + " url=" + (currentTrack == null ? "" : redactUrl(currentTrack.url)),
                    error
                );
                emit("error", payload);
                if (networkRecoverable) armNetworkRecovery();
            }
        });
        durableEventLog = new NativeDurableEventLog(
            new File(getFilesDir(), DURABLE_EVENTS_FILE),
            MAX_DURABLE_EVENTS
        );
        NativeEventSequence.advanceTo(durableEventLog.maxSequence());
        startPlayReporting();
        CastPlayReportingHost.addRemotePlaybackListener(castPlaybackListener);
        castPlaybackListener.onRemotePlaybackChanged(CastPlayReportingHost.isRemoteActive());
        checkpointStore = new PlaybackCheckpointStore(this);
        restoreCheckpoint();
        MediaSession.Callback sessionCallback = new MediaSession.Callback() {
            @Override
            public MediaSession.ConnectionResult onConnect(
                MediaSession session,
                MediaSession.ControllerInfo controller
            ) {
                return MediaSession.ConnectionResult.accept(
                    MediaSession.ConnectionResult.DEFAULT_SESSION_AND_LIBRARY_COMMANDS,
                    new Player.Commands.Builder()
                        .addAll(MediaSession.ConnectionResult.DEFAULT_PLAYER_COMMANDS)
                        .add(Player.COMMAND_PLAY_PAUSE)
                        .add(Player.COMMAND_PREPARE)
                        .add(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM)
                        .add(Player.COMMAND_SEEK_TO_PREVIOUS)
                        .add(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
                        .add(Player.COMMAND_SEEK_TO_NEXT)
                        .add(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                        .add(Player.COMMAND_GET_CURRENT_MEDIA_ITEM)
                        .add(Player.COMMAND_GET_TIMELINE)
                        .add(Player.COMMAND_GET_METADATA)
                        .build()
                );
            }

            @Override
            public int onPlayerCommandRequest(
                MediaSession session,
                MediaSession.ControllerInfo controller,
                int playerCommand
            ) {
                if (
                    resumeAuthorizationPending &&
                    isCommandBlockedDuringResumeAuthorization(playerCommand)
                ) {
                    // Only an explicit play/pause press means the user
                    // is asking for playback to start — a bare seek or
                    // an OS-triggered prepare shouldn't override the
                    // paused/playing state the checkpoint was actually
                    // saved with.
                    ResumeAuthorizationIntent intent = currentResumeAuthorizationIntent();
                    if (playerCommand == Player.COMMAND_PLAY_PAUSE) {
                        intent = intent.withPlayWhenReady(true);
                    } else if (
                        playerCommand == Player.COMMAND_SEEK_TO_NEXT ||
                        playerCommand == Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM
                    ) {
                        intent = intent.next();
                    } else if (
                        playerCommand == Player.COMMAND_SEEK_TO_PREVIOUS ||
                        playerCommand == Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM
                    ) {
                        intent = intent.previous();
                    }
                    requestResumeAuthorization(intent);
                    return SessionError.ERROR_SESSION_AUTHENTICATION_EXPIRED;
                }
                if (
                    resumeAuthorizationPending &&
                    isResumeAuthorizationCursorCommand(playerCommand)
                ) {
                    requestResumeAuthorization(currentResumeAuthorizationIntent());
                }
                if (isUserSkipCommand(playerCommand)) markUserSkip();
                return SessionResult.RESULT_SUCCESS;
            }
        };
        DeviceProfileStore profileStore = deviceProfileStore;
        libraryRepository = new DeviceLibraryRepository(
            profileStore,
            new DeviceApiClient(profileStore),
            this::isUnmeteredNetwork,
            SystemClock::elapsedRealtime
        );
        libraryCallback = new CrateLibraryCallback(
            sessionCallback,
            libraryRepository,
            libraryExecutor,
            ContextCompat.getMainExecutor(this),
            libraryHost(),
            new CrateLibraryCallback.Strings(
                getString(R.string.app_name),
                getString(R.string.crate_library_sign_in),
                getString(R.string.crate_library_unavailable),
                getString(R.string.crate_library_no_results),
                getString(R.string.crate_library_play_all),
                getString(R.string.crate_library_shuffle)
            ),
            CarArtwork.forContext(this)
        );
        MediaLibrarySession.Builder sessionBuilder = new MediaLibrarySession.Builder(
            this,
            player,
            libraryCallback
        )
            .setId("crate-native-playback")
            .setBitmapLoader(
                new CacheBitmapLoader(
                    new DataSourceBitmapLoader(
                        DataSourceBitmapLoader.DEFAULT_EXECUTOR_SERVICE.get(),
                        artworkDataSourceFactory
                    )
                )
            )
            .setMediaButtonPreferences(mediaButtonPreferences())
            .setShowPlayButtonIfPlaybackIsSuppressed(true);
        PendingIntent sessionActivity = buildSessionActivity();
        if (sessionActivity != null) {
            sessionBuilder.setSessionActivity(sessionActivity);
        }
        mediaSession = sessionBuilder.build();
        addSession(mediaSession);
        sessionRegistered = true;
        watchDeviceProfileForLibrary();
        if (resumeAuthorizationPending) {
            requestNotificationUpdate();
        }
        syncPositionTicker();
        syncNativeMixTicker();
    }

    // Next or a queue item from a controller (the car, the notification):
    // the transition it causes skips the current play (AA5).
    private boolean isUserSkipCommand(int playerCommand) {
        if (player == null) return false;
        if (
            playerCommand == Player.COMMAND_SEEK_TO_NEXT ||
            playerCommand == Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM
        ) {
            return player.hasNextMediaItem();
        }
        return playerCommand == Player.COMMAND_SEEK_TO_MEDIA_ITEM;
    }

    private void markUserSkip() {
        NativePlayReporting reporting = playReporting;
        if (reporting != null) reporting.markUserSkip();
    }

    static boolean isCommandBlockedDuringResumeAuthorization(int playerCommand) {
        return playerCommand == Player.COMMAND_PLAY_PAUSE ||
            playerCommand == Player.COMMAND_PREPARE;
    }

    static boolean isResumeAuthorizationCursorCommand(int playerCommand) {
        return playerCommand == Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM ||
            playerCommand == Player.COMMAND_SEEK_TO_DEFAULT_POSITION ||
            playerCommand == Player.COMMAND_SEEK_TO_MEDIA_ITEM ||
            playerCommand == Player.COMMAND_SEEK_TO_NEXT ||
            playerCommand == Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM ||
            playerCommand == Player.COMMAND_SEEK_TO_PREVIOUS ||
            playerCommand == Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM;
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(
            CHANNEL_ID,
            getString(R.string.crate_playback_channel_name),
            NotificationManager.IMPORTANCE_LOW
        );
        channel.setDescription("Crate playback controls");
        channel.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        channel.setShowBadge(false);
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) {
            manager.createNotificationChannel(channel);
        }
    }

    private void stopLegacyPlaybackService() {
        try {
            stopService(new Intent(this, CratePlaybackService.class));
        } catch (RuntimeException error) {
            Log.w(TAG, "Could not stop legacy playback service.", error);
        }
    }

    private void requestNotificationUpdate() {
        if (mediaSession == null || player == null) return;
        onUpdateNotification(
            mediaSession,
            NativeForegroundPolicy.shouldRunInForeground(
                player.getPlayWhenReady(),
                player.getPlaybackState()
            )
        );
    }

    @OptIn(markerClass = ExperimentalApi.class)
    private ExoPlayer buildPlayer(
        NativeMixAudioProcessor audioProcessor,
        int busChannel
    ) {
        DefaultRenderersFactory renderersFactory =
            new DefaultRenderersFactory(this) {
                @Override
                protected AudioSink buildAudioSink(
                    android.content.Context context,
                    boolean enableFloatOutput,
                    boolean enableAudioTrackPlaybackParams
                ) {
                    if (USE_PCM_BUS) {
                        return new DefaultAudioSink.Builder(context)
                            .setEnableFloatOutput(false)
                            .setEnableAudioTrackPlaybackParams(false)
                            .setAudioProcessors(
                                PcmBusAudioOutputProvider.busAudioProcessors(audioProcessor)
                            )
                            .setAudioOutputProvider(
                                new PcmBusAudioOutputProvider(
                                    pcmBusMixer,
                                    pcmBusMixer.channel(busChannel)
                                )
                            )
                            .build();
                    }
                    return new DefaultAudioSink.Builder(context)
                        .setEnableFloatOutput(enableFloatOutput)
                        .setEnableAudioTrackPlaybackParams(
                            enableAudioTrackPlaybackParams
                        )
                        .setAudioProcessors(
                            new AudioProcessor[] { audioProcessor }
                        )
                        .build();
                }
            }
                .setEnableDecoderFallback(true)
                .setEnableAudioTrackPlaybackParams(true);
        DefaultHttpDataSource.Factory artworkHttpDataSourceFactory =
            new DefaultHttpDataSource.Factory()
                .setAllowCrossProtocolRedirects(false)
                .setConnectTimeoutMs(10_000)
                .setReadTimeoutMs(30_000);
        artworkDataSourceFactory = new ResolvingDataSource.Factory(
            new DeviceTokenRejectionDataSource.Factory(
                new DefaultDataSource.Factory(this, artworkHttpDataSourceFactory),
                this::onDeviceTokenRejected
            ),
            this::authorizeArtwork
        );
        DefaultMediaSourceFactory mediaSourceFactory =
            new DefaultMediaSourceFactory(
                NativeStreamCache.readThrough(
                    streamCache,
                    authorizedStreamDataSourceFactory()
                )
            )
                .setLoadErrorHandlingPolicy(new ConnectivityTolerantLoadErrorPolicy());
        return new ExoPlayer.Builder(
            this,
            renderersFactory,
            mediaSourceFactory
        )
            .setLoadControl(
                new DefaultLoadControl.Builder()
                    .setBackBuffer(DECK_BACK_BUFFER_MS, true)
                    .build()
            )
            .experimentalSetDynamicSchedulingEnabled(USE_PCM_BUS)
            .build();
    }

    // Streams with the listener's authorization; the decks and the prefetcher
    // share it.
    private DataSource.Factory authorizedStreamDataSourceFactory() {
        DefaultHttpDataSource.Factory httpDataSourceFactory = new DefaultHttpDataSource.Factory()
            .setAllowCrossProtocolRedirects(false)
            .setConnectTimeoutMs(10_000)
            .setReadTimeoutMs(30_000);
        return new ResolvingDataSource.Factory(
            new DeviceTokenRejectionDataSource.Factory(
                new DefaultDataSource.Factory(this, httpDataSourceFactory),
                this::onDeviceTokenRejected
            ),
            this::authorizeStream
        );
    }

    private void watchDeckErrors(ExoPlayer physicalPlayer, NativePlaybackDeck deck) {
        physicalPlayer.addListener(new Player.Listener() {
            @Override
            public void onPlayerError(PlaybackException error) {
                deckErrorRouter.onPhysicalDeckError(
                    error,
                    deck,
                    activePhysicalPlayer() == physicalPlayer
                );
            }
        });
    }

    private void configurePhysicalPlayer(ExoPlayer physicalPlayer) {
        assignStableAudioSessionId(physicalPlayer);
        physicalPlayer.setWakeMode(C.WAKE_MODE_LOCAL);
        physicalPlayer.setAudioAttributes(
            new AudioAttributes.Builder()
                .setUsage(C.USAGE_MEDIA)
                .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
                .build(),
            false
        );
        physicalPlayer.setHandleAudioBecomingNoisy(false);
        physicalPlayer.addAnalyticsListener(new AnalyticsListener() {
            @Override
            public void onAudioSessionIdChanged(
                EventTime eventTime,
                int audioSessionId
            ) {
                if (activePhysicalPlayer() == physicalPlayer) {
                    applyEqForCurrentTrack();
                }
            }

            @Override
            public void onAudioUnderrun(
                EventTime eventTime,
                int bufferSize,
                long bufferSizeMs,
                long elapsedSinceLastFeedMs
            ) {
                Log.w(
                    NativeMixAudioProcessor.QOE_TAG,
                    "underrun active=" + (activePhysicalPlayer() == physicalPlayer)
                        + " bufferMs=" + bufferSizeMs
                        + " sinceLastFeedMs=" + elapsedSinceLastFeedMs
                );
            }
        });
    }

    private boolean requestPlaybackFocus() {
        if (audioFocusHeld) return true;
        if (audioManager == null) return true;
        try {
            int result;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                if (audioFocusRequest == null) {
                    audioFocusRequest = new AudioFocusRequest.Builder(
                        AudioManager.AUDIOFOCUS_GAIN
                    )
                        .setAudioAttributes(
                            new android.media.AudioAttributes.Builder()
                                .setUsage(
                                    android.media.AudioAttributes.USAGE_MEDIA
                                )
                                .setContentType(
                                    android.media.AudioAttributes
                                        .CONTENT_TYPE_MUSIC
                                )
                                .build()
                        )
                        .setOnAudioFocusChangeListener(
                            audioFocusChangeListener,
                            mainHandler
                        )
                        .setWillPauseWhenDucked(false)
                        .build();
                }
                result = audioManager.requestAudioFocus(audioFocusRequest);
            } else {
                result = requestLegacyAudioFocus();
            }
            audioFocusHeld =
                result == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
            return audioFocusHeld;
        } catch (RuntimeException error) {
            audioFocusHeld = false;
            Log.w(TAG, "Could not request shared playback audio focus", error);
            return false;
        }
    }

    @SuppressWarnings("deprecation")
    private int requestLegacyAudioFocus() {
        return audioManager.requestAudioFocus(
            audioFocusChangeListener,
            AudioManager.STREAM_MUSIC,
            AudioManager.AUDIOFOCUS_GAIN
        );
    }

    private void abandonPlaybackFocus() {
        if (!audioFocusHeld || audioManager == null) return;
        try {
            if (
                Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
                audioFocusRequest != null
            ) {
                audioManager.abandonAudioFocusRequest(audioFocusRequest);
            } else {
                abandonLegacyAudioFocus();
            }
        } catch (RuntimeException error) {
            Log.w(TAG, "Could not abandon shared playback audio focus", error);
        } finally {
            audioFocusHeld = false;
        }
    }

    @SuppressWarnings("deprecation")
    private void abandonLegacyAudioFocus() {
        audioManager.abandonAudioFocus(audioFocusChangeListener);
    }

    private void handleAudioFocusChange(int focusChange) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            mainHandler.post(() -> handleAudioFocusChange(focusChange));
            return;
        }
        if (interruptionCoordinator == null) return;
        NativeInterruptionCoordinator.FocusChange mapped;
        switch (focusChange) {
            case AudioManager.AUDIOFOCUS_GAIN:
                audioFocusHeld = true;
                mapped = NativeInterruptionCoordinator.FocusChange.GAIN;
                break;
            case AudioManager.AUDIOFOCUS_LOSS:
                audioFocusHeld = false;
                mapped = NativeInterruptionCoordinator.FocusChange.LOSS;
                break;
            case AudioManager.AUDIOFOCUS_LOSS_TRANSIENT:
                mapped =
                    NativeInterruptionCoordinator.FocusChange.TRANSIENT_LOSS;
                break;
            case AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK:
                mapped = NativeInterruptionCoordinator.FocusChange.DUCK;
                break;
            default:
                return;
        }
        interruptionCoordinator.onFocusChange(mapped);
    }

    private void pauseForInterruption() {
        if (player == null) return;
        handlingInterruption = true;
        try {
            player.pause();
        } finally {
            handlingInterruption = false;
        }
    }

    private void registerCaptureReceiver() {
        if (!BuildConfig.DEBUG || !USE_PCM_BUS || captureReceiverRegistered) return;
        IntentFilter filter = new IntentFilter(CAPTURE_START_ACTION);
        filter.addAction(CAPTURE_STOP_ACTION);
        filter.addAction(SEEK_TO_CUE_ACTION);
        ContextCompat.registerReceiver(
            this,
            captureReceiver,
            filter,
            ContextCompat.RECEIVER_EXPORTED
        );
        captureReceiverRegistered = true;
    }

    private void unregisterCaptureReceiver() {
        if (!captureReceiverRegistered) return;
        unregisterReceiver(captureReceiver);
        captureReceiverRegistered = false;
    }

    private void seekBeforeNextCue(long leadMs) {
        NativeTransitionPlan plan = pendingTransitionPlan();
        if (player == null || plan == null) {
            Log.i(NativeMixAudioProcessor.QOE_TAG, "bus seek skipped: no pending transition");
            return;
        }
        long cueMs = NativeMixTrigger.effectiveCueMs(plan, currentTrackDurationMs());
        long targetMs = Math.max(0L, cueMs - leadMs);
        player.seekTo(targetMs);
        Log.i(
            NativeMixAudioProcessor.QOE_TAG,
            "bus seek edge=" + plan.outgoingTrackId + ">" + plan.incomingTrackId
                + " mode=" + plan.mode + " cueMs=" + cueMs + " targetMs=" + targetMs
        );
    }

    private void handleCaptureIntent(Intent intent) {
        if (SEEK_TO_CUE_ACTION.equals(intent.getAction())) {
            seekBeforeNextCue(intent.getLongExtra("leadMs", 12_000L));
            return;
        }
        String name = intent.getStringExtra("name");
        String safeName = name == null || name.isEmpty()
            ? "capture-" + System.currentTimeMillis()
            : name.replaceAll("[^A-Za-z0-9._-]", "_");
        File directory = new File(getExternalFilesDir(null), "captures");
        try {
            if (CAPTURE_START_ACTION.equals(intent.getAction())) {
                if (!directory.isDirectory() && !directory.mkdirs()) {
                    throw new IOException("Cannot create " + directory);
                }
                File file = new File(directory, safeName + ".wav");
                pcmBusMixer.startCapture(file);
                Log.i(NativeMixAudioProcessor.QOE_TAG, "bus capture started " + file);
                return;
            }
            JSONObject summary = pcmBusMixer.stopCapture();
            if (summary == null) return;
            String file = summary.getString("file");
            File summaryFile = new File(directory, file.replaceAll("\\.wav$", "") + ".json");
            try (FileOutputStream output = new FileOutputStream(summaryFile)) {
                output.write(summary.toString(2).getBytes(StandardCharsets.UTF_8));
            }
            Log.i(NativeMixAudioProcessor.QOE_TAG, "bus capture stopped " + summary);
        } catch (IOException | JSONException error) {
            Log.w(NativeMixAudioProcessor.QOE_TAG, "bus capture failed", error);
        }
    }

    private void registerNoisyAudioReceiver() {
        if (noisyReceiverRegistered) return;
        IntentFilter filter = new IntentFilter(
            AudioManager.ACTION_AUDIO_BECOMING_NOISY
        );
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                registerReceiver(
                    noisyAudioReceiver,
                    filter,
                    Context.RECEIVER_NOT_EXPORTED
                );
            } else {
                registerReceiver(noisyAudioReceiver, filter);
            }
            noisyReceiverRegistered = true;
        } catch (RuntimeException error) {
            Log.w(TAG, "Could not register noisy audio receiver", error);
        }
    }

    private void unregisterNoisyAudioReceiver() {
        if (!noisyReceiverRegistered) return;
        try {
            unregisterReceiver(noisyAudioReceiver);
        } catch (IllegalArgumentException error) {
            Log.w(TAG, "Noisy audio receiver was already unregistered", error);
        } finally {
            noisyReceiverRegistered = false;
        }
    }

    private void assignStableAudioSessionId(ExoPlayer physicalPlayer) {
        try {
            AudioManager audioManager = getSystemService(AudioManager.class);
            if (audioManager == null) return;
            int audioSessionId = audioManager.generateAudioSessionId();
            if (audioSessionId > 0 && audioSessionId != C.AUDIO_SESSION_ID_UNSET) {
                physicalPlayer.setAudioSessionId(audioSessionId);
            }
        } catch (RuntimeException error) {
            Log.w(TAG, "Could not assign stable audio session id; using player-managed session", error);
        }
    }

    @Nullable
    private ExoPlayer activePhysicalPlayer() {
        if (player == null) return null;
        Player active = player.activePlayer();
        return active instanceof ExoPlayer ? (ExoPlayer) active : null;
    }

    private List<CommandButton> mediaButtonPreferences() {
        return Arrays.asList(
            new CommandButton.Builder(CommandButton.ICON_PREVIOUS)
                .setPlayerCommand(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
                .setDisplayName("Previous")
                .setSlots(CommandButton.SLOT_BACK)
                .build(),
            new CommandButton.Builder(CommandButton.ICON_PLAY)
                .setPlayerCommand(Player.COMMAND_PLAY_PAUSE)
                .setDisplayName("Play / pause")
                .setSlots(CommandButton.SLOT_CENTRAL)
                .build(),
            new CommandButton.Builder(CommandButton.ICON_NEXT)
                .setPlayerCommand(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                .setDisplayName("Next")
                .setSlots(CommandButton.SLOT_FORWARD)
                .build()
        );
    }

    private void refreshMediaSessionControls() {
        if (mediaSession == null) return;
        mediaSession.setMediaButtonPreferences(mediaButtonPreferences());
    }

    @Nullable
    private PendingIntent buildSessionActivity() {
        Intent launchIntent = getPackageManager().getLaunchIntentForPackage(getPackageName());
        if (launchIntent == null) return null;
        launchIntent.setPackage(getPackageName());
        return PendingIntent.getActivity(
            this,
            0,
            launchIntent,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
        );
    }

    // The player gave up on a stream because the network was gone (Wi-Fi to
    // mobile handover, a tunnel, Doze). Nothing in JS can retry while the
    // screen is off, so the service re-prepares the same item and position
    // once Android reports a network, or every interval, until playback is
    // ready again, the listener pauses or the window ends.
    private void armNetworkRecovery() {
        if (player == null || resumeAuthorizationPending) return;
        networkRecovery.arm(SystemClock.elapsedRealtime());
        registerNetworkRecoveryCallback();
        mainHandler.removeCallbacks(networkRecoveryAttempt);
        mainHandler.postDelayed(networkRecoveryAttempt, NETWORK_RECOVERY_INTERVAL_MS);
    }

    private void attemptNetworkRecovery() {
        mainHandler.removeCallbacks(networkRecoveryAttempt);
        if (player == null || !networkRecovery.isArmed()) return;
        long now = SystemClock.elapsedRealtime();
        if (
            networkRecovery.isExpired(now) ||
            resumeAuthorizationPending ||
            !player.getPlayWhenReady() ||
            player.getPlayerError() == null
        ) {
            disarmNetworkRecovery();
            return;
        }
        long waitMs = networkRecovery.delayUntilNextAttemptMs(now);
        if (waitMs > 0L) {
            mainHandler.postDelayed(networkRecoveryAttempt, waitMs);
            return;
        }
        networkRecovery.markAttempt(now);
        Log.i(TAG, "Re-preparing playback after a network failure");
        player.prepare();
    }

    // Controllers that mean a car drives playback: Android Auto (projection),
    // the Android Automotive media center and the car's Assistant.
    static final java.util.Set<String> CAR_CONTROLLERS = new java.util.HashSet<>(Arrays.asList(
        "com.google.android.projection.gearhead",
        "com.android.car.media",
        "com.google.android.carassistant"
    ));

    private void startPlayReporting() {
        DeviceProfileStore store = deviceProfileStore;
        if (store == null || playReporting != null) return;
        NativePlayReporting reporting = new NativePlayReporting(
            getFilesDir(),
            store,
            new DeviceApiClient(store),
            playReporterHost(),
            playEventExecutor,
            new NativePlayReporting.Scheduler() {
                @Override
                public void schedule(Runnable task, long delayMs) {
                    mainHandler.postDelayed(task, delayMs);
                }

                @Override
                public void cancel(Runnable task) {
                    mainHandler.removeCallbacks(task);
                }
            }
        );
        playReporting = reporting;
        reporting.start();
        ConnectivityManager connectivity = getSystemService(ConnectivityManager.class);
        if (connectivity == null) return;
        ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network network) {
                mainHandler.post(() -> {
                    NativePlayReporting current = playReporting;
                    if (current != null) current.onNetworkAvailable();
                });
            }
        };
        try {
            connectivity.registerDefaultNetworkCallback(callback);
            playReportingNetworkCallback = callback;
        } catch (RuntimeException error) {
            Log.w(TAG, "Play reporting network callback not registered", error);
        }
    }

    private void stopPlayReporting() {
        NativePlayReporting reporting = playReporting;
        playReporting = null;
        if (reporting != null) reporting.release();
        playEventExecutor.shutdown();
        ConnectivityManager.NetworkCallback callback = playReportingNetworkCallback;
        playReportingNetworkCallback = null;
        if (callback == null) return;
        ConnectivityManager connectivity = getSystemService(ConnectivityManager.class);
        if (connectivity == null) return;
        try {
            connectivity.unregisterNetworkCallback(callback);
        } catch (RuntimeException error) {
            Log.w(TAG, "Play reporting network callback not unregistered", error);
        }
    }

    private NativePlayReporter.Host playReporterHost() {
        return new NativePlayReporter.Host() {
            @Nullable
            @Override
            public NativeTrack trackAt(String revision, int index) {
                if (!revision.equals(queueState.revision())) return null;
                if (index < 0 || index >= queueState.size()) return null;
                return queueState.get(index);
            }

            @Override
            public int queueSize() {
                return queueState.size();
            }

            @Override
            public String repeatMode() {
                return player == null ? "off" : repeatModeName(player.getRepeatMode());
            }

            private boolean lastCarConnected = false;

            @Override
            public boolean carConnected() {
                MediaLibrarySession session = mediaSession;
                if (session == null) return false;
                // The session's controllers are read on its application thread.
                if (Looper.myLooper() != Looper.getMainLooper()) return lastCarConnected;
                boolean car = false;
                try {
                    for (MediaSession.ControllerInfo controller : session.getConnectedControllers()) {
                        if (CAR_CONTROLLERS.contains(controller.getPackageName())) {
                            car = true;
                            break;
                        }
                    }
                } catch (RuntimeException error) {
                    return lastCarConnected;
                }
                lastCarConnected = car;
                return car;
            }

            @Nullable
            @Override
            public String serverId() {
                return NativePlayReporting.serverIdOf(deviceProfileStore, System.currentTimeMillis());
            }

            @Override
            public long nowWallMs() {
                return System.currentTimeMillis();
            }
        };
    }

    private void registerNetworkRecoveryCallback() {
        if (networkRecoveryCallback != null) return;
        ConnectivityManager connectivity = getSystemService(ConnectivityManager.class);
        if (connectivity == null) return;
        ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network network) {
                mainHandler.post(networkRecoveryAttempt);
            }
        };
        try {
            connectivity.registerDefaultNetworkCallback(callback);
            networkRecoveryCallback = callback;
        } catch (RuntimeException error) {
            Log.w(TAG, "Network recovery callback not registered", error);
        }
    }

    private void disarmNetworkRecovery() {
        networkRecovery.disarm();
        mainHandler.removeCallbacks(networkRecoveryAttempt);
        ConnectivityManager.NetworkCallback callback = networkRecoveryCallback;
        networkRecoveryCallback = null;
        if (callback == null) return;
        ConnectivityManager connectivity = getSystemService(ConnectivityManager.class);
        if (connectivity == null) return;
        try {
            connectivity.unregisterNetworkCallback(callback);
        } catch (RuntimeException error) {
            Log.w(TAG, "Network recovery callback not unregistered", error);
        }
    }

    // Downloads the current track, the next one and, on an unmetered network,
    // one more into the stream cache, so a dropped connection does not stop
    // playback. A restored checkpoint has no stream URLs until JS re-supplies
    // the queue.
    private void schedulePrefetch() {
        if (streamPrefetcher == null || player == null) return;
        if (resumeAuthorizationPending) {
            streamPrefetcher.cancel();
            return;
        }
        List<String> urls = new ArrayList<>();
        for (NativeTrack track : queueState.snapshot()) {
            urls.add(track.url);
        }
        streamPrefetcher.prefetch(
            NativeStreamPrefetchPlan.select(
                urls,
                player.getCurrentMediaItemIndex(),
                isUnmeteredNetwork()
            )
        );
    }

    private boolean isUnmeteredNetwork() {
        ConnectivityManager connectivity = getSystemService(ConnectivityManager.class);
        // No active network also reports metered.
        return connectivity != null && !connectivity.isActiveNetworkMetered();
    }

    private void restoreCheckpoint() {
        if (checkpointStore == null || player == null) return;
        PlaybackCheckpointStore.Checkpoint checkpoint = checkpointStore.load();
        if (checkpoint == null || checkpoint.tracks.isEmpty()) return;

        List<NativeTrack> restoredTracks = new ArrayList<>();
        List<MediaItem> mediaItems = new ArrayList<>();
        for (PlaybackCheckpointStore.SafeTrack track : checkpoint.tracks) {
            NativeTrack restoredTrack = NativeTrack.fromCheckpoint(track);
            restoredTracks.add(restoredTrack);
            mediaItems.add(toCheckpointMediaItem(restoredTrack));
        }
        queueState.replace(checkpoint.revision, restoredTracks);
        int index = queueState.clampPlaybackIndex(checkpoint.index);
        player.setMediaItems(mediaItems, index, checkpoint.positionMs);
        player.setRepeatMode(toRepeatMode(checkpoint.repeat));
        restoredPlayWhenReady = checkpoint.playWhenReady;
        restoredLibraryRefill =
            checkpoint.deviceRefill && isNativeOwnedRevision(checkpoint.revision);
        resumeAuthorizationPending = true;
        resumeAuthorizationIntent = new ResumeAuthorizationIntent(
            index,
            checkpoint.positionMs,
            checkpoint.playWhenReady,
            mediaItems.size()
        );
    }

    @Nullable
    private NativeCastQueueSource.Snapshot castQueueSnapshot() {
        if (player == null) return null;
        return new NativeCastQueueSource.Snapshot(
            queueState.revision(),
            queueState.snapshot(),
            repeatModeName(player.getRepeatMode())
        );
    }

    private void persistCheckpoint() {
        if (checkpointStore == null || player == null) return;
        // Every queue, cursor and repeat change lands here.
        NativeCastQueueSource.notifyChanged();
        // Every queue or cursor change checkpoints, so the prefetch plan
        // follows the same moments.
        schedulePrefetch();
        if (queueState.isEmpty()) {
            checkpointStore.clear();
            return;
        }
        List<PlaybackCheckpointStore.SafeTrack> safeTracks = new ArrayList<>();
        for (NativeTrack track : queueState.snapshot()) {
            safeTracks.add(track.toSafeCheckpointTrack());
        }
        ResumeAuthorizationIntent pendingIntent = resumeAuthorizationPending
            ? currentResumeAuthorizationIntent()
            : null;
        checkpointStore.save(
            new PlaybackCheckpointStore.Checkpoint(
                queueState.revision(),
                safeTracks,
                pendingIntent == null
                    ? Math.max(0, player.getCurrentMediaItemIndex())
                    : pendingIntent.index,
                pendingIntent == null
                    ? Math.max(0L, player.getCurrentPosition())
                    : pendingIntent.positionMs,
                repeatModeName(player.getRepeatMode()),
                pendingIntent == null
                    ? player.getPlayWhenReady()
                    : pendingIntent.playWhenReady,
                isLibraryRefillActive() || (resumeAuthorizationPending && restoredLibraryRefill)
            )
        );
    }

    private ResumeAuthorizationIntent currentResumeAuthorizationIntent() {
        if (resumeAuthorizationIntent != null) return resumeAuthorizationIntent;
        return new ResumeAuthorizationIntent(
            player == null ? 0 : player.getCurrentMediaItemIndex(),
            player == null ? 0L : player.getCurrentPosition(),
            restoredPlayWhenReady,
            queueState.size()
        );
    }

    private void emitResumeAuthorizationRequired(ResumeAuthorizationIntent intent) {
        resumeAuthorizationIntent = intent;
        restoredPlayWhenReady = intent.playWhenReady;
        JSObject payload = basePayload();
        payload.put("index", intent.index);
        payload.put("positionMs", intent.positionMs);
        payload.put("playWhenReady", intent.playWhenReady);
        emit("resumeAuthorizationRequired", payload);
    }

    private void openAppForAuthorization() {
        Intent launchIntent = getPackageManager().getLaunchIntentForPackage(getPackageName());
        if (launchIntent == null) return;
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        try {
            startActivity(launchIntent);
        } catch (RuntimeException error) {
            Log.w(TAG, "Could not open Crate to renew playback authorization.", error);
        }
    }

    // A restored checkpoint needs fresh stream URLs before it can play. A
    // queue JS loaded asks JS (resumeAuthorizationRequired, opening the app);
    // a queue native started itself (a car, AA1) is rebuilt through the
    // device API instead, since JS never knew it.
    private void requestResumeAuthorization(ResumeAuthorizationIntent intent) {
        if (isNativeOwnedQueue()) {
            resumeAuthorizationIntent = intent;
            restoredPlayWhenReady = intent.playWhenReady;
            if (resumeNativeOwnedQueue(intent)) return;
        }
        emitResumeAuthorizationRequired(intent);
        openAppForAuthorization();
    }

    static boolean isNativeOwnedRevision(@Nullable String revision) {
        return revision != null && revision.startsWith(NATIVE_REVISION_PREFIX);
    }

    private boolean isNativeOwnedQueue() {
        return isNativeOwnedRevision(queueState.revision());
    }

    // The device API request that rebuilds the current queue around index:
    // its tracks' entity uids (at most the queue endpoint's limit, from a
    // window that keeps index), starting at index. Null without a device
    // profile or when the track at index has no entity uid.
    @Nullable
    DeviceLibraryRepository.QueueRequest nativeResumeRequest(int index) {
        DeviceLibraryRepository repository = libraryRepository;
        if (repository == null || !repository.hasProfile()) return null;
        return resumeRequestFor(queueState.snapshot(), index);
    }

    @Nullable
    static DeviceLibraryRepository.QueueRequest resumeRequestFor(List<NativeTrack> tracks, int index) {
        if (tracks == null || index < 0 || index >= tracks.size()) return null;
        String startUid = tracks.get(index).entityUid;
        if (startUid.isEmpty()) return null;
        int limit = DeviceLibraryRepository.QUEUE_LIMIT;
        int from = Math.max(0, Math.min(index, tracks.size() - limit));
        int to = Math.min(tracks.size(), from + limit);
        List<String> itemIds = new ArrayList<>();
        for (int position = from; position < to; position++) {
            String uid = tracks.get(position).entityUid;
            if (!uid.isEmpty()) itemIds.add("track:" + uid);
        }
        return DeviceLibraryRepository.QueueRequest.forItems(itemIds, "track:" + startUid);
    }

    private boolean resumeNativeOwnedQueue(ResumeAuthorizationIntent intent) {
        DeviceLibraryRepository repository = libraryRepository;
        DeviceLibraryRepository.QueueRequest request = nativeResumeRequest(intent.index);
        if (repository == null || request == null) return false;
        if (nativeResumeInFlight) return true;
        nativeResumeInFlight = true;
        String revision = queueState.revision();
        try {
            libraryExecutor.execute(() -> {
                DeviceLibraryRepository.Queue queue = repository.queue(request);
                mainHandler.post(() -> {
                    nativeResumeInFlight = false;
                    if (
                        player == null ||
                        !resumeAuthorizationPending ||
                        !revision.equals(queueState.revision())
                    ) {
                        return;
                    }
                    if (!queue.isPlayable()) {
                        Log.w(TAG, "Native queue not resumed: " + queue.status);
                        return;
                    }
                    ResumeAuthorizationIntent current = currentResumeAuthorizationIntent();
                    // The rebuild sends explicit tracks, which leaves the
                    // device's radio descriptor on the server in place.
                    boolean refill = restoredLibraryRefill || isLibraryRefillActive();
                    restoredLibraryRefill = false;
                    startLibraryQueue(
                        queue.tracks,
                        queue.startIndex,
                        current.positionMs,
                        current.playWhenReady,
                        refill
                    );
                });
            });
        } catch (RuntimeException error) {
            nativeResumeInFlight = false;
            return false;
        }
        return true;
    }

    // Loads tracks the device API resolved as a new native-owned queue
    // (revision native:<uuid>). Every event and the checkpoint carry that
    // revision, so JS treats this queue as someone else's: its events are
    // stale to a WebView that loaded another queue, and on a cold start
    // use-restore-on-mount leaves a native-owned queue playing instead of
    // pushing its persisted one; a WebView that opens adopts it (getQueue).
    //
    // Native drives these queues' continuation itself, foreground or not:
    // Smart Mix plans for every one, and the refill of radios and mixes
    // (refill) through POST /api/playback/continuation with the device token,
    // whose row the device queue endpoint recorded the descriptor on.
    void startLibraryQueue(
        List<NativeTrack> tracks,
        int startIndex,
        long positionMs,
        boolean autoplay,
        boolean refill
    ) {
        if (player == null || tracks == null || tracks.isEmpty()) return;
        String revision = NATIVE_REVISION_PREFIX + UUID.randomUUID();
        Log.i(
            TAG,
            "Starting a library queue revision=" + revision
                + " size=" + tracks.size() + " refill=" + refill
        );
        setQueue(
            revision,
            tracks,
            Math.max(0, startIndex),
            Math.max(0L, positionMs),
            autoplay,
            repeatModeName(player.getRepeatMode()),
            crossfadeMs,
            mixController == null ? 1.0f : mixController.outputVolume(),
            null
        );
        if (!revision.equals(queueState.revision())) return;
        libraryContinuation = new LibraryContinuation(revision, refill);
        persistCheckpoint();
        scheduleContinuationRetry(refillPolicy, refillRetry);
        scheduleContinuationRetry(continuationPolicy, planRetry);
        maybeRequestContinuation();
        maybeRefillQueue();
    }

    // The continuation of a native-owned queue: which revision, and whether
    // it is a radio or mix that refills.
    static final class LibraryContinuation {
        final String revision;
        final boolean refill;

        LibraryContinuation(String revision, boolean refill) {
            this.revision = revision;
            this.refill = refill;
        }
    }

    private boolean isLibraryContinuationActive() {
        LibraryContinuation library = libraryContinuation;
        return library != null && library.revision.equals(queueState.revision());
    }

    private boolean isLibraryRefillActive() {
        LibraryContinuation library = libraryContinuation;
        return isLibraryContinuationActive() && library != null && library.refill;
    }

    // The configuration continuation requests use: the device token for a
    // native-owned queue (fresh from the profile, so a re-minted token is
    // picked up), else what JS configured. Null without either.
    @Nullable
    NativeContinuationClient.Config activeContinuationConfig() {
        LibraryContinuation library = libraryContinuation;
        if (library == null || !library.revision.equals(queueState.revision())) {
            return continuationConfig;
        }
        DeviceProfileStore store = deviceProfileStore;
        DeviceProfileStore.Profile profile = store == null ? null : store.current();
        long now = System.currentTimeMillis();
        if (profile == null || profile.isExpired(now)) return null;
        return NativeContinuationClient.Config.forDevice(
            profile.serverUrl,
            profile.deviceToken,
            profile.expiresAtMs,
            library.refill,
            DeviceLibraryRepository.resolveDelivery(profile.deliveryPolicy, isUnmeteredNetwork()),
            continuationModes
        );
    }

    // JS plans and refills the queues it loaded while the app is in the
    // foreground; a native-owned queue is native's in both states, since JS
    // (even after adopting it) has no continuation of its own for it.
    boolean continuationDeferredToJs() {
        return appInForeground && !isLibraryContinuationActive();
    }

    // The session's setMediaItems from a media browser: items the library
    // callback resolved load as a native-owned queue; anything else reaches
    // the active deck as before.
    private boolean loadLibraryItems(
        List<MediaItem> mediaItems,
        int startIndex,
        long startPositionMs
    ) {
        CrateLibraryCallback callback = libraryCallback;
        CrateLibraryCallback.Resolution resolution =
            callback == null ? null : callback.takeResolution(mediaItems);
        if (resolution == null) return false;
        if (resolution.resumeInPlace) {
            // The live queue resumes on the play that follows; a restored
            // checkpoint goes through the resume authorization gate there.
            return true;
        }
        startLibraryQueue(
            resolution.tracks,
            startIndex == C.INDEX_UNSET ? 0 : startIndex,
            startPositionMs == C.TIME_UNSET ? 0L : startPositionMs,
            true,
            resolution.refills()
        );
        return true;
    }

    // addMediaItems from a media browser: starts the queue when there is
    // none and appends to a native-owned one. A queue JS loaded is left
    // alone (JS would not know the new tracks).
    private boolean addLibraryItems(List<MediaItem> mediaItems) {
        CrateLibraryCallback callback = libraryCallback;
        CrateLibraryCallback.Resolution resolution =
            callback == null ? null : callback.takeResolution(mediaItems);
        if (resolution == null) return false;
        if (resolution.tracks.isEmpty()) return true;
        if (queueState.isEmpty()) {
            startLibraryQueue(resolution.tracks, 0, 0L, false, resolution.refills());
        } else if (isNativeOwnedQueue() && !resumeAuthorizationPending) {
            appendTracks(queueState.revision(), resolution.tracks);
        } else {
            Log.i(TAG, "Ignoring tracks added to a queue JS owns");
        }
        return true;
    }

    // A MEDIA_PLAY_FROM_SEARCH intent (Assistant on the phone, forwarded by
    // MainActivity): resolved like a car's voice request and started as a
    // native-owned queue, which the opening WebView then adopts.
    public void playFromSearch(@Nullable String query, @Nullable Bundle extras) {
        CrateLibraryCallback callback = libraryCallback;
        if (callback == null || player == null) return;
        try {
            libraryExecutor.execute(() -> {
                CrateLibraryCallback.Resolution resolution;
                try {
                    resolution = callback.voiceResolution(query == null ? "" : query, extras);
                } catch (RuntimeException failure) {
                    Log.w(TAG, "Voice search not played: " + failure.getMessage());
                    return;
                }
                mainHandler.post(() -> startLibraryQueue(
                    resolution.tracks,
                    0,
                    0L,
                    true,
                    resolution.refills()
                ));
            });
        } catch (RuntimeException error) {
            Log.w(TAG, "Voice search not scheduled.", error);
        }
    }

    private CrateLibraryCallback.Host libraryHost() {
        return new CrateLibraryCallback.Host() {
            @Override
            @Nullable
            public NativeTrack currentTrack() {
                if (player == null || queueState.isEmpty()) return null;
                int index = resumeAuthorizationPending
                    ? currentResumeAuthorizationIntent().index
                    : player.getCurrentMediaItemIndex();
                return queueState.get(queueState.clampPlaybackIndex(index));
            }

            @Override
            @Nullable
            public DeviceLibraryRepository.QueueRequest resumeRequest() {
                if (!resumeAuthorizationPending) return null;
                return nativeResumeRequest(currentResumeAuthorizationIntent().index);
            }

            @Override
            public long resumePositionMs() {
                if (resumeAuthorizationPending) return currentResumeAuthorizationIntent().positionMs;
                return player == null ? 0L : Math.max(0L, player.getCurrentPosition());
            }
        };
    }

    // Sign-in, server switch or sign-out on the phone: drop cached pages and
    // tell subscribed browsers (the car) to reload the root.
    private void watchDeviceProfileForLibrary() {
        DeviceProfileStore store = deviceProfileStore;
        if (store == null) return;
        DeviceProfileStore.Listener listener = (profile, reason) -> mainHandler.post(() -> {
            DeviceLibraryRepository repository = libraryRepository;
            if (repository != null) repository.invalidate();
            if (mediaSession != null) {
                mediaSession.notifyChildrenChanged(
                    CrateLibraryCallback.ROOT_ID,
                    Integer.MAX_VALUE,
                    null
                );
            }
        });
        libraryProfileListener = listener;
        store.addListener(listener);
    }

    @Override
    public IBinder onBind(Intent intent) {
        String action = intent == null ? null : intent.getAction();
        if (
            MediaLibraryService.SERVICE_INTERFACE.equals(action) ||
            MediaSessionService.SERVICE_INTERFACE.equals(action) ||
            "android.media.browse.MediaBrowserService".equals(action)
        ) {
            return super.onBind(intent);
        }
        return binder;
    }

    @Override
    @Nullable
    public MediaLibrarySession onGetSession(MediaSession.ControllerInfo controllerInfo) {
        return mediaSession;
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        if (player == null) {
            stopSelf();
            return;
        }
        if (!player.getPlayWhenReady() || player.getMediaItemCount() == 0 || player.getPlaybackState() == Player.STATE_ENDED) {
            stopSelf();
        }
    }

    @Override
    public void onDestroy() {
        CastPlayReportingHost.removeRemotePlaybackListener(castPlaybackListener);
        stopPlayReporting();
        NativeCastQueueSource.detach(castQueueProvider);
        disarmNetworkRecovery();
        DeviceProfileStore.Listener profileListener = libraryProfileListener;
        if (profileListener != null && deviceProfileStore != null) {
            deviceProfileStore.removeListener(profileListener);
        }
        libraryProfileListener = null;
        libraryExecutor.shutdownNow();
        if (streamPrefetcher != null) {
            streamPrefetcher.release();
            streamPrefetcher = null;
        }
        cancelContinuationRequests();
        continuationConfig = null;
        continuationExecutor.shutdownNow();
        pcmBusMixer.release();
        stopPositionTicker();
        stopNativeMixTicker();
        unregisterNoisyAudioReceiver();
        unregisterCaptureReceiver();
        abandonPlaybackFocus();
        cancelNativeTransition("service_destroyed");
        if (mediaSession != null) {
            if (sessionRegistered) {
                removeSession(mediaSession);
                sessionRegistered = false;
            }
            mediaSession.release();
            mediaSession = null;
        }
        Player facadePlayer = player == null
            ? null
            : player.activePlayer();
        if (player != null) {
            player.release();
            player = null;
        }
        if (eqController != null) {
            eqController.releaseAll();
            eqController = null;
        }
        if (deckAPlayer != null && deckAPlayer != facadePlayer) {
            deckAPlayer.release();
        }
        if (deckBPlayer != null && deckBPlayer != facadePlayer) {
            deckBPlayer.release();
        }
        deckAPlayer = null;
        deckBPlayer = null;
        deckA = null;
        deckB = null;
        mixController = null;
        deckAAudioProcessor = null;
        deckBAudioProcessor = null;
        super.onDestroy();
    }

    public void setEventSink(@Nullable NativePlaybackTelemetry.EventSink sink) {
        telemetry.setEventSink(sink);
        // JS cannot re-supply a queue native started (car, AA1): it resumes
        // through the device API on the next play instead.
        if (sink != null && resumeAuthorizationPending && !isNativeOwnedQueue()) {
            emitResumeAuthorizationRequired(currentResumeAuthorizationIntent());
        }
        syncPositionTicker();
        syncNativeMixTicker();
    }

    public JSArray drainEvents() {
        return telemetry.drain();
    }

    public JSArray getDurableEvents() {
        JSArray events = new JSArray();
        if (durableEventLog == null) return events;
        JSONArray pending = durableEventLog.pendingEvents();
        for (int index = 0; index < pending.length(); index++) {
            JSONObject event = pending.optJSONObject(index);
            if (event != null) events.put(event);
        }
        return events;
    }

    public void acknowledgeDurableEvents(long sequence) {
        if (durableEventLog != null) durableEventLog.acknowledge(sequence);
    }

    public JSObject getSnapshot() {
        JSObject payload = basePayload();
        payload.put("isPlaying", player != null && player.isPlaying());
        payload.put(
            "playbackState",
            playbackStateName(
                player == null ? Player.STATE_IDLE : player.getPlaybackState(),
                player != null && player.isPlaying()
            )
        );
        payload.put("index", player == null ? -1 : player.getCurrentMediaItemIndex());
        payload.put("positionMs", player == null ? 0L : Math.max(0L, player.getCurrentPosition()));
        payload.put("durationMs", player == null ? 0L : safeDuration(player.getDuration()));
        payload.put("queueSize", queueState.size());
        payload.put("crossfadeMs", crossfadeMs);
        payload.put("eqEnabled", eqEnabled);
        NativeMixState mixState = captureMixState();
        payload.put("mixState", mixState == null ? JSONObject.NULL : mixState.toJson());
        return payload;
    }

    // The current queue with its tracks' metadata, for a WebView adopting a
    // queue native started itself (AA4). Tracks are listed only for those
    // native-owned queues: JS knows its own, and the list carries no stream
    // URLs or authorization. A restored checkpoint reports the cursor it will
    // resume at.
    public JSObject getQueue() {
        JSObject payload = getSnapshot();
        JSArray tracks = new JSArray();
        if (player != null && isNativeOwnedQueue()) {
            int index = resumeAuthorizationPending
                ? currentResumeAuthorizationIntent().index
                : player.getCurrentMediaItemIndex();
            payload.put("index", queueState.clampPlaybackIndex(index));
            if (resumeAuthorizationPending) {
                payload.put("positionMs", currentResumeAuthorizationIntent().positionMs);
            }
            for (NativeTrack track : queueState.snapshot()) {
                JSObject entry = new JSObject();
                entry.put("id", track.id);
                entry.put("entityUid", track.entityUid);
                entry.put("title", track.title);
                entry.put("artist", track.artist);
                entry.put("album", track.album);
                entry.put("artwork", track.artwork);
                entry.put("durationMs", track.durationMs);
                tracks.put(entry);
            }
            if (queueState.revision().equals(appendedLogRevision)) {
                payload.put("appendedSequence", appendSequence);
            }
        }
        payload.put("tracks", tracks);
        return payload;
    }

    public void setQueue(
        String revision,
        List<NativeTrack> tracks,
        int startIndex,
        long positionMs,
        boolean autoplay,
        String repeat,
        int crossfadeMs,
        float volume,
        @Nullable List<JSONObject> transitionPlanPayloads
    ) {
        if (player == null) return;
        // Physical deck callbacks may publish immediately: retire the old execution first.
        cancelContinuationRequests();
        continuationConfig = null;
        libraryContinuation = null;
        restoredLibraryRefill = false;
        refillSessionId = "";
        refillBatchIndex = 0;
        cancelNativeTransition("queue_replaced");
        resumeAuthorizationPending = false;
        resumeAuthorizationIntent = null;
        disarmNetworkRecovery();
        this.crossfadeMs = Math.max(0, crossfadeMs);
        resetPlayEventCheckpoint();

        List<MediaItem> mediaItems = new ArrayList<>();
        List<NativeTrack> playableTracks = new ArrayList<>();
        int filteredStartIndex = 0;
        List<NativeTrack> inputTracks = tracks == null ? Collections.emptyList() : tracks;
        applyQueueAuthorization(inputTracks);
        for (int index = 0; index < inputTracks.size(); index++) {
            NativeTrack track = inputTracks.get(index);
            if (track.url.isEmpty()) continue;
            if (index < startIndex) {
                filteredStartIndex++;
            }
            playableTracks.add(track);
            mediaItems.add(toMediaItem(track));
        }

        queueState.replace(
            revision,
            playableTracks,
            resolveTransitionPlans(playableTracks, transitionPlanPayloads)
        );
        int safeIndex = queueState.clampPlaybackIndex(filteredStartIndex);
        int standbyIndex = mediaItems.isEmpty()
            ? 0
            : Math.min(safeIndex + 1, mediaItems.size() - 1);
        deckA.replaceQueue(
            playableTracks,
            mediaItems,
            safeIndex,
            Math.max(0L, positionMs)
        );
        deckB.replaceQueue(
            playableTracks,
            mediaItems,
            standbyIndex,
            0L
        );
        int repeatMode = toRepeatMode(repeat);
        deckAPlayer.setRepeatMode(repeatMode);
        deckBPlayer.setRepeatMode(repeatMode);
        mixController.setOutputVolume(clampVolume(volume));
        mixController.setRepeatOne(repeatMode == Player.REPEAT_MODE_ONE);
        mixController.setEnabled(this.crossfadeMs > 0);
        boolean allowedAutoplay =
            autoplay && requestPlaybackFocus();
        mixController.setQueue(
            playableTracks,
            safeIndex,
            Math.max(0L, positionMs),
            allowedAutoplay
        );
        Log.i(
            TAG,
            "Loading native queue"
                + " revision=" + queueState.revision()
                + " size=" + mediaItems.size()
                + " index=" + safeIndex
                + " autoplay=" + autoplay
                + " firstUrl="
                + (
                    queueState.isEmpty()
                        ? ""
                        : redactUrl(queueState.get(safeIndex).url)
                )
        );
        applyEqForCurrentTrack();
        refreshMediaSessionControls();
        emitState("stateChanged");
        persistCheckpoint();
        emitPosition();
        syncPositionTicker();
        syncNativeMixTicker();
    }

    public void setContinuationConfig(
        @Nullable NativeContinuationClient.Config config
    ) {
        if (config != null) continuationModes = config;
        if (isLibraryContinuationActive()) {
            // JS configures the queues it loaded; this one native started
            // (even if JS adopted it since) and continues with the device
            // token. JS's token would refill it from another descriptor.
            Log.i(TAG, "Keeping the device continuation of a native-owned queue");
            return;
        }
        boolean changed = continuationConfig == null || config == null
            ? continuationConfig != config
            : !continuationConfig.token.equals(config.token)
                || !continuationConfig.sessionId.equals(config.sessionId)
                || config.authoritativeCursor;
        if (changed) {
            cancelContinuationRequests();
        } else {
            mainHandler.removeCallbacks(refillRetry);
            mainHandler.removeCallbacks(planRetry);
            refillPolicy.invalidateInFlight();
            continuationPolicy.invalidateInFlight();
        }
        if (config != null) {
            refillBatchIndex = config.nextBatchIndex(refillSessionId, refillBatchIndex);
            refillSessionId = config.sessionId;
        }
        continuationConfig = config;
        settleEndedPlayback();
        if (player != null && player.getPlaybackState() == Player.STATE_ENDED && canContinuePlayback()) {
            refillPolicy.onPlaybackEnded(SystemClock.elapsedRealtime());
            mainHandler.removeCallbacks(endedPlaybackTimeout);
            mainHandler.postDelayed(
                endedPlaybackTimeout,
                refillPolicy.remainingEndedWaitMs(SystemClock.elapsedRealtime())
            );
        }
        scheduleContinuationRetry(refillPolicy, refillRetry);
        scheduleContinuationRetry(continuationPolicy, planRetry);
        maybeRequestContinuation();
        maybeRefillQueue();
    }

    public void setAppInForeground(boolean foreground) {
        appInForeground = foreground;
        mainHandler.removeCallbacks(refillRetry);
        mainHandler.removeCallbacks(planRetry);
        refillPolicy.invalidateInFlight();
        continuationPolicy.invalidateInFlight();
        if (!continuationDeferredToJs()) {
            scheduleContinuationRetry(refillPolicy, refillRetry);
            scheduleContinuationRetry(continuationPolicy, planRetry);
            maybeRequestContinuation();
            maybeRefillQueue();
        }
    }

    private void cancelContinuationRequests() {
        mainHandler.removeCallbacks(refillRetry);
        mainHandler.removeCallbacks(planRetry);
        mainHandler.removeCallbacks(endedPlaybackTimeout);
        refillPolicy.reset();
        continuationPolicy.reset();
    }

    private boolean canContinuePlayback() {
        NativeContinuationClient.Config config = activeContinuationConfig();
        return player != null && player.getPlayWhenReady()
            && player.getRepeatMode() == Player.REPEAT_MODE_OFF
            && !refillPolicy.isTerminal()
            && !refillPolicy.endedDeadlineExpired(SystemClock.elapsedRealtime())
            && config != null && config.refill
            && config.isUsable(System.currentTimeMillis());
    }

    private void settleEndedPlayback() {
        if (player == null || player.getPlaybackState() != Player.STATE_ENDED) return;
        if (canContinuePlayback() && !refillPolicy.endedDeadlineExpired(SystemClock.elapsedRealtime())) return;
        mainHandler.removeCallbacks(endedPlaybackTimeout);
        mainHandler.removeCallbacks(refillRetry);
        mainHandler.removeCallbacks(planRetry);
        refillPolicy.invalidateInFlight();
        continuationPolicy.invalidateInFlight();
        abandonPlaybackFocus();
        if (refillPolicy.endedDeadlineExpired(SystemClock.elapsedRealtime())) stopSelf();
    }

    private void scheduleContinuationRetry(NativeContinuationPolicy policy, Runnable retry) {
        mainHandler.removeCallbacks(retry);
        long delayMs = policy.retryDelayMs(SystemClock.elapsedRealtime());
        if (delayMs >= 0L && !continuationDeferredToJs() && player != null && player.getPlayWhenReady()) {
            mainHandler.postDelayed(retry, delayMs);
        }
    }

    // A refused device token (revoked, or a server older than AA4 that only
    // continues with JS's continuation token) stops that kind of request for
    // the native-owned queue; JS has nothing to renew there.
    private void onLibraryContinuationRefused(NativeContinuationPolicy policy, Runnable retry) {
        mainHandler.removeCallbacks(retry);
        policy.onUnauthorized();
        settleEndedPlayback();
    }

    private void invalidateContinuationAuthorization() {
        cancelContinuationRequests();
        continuationConfig = null;
        refillPolicy.onUnauthorized();
        continuationPolicy.onUnauthorized();
        settleEndedPlayback();
        emit("continuationAuthorizationRequired", basePayload());
    }

    private void maybeRefillQueue() {
        NativeContinuationClient.Config config = activeContinuationConfig();
        if (config != null && config.refill && !config.isUsable(System.currentTimeMillis())) {
            invalidateContinuationAuthorization();
            return;
        }
        if (!canContinuePlayback()) return;
        boolean configured =
            config != null && config.refill && config.isUsable(System.currentTimeMillis());
        if (
            !refillPolicy.nextRefill(
                continuationDeferredToJs(),
                configured,
                player.getCurrentMediaItemIndex(),
                queueState.size(),
                SystemClock.elapsedRealtime()
            )
        ) {
            return;
        }
        String revision = queueState.revision();
        List<NativeTrack> queue = queueState.snapshot();
        long generation = refillPolicy.generation();
        int batchIndex = refillBatchIndex;
        int activeIndex = Math.max(0, player.getCurrentMediaItemIndex());
        continuationExecutor.execute(() -> {
            NativeContinuationClient.Continuation result = continuationClient.fetchContinuation(
                config, queue.subList(Math.min(activeIndex, queue.size()), queue.size()),
                REFILL_BATCH, batchIndex
            );
            mainHandler.post(() -> applyRefill(revision, generation, batchIndex, result));
        });
    }

    private void applyRefill(
        String revision,
        long generation,
        int batchIndex,
        NativeContinuationClient.Continuation result
    ) {
        settleEndedPlayback();
        if (!revision.equals(queueState.revision()) || !refillPolicy.acceptsResult(generation)) return;
        if (result.outcome == NativeContinuationClient.Outcome.UNAUTHORIZED) {
            if (isLibraryContinuationActive()) {
                onLibraryContinuationRefused(refillPolicy, refillRetry);
            } else {
                invalidateContinuationAuthorization();
            }
            Log.i(NativeMixAudioProcessor.QOE_TAG, "continuation refill unauthorized");
            return;
        }
        if (result.outcome == NativeContinuationClient.Outcome.FAILED) {
            refillPolicy.onFailure(SystemClock.elapsedRealtime());
            scheduleContinuationRetry(refillPolicy, refillRetry);
            Log.i(NativeMixAudioProcessor.QOE_TAG, "continuation refill failed");
            return;
        }
        refillBatchIndex = result.batchIndex >= 0 || "retryable_empty".equals(result.status)
            ? result.batchIndex + 1 : batchIndex + 1;
        if (result.tracks.isEmpty()) {
            if (result.exhausted) {
                refillPolicy.onExhausted();
                settleEndedPlayback();
            } else {
                refillPolicy.onFailure(SystemClock.elapsedRealtime());
                scheduleContinuationRetry(refillPolicy, refillRetry);
            }
            Log.i(
                NativeMixAudioProcessor.QOE_TAG,
                "continuation refill empty exhausted=" + result.exhausted
            );
            return;
        }
        refillPolicy.onSuccess();
        int before = queueState.size();
        boolean ended = player != null && player.getPlaybackState() == Player.STATE_ENDED;
        boolean resume = ended && canContinuePlayback();
        appendTracks(revision, result.tracks);
        if (queueState.size() == before) return;
        recordAppended(revision, result);
        queueState.mergeTransitionPlans(
            revision,
            resolveTransitionPlans(queueState.snapshot(), result.plans)
        );
        if (resume && player != null) {
            player.seekTo(before, 0L);
            player.prepare();
            player.play();
        }
        publishMixState();
        Log.i(
            NativeMixAudioProcessor.QOE_TAG,
            "continuation appended=" + result.tracks.size()
                + " sequence=" + appendSequence
                + " plans=" + result.plans.size()
        );
    }

    private void recordAppended(
        String revision,
        NativeContinuationClient.Continuation result
    ) {
        if (!revision.equals(appendedLogRevision)) {
            appendedLog.clear();
            appendedLogRevision = revision;
        }
        for (int index = 0; index < result.tracks.size(); index++) {
            NativeTrack track = result.tracks.get(index);
            JSObject entry = new JSObject();
            entry.put("sequence", ++appendSequence);
            entry.put("id", track.id);
            entry.put("entityUid", track.entityUid);
            entry.put("durationMs", track.durationMs);
            try {
                entry.put("source", new JSObject(result.sources.get(index)));
            } catch (JSONException error) {
                entry.put("source", new JSObject());
            }
            appendedLog.add(entry);
        }
        while (appendedLog.size() > MAX_APPENDED_LOG) {
            appendedLog.remove(0);
        }
    }

    public JSObject getAppendedTracks(String revision, long afterSequence) {
        JSArray tracks = new JSArray();
        if (revision != null && revision.equals(appendedLogRevision)) {
            for (JSObject entry : appendedLog) {
                if (entry.optLong("sequence", 0L) > afterSequence) {
                    tracks.put(entry);
                }
            }
        }
        JSObject result = new JSObject();
        result.put("revision", revision != null && revision.equals(queueState.revision())
            ? revision : appendedLogRevision);
        result.put("tracks", tracks);
        if (revision != null && revision.equals(queueState.revision()) && !refillSessionId.isEmpty()) {
            result.put("continuationSessionId", refillSessionId);
            result.put("continuationBatchIndex", refillBatchIndex);
        }
        return result;
    }

    private void maybeRequestContinuation() {
        NativeContinuationClient.Config config = activeContinuationConfig();
        if (player == null || !player.getPlayWhenReady()) return;
        int currentIndex = player.getCurrentMediaItemIndex();
        boolean configured =
            config != null && config.isUsable(System.currentTimeMillis());
        int plannedAhead = queueState.serverPlannedEdgesAhead(currentIndex);
        NativeContinuationPolicy.Window window = continuationPolicy.nextRequest(
            continuationDeferredToJs(),
            configured,
            crossfadeMs > 0,
            currentIndex,
            queueState.size(),
            plannedAhead,
            SystemClock.elapsedRealtime()
        );
        if (window == null) {
            Log.i(
                NativeMixAudioProcessor.QOE_TAG,
                "continuation idle foreground=" + appInForeground
                    + " configured=" + configured
                    + " mix=" + (crossfadeMs > 0)
                    + " index=" + currentIndex
                    + " size=" + queueState.size()
                    + " plannedAhead=" + plannedAhead
            );
            return;
        }
        String revision = queueState.revision();
        List<NativeTrack> tracks = queueState.snapshot();
        long generation = continuationPolicy.generation();
        continuationExecutor.execute(() -> {
            NativeContinuationClient.Result result = continuationClient.fetchPlans(
                config,
                tracks,
                window.fromIndex,
                window.edgeCount
            );
            mainHandler.post(() -> applyContinuationResult(revision, generation, tracks, result));
        });
    }

    private void applyContinuationResult(
        String revision,
        long generation,
        List<NativeTrack> tracks,
        NativeContinuationClient.Result result
    ) {
        if (!revision.equals(queueState.revision()) || !continuationPolicy.acceptsResult(generation)) return;
        if (result.outcome == NativeContinuationClient.Outcome.UNAUTHORIZED) {
            if (isLibraryContinuationActive()) {
                onLibraryContinuationRefused(continuationPolicy, planRetry);
            } else {
                invalidateContinuationAuthorization();
            }
            Log.i(NativeMixAudioProcessor.QOE_TAG, "continuation unauthorized");
            return;
        }
        if (result.outcome == NativeContinuationClient.Outcome.FAILED) {
            continuationPolicy.onFailure(SystemClock.elapsedRealtime());
            scheduleContinuationRetry(continuationPolicy, planRetry);
            Log.i(NativeMixAudioProcessor.QOE_TAG, "continuation failed");
            return;
        }
        continuationPolicy.onSuccess();
        boolean merged = queueState.mergeTransitionPlans(
            revision,
            resolveTransitionPlans(tracks, result.plans)
        );
        publishMixState();
        Log.i(
            NativeMixAudioProcessor.QOE_TAG,
            "continuation planned=" + result.plans.size() + " merged=" + merged
        );
    }

    public boolean setTransitionPlans(
        String revision,
        @Nullable List<JSONObject> transitionPlanPayloads
    ) {
        boolean accepted = queueState.replaceTransitionPlans(
            revision,
            resolveTransitionPlans(queueState.snapshot(), transitionPlanPayloads)
        );
        publishMixState();
        return accepted;
    }

    private void applyQueueAuthorization(List<NativeTrack> tracks) {
        streamAuthorizationByOrigin = streamAuthorizationByOrigin(tracks);
        artworkAuthorizationByOrigin = artworkAuthorizationByOrigin(tracks);
    }

    private List<NativeTransitionPlan> resolveTransitionPlans(
        List<NativeTrack> playableTracks,
        @Nullable List<JSONObject> transitionPlanPayloads
    ) {
        if (
            playableTracks == null ||
            playableTracks.isEmpty() ||
            transitionPlanPayloads == null ||
            transitionPlanPayloads.isEmpty()
        ) {
            return Collections.emptyList();
        }

        List<NativeTransitionPlan> resolvedPlans = new ArrayList<>();
        for (JSONObject payload : transitionPlanPayloads) {
            if (payload == null) continue;
            String outgoingTrackId = payload.optString("outgoingTrackId", "");
            String incomingTrackId = payload.optString("incomingTrackId", "");
            int outgoingIndex = indexOfTrack(playableTracks, outgoingTrackId);
            if (
                outgoingIndex < 0 ||
                outgoingIndex + 1 >= playableTracks.size() ||
                !incomingTrackId.equals(
                    playableTracks.get(outgoingIndex + 1).id
                )
            ) {
                Log.w(TAG, "Ignoring Smart Mix plan for a non-adjacent queue edge");
                continue;
            }

            NativeTrack outgoing = playableTracks.get(outgoingIndex);
            NativeTrack incoming = playableTracks.get(outgoingIndex + 1);
            try {
                resolvedPlans.add(
                    NativeTransitionPlan.fromJson(
                        payload,
                        outgoing.id,
                        incoming.id,
                        crossfadeMs
                    )
                );
            } catch (IllegalArgumentException error) {
                Log.w(TAG, "Ignoring invalid Smart Mix transition plan", error);
            }
        }
        return resolvedPlans;
    }

    private static int indexOfTrack(
        List<NativeTrack> tracks,
        String trackId
    ) {
        if (trackId == null || trackId.isEmpty()) return -1;
        for (int index = 0; index < tracks.size(); index++) {
            if (trackId.equals(tracks.get(index).id)) return index;
        }
        return -1;
    }

    static Map<String, String> streamAuthorizationByOrigin(List<NativeTrack> tracks) {
        return authorizationByOrigin(tracks, false);
    }

    static Map<String, String> artworkAuthorizationByOrigin(List<NativeTrack> tracks) {
        return authorizationByOrigin(tracks, true);
    }

    private static Map<String, String> authorizationByOrigin(
        List<NativeTrack> tracks,
        boolean artwork
    ) {
        Map<String, String> authorizationByOrigin = new HashMap<>();
        if (tracks == null) return Collections.emptyMap();
        for (NativeTrack track : tracks) {
            if (track == null) continue;
            String url = artwork ? track.artwork : track.url;
            String authorization = artwork
                ? track.artworkAuthorization
                : track.authorization;
            String origin = trustedOrigin(url);
            if (!authorization.isEmpty() && !origin.isEmpty()) {
                authorizationByOrigin.put(origin, authorization);
            }
        }
        return Collections.unmodifiableMap(authorizationByOrigin);
    }

    private static String trustedOrigin(String url) {
        return NativeTrustedOrigin.of(url, BuildConfig.DEBUG);
    }

    private static final long BEATMATCH_LOG_INTERVAL_MS = 500L;
    private long lastBeatmatchLogElapsedMs;
    private static final long TEMPO_RESTORE_MS = 4_000L;
    private static final long TEMPO_RESTORE_STEP_MS = 500L;
    @Nullable
    private Runnable tempoRestoreTicker;

    private void startTempoRestore() {
        float fromSpeed = mixController.pendingTempoRestoreSpeed();
        if (fromSpeed == 1.0f) return;
        mixController.clearPendingTempoRestore();
        NativePlaybackDeck deck = mixController.activeDeck();
        long startedAtMs = SystemClock.elapsedRealtime();
        if (tempoRestoreTicker != null) mainHandler.removeCallbacks(tempoRestoreTicker);
        tempoRestoreTicker = new Runnable() {
            @Override
            public void run() {
                float progress = Math.min(
                    1.0f,
                    (SystemClock.elapsedRealtime() - startedAtMs) / (float) TEMPO_RESTORE_MS
                );
                deck.setSpeed(fromSpeed + (1.0f - fromSpeed) * progress);
                if (progress < 1.0f) {
                    mainHandler.postDelayed(this, TEMPO_RESTORE_STEP_MS);
                }
            }
        };
        mainHandler.post(tempoRestoreTicker);
    }

    // A stream or artwork request made with the device token was refused
    // (401/403): the token was revoked while the session may live on. Clear
    // the profile if it still holds that token; the store tells JS
    // (CrateDevicePlugin profileChanged, reason "unauthorized"), which drops
    // its mirror, so new tracks carry the session bearer, and mints again.
    // authorizeStream reads the store per request, so the retry uses
    // whichever credential is current.
    private void onDeviceTokenRejected(String deviceToken) {
        DeviceProfileStore store = deviceProfileStore;
        if (
            store != null &&
            store.clearIfToken(deviceToken, DeviceProfileStore.ClearReason.UNAUTHORIZED)
        ) {
            Log.w(TAG, "Device token refused for a stream; cleared the device profile");
        }
    }

    // The native device token for url when the device profile belongs to its
    // origin (D7), or null.
    @Nullable
    private String deviceTokenFor(String url, long nowWallMs) {
        DeviceProfileStore store = deviceProfileStore;
        return store == null ? null : store.tokenFor(url, nowWallMs);
    }

    private DataSpec authorizeStream(DataSpec dataSpec) {
        String origin = trustedOrigin(dataSpec.uri.toString());
        NativeContinuationClient.Config config = continuationConfig;
        long nowWallMs = System.currentTimeMillis();
        String continuationToken =
            config != null &&
            config.isUsable(nowWallMs) &&
            !origin.isEmpty() &&
            origin.equals(trustedOrigin(config.apiBase))
                ? config.token
                : null;
        String url = dataSpec.uri.toString();
        String authorization = NativeStreamAuthorization.chooseStream(
            NativeTrustedOrigin.path(url),
            deviceTokenFor(url, nowWallMs),
            streamAuthorizationByOrigin.get(origin),
            continuationToken,
            nowWallMs
        );
        if (authorization == null || authorization.isEmpty()) return dataSpec;
        return dataSpec.withAdditionalHeaders(
            Collections.singletonMap("Authorization", authorization)
        );
    }

    private DataSpec authorizeArtwork(DataSpec dataSpec) {
        String url = dataSpec.uri.toString();
        String authorization = NativeStreamAuthorization.chooseArtwork(
            NativeTrustedOrigin.path(url),
            deviceTokenFor(url, System.currentTimeMillis()),
            artworkAuthorizationByOrigin.get(trustedOrigin(url))
        );
        if (authorization == null || authorization.isEmpty()) return dataSpec;
        return dataSpec.withAdditionalHeaders(
            Collections.singletonMap("Authorization", authorization)
        );
    }

    public void appendTracks(String revision, List<NativeTrack> tracks) {
        if (player == null || tracks == null || tracks.isEmpty()) return;
        List<NativeTrack> playableTracks = new ArrayList<>();
        for (NativeTrack track : tracks) {
            if (track.url.isEmpty()) continue;
            playableTracks.add(track);
        }
        if (!queueState.append(revision, playableTracks)) return;
        applyQueueAuthorization(queueState.snapshot());
        List<MediaItem> mediaItems = new ArrayList<>();
        for (NativeTrack track : playableTracks) {
            mediaItems.add(toMediaItem(track));
        }
        deckA.append(playableTracks, mediaItems);
        deckB.append(playableTracks, mediaItems);
        mixController.updateQueue(
            queueState.snapshot(),
            currentMediaItemId()
        );
        persistCheckpoint();
        refreshMediaSessionControls();
        emitState("stateChanged");
    }

    public void insertTrack(String revision, int index, NativeTrack track) {
        if (player == null || track == null || track.url.isEmpty()) return;
        int safeIndex = queueState.insert(revision, index, track);
        if (safeIndex < 0) return;
        applyQueueAuthorization(queueState.snapshot());
        MediaItem mediaItem = toMediaItem(track);
        deckA.insert(safeIndex, track, mediaItem);
        deckB.insert(safeIndex, track, mediaItem);
        mixController.updateQueue(
            queueState.snapshot(),
            currentMediaItemId()
        );
        persistCheckpoint();
        refreshMediaSessionControls();
        emitState("stateChanged");
    }

    public void removeTrack(String revision, int index) {
        if (player == null || !queueState.remove(revision, index)) return;
        applyQueueAuthorization(queueState.snapshot());
        deckA.remove(index);
        deckB.remove(index);
        mixController.updateQueue(
            queueState.snapshot(),
            currentMediaItemId()
        );
        persistCheckpoint();
        refreshMediaSessionControls();
        emitState("stateChanged");
    }

    public void reorderTrack(String revision, int fromIndex, int toIndex) {
        if (player == null || !queueState.reorder(revision, fromIndex, toIndex)) {
            return;
        }
        deckA.move(fromIndex, toIndex);
        deckB.move(fromIndex, toIndex);
        mixController.updateQueue(
            queueState.snapshot(),
            currentMediaItemId()
        );
        persistCheckpoint();
        refreshMediaSessionControls();
        emitState("stateChanged");
    }

    public void play() {
        if (
            blockIfResumeAuthorizationPending(
                currentResumeAuthorizationIntent().withPlayWhenReady(true)
            )
        ) return;
        if (player != null) {
            player.play();
            syncPositionTicker();
            syncNativeMixTicker();
        }
    }

    public void pause() {
        cancelContinuationRequests();
        restoredPlayWhenReady = false;
        if (resumeAuthorizationPending) {
            resumeAuthorizationIntent = currentResumeAuthorizationIntent()
                .withPlayWhenReady(false);
        }
        if (player != null) {
            cancelNativeTransition("pause");
            player.pause();
            emitPosition();
            syncPositionTicker();
            syncNativeMixTicker();
        }
    }

    public void stopPlayback() {
        cancelContinuationRequests();
        disarmNetworkRecovery();
        restoredPlayWhenReady = false;
        if (resumeAuthorizationPending) {
            resumeAuthorizationIntent = currentResumeAuthorizationIntent()
                .withPlayWhenReady(false);
        }
        if (player != null) {
            cancelNativeTransition("stop");
            player.stop();
            abandonPlaybackFocus();
            persistCheckpoint();
            syncNativeMixTicker();
        }
    }

    public void seekTo(long positionMs) {
        if (
            blockIfResumeAuthorizationPending(
                currentResumeAuthorizationIntent().seekTo(positionMs)
            )
        ) return;
        if (player != null) {
            cancelNativeTransition("seek");
            player.seekTo(Math.max(0L, positionMs));
            emitPosition();
            syncNativeMixTicker();
        }
    }

    // jumpTo/next/previous are called directly by the JS-facing plugin,
    // bypassing the MediaSession onPlayerCommandRequest gate above (that
    // one only covers lock-screen/hardware-button controllers) — without
    // this, JS could still skip across a restored queue of fake
    // placeholder URIs before re-supplying the real ones.
    private boolean blockIfResumeAuthorizationPending(ResumeAuthorizationIntent intent) {
        if (!resumeAuthorizationPending) return false;
        requestResumeAuthorization(intent);
        return true;
    }

    public void jumpTo(int index, boolean autoplay) {
        if (
            blockIfResumeAuthorizationPending(
                currentResumeAuthorizationIntent().jumpTo(index, autoplay)
            )
        ) return;
        if (player == null || index < 0 || index >= player.getMediaItemCount()) return;
        if (index != player.getCurrentMediaItemIndex()) markUserSkip();
        cancelNativeTransition("jump");
        player.seekToDefaultPosition(index);
        mixController.updateQueue(queueState.snapshot(), currentMediaItemId());
        if (autoplay) player.play();
        syncNativeMixTicker();
    }

    public void next() {
        if (
            blockIfResumeAuthorizationPending(currentResumeAuthorizationIntent().next())
        ) return;
        if (player != null && player.hasNextMediaItem()) {
            markUserSkip();
            cancelNativeTransition("next");
            player.seekToNextMediaItem();
            mixController.updateQueue(queueState.snapshot(), currentMediaItemId());
            syncNativeMixTicker();
        }
    }

    public void previous() {
        if (
            blockIfResumeAuthorizationPending(currentResumeAuthorizationIntent().previous())
        ) return;
        if (player != null && player.hasPreviousMediaItem()) {
            cancelNativeTransition("previous");
            player.seekToPreviousMediaItem();
            mixController.updateQueue(queueState.snapshot(), currentMediaItemId());
            syncNativeMixTicker();
        }
    }

    public void setRepeat(String repeat) {
        mainHandler.removeCallbacks(refillRetry);
        mainHandler.removeCallbacks(planRetry);
        refillPolicy.invalidateInFlight();
        continuationPolicy.invalidateInFlight();
        if (player != null) {
            int repeatMode = toRepeatMode(repeat);
            deckAPlayer.setRepeatMode(repeatMode);
            deckBPlayer.setRepeatMode(repeatMode);
            mixController.setRepeatOne(
                repeatMode == Player.REPEAT_MODE_ONE
            );
            settleEndedPlayback();
            persistCheckpoint();
            syncNativeMixTicker();
        }
    }

    public void setCrossfadeMs(int crossfadeMs) {
        this.crossfadeMs = Math.max(0, crossfadeMs);
        if (mixController != null) {
            mixController.setEnabled(this.crossfadeMs > 0);
        }
        JSObject payload = basePayload();
        payload.put("crossfadeMs", this.crossfadeMs);
        emit("crossfadeChanged", payload);
        syncNativeMixTicker();
    }

    public void setAppVolume(float volume) {
        if (mixController != null) {
            mixController.setOutputVolume(clampVolume(volume));
        }
    }

    public void setPlaybackRate(float rate) {
        float safeRate = clampPlaybackRate(rate);
        if (deckAPlayer != null) deckAPlayer.setPlaybackSpeed(safeRate);
        if (deckBPlayer != null) deckBPlayer.setPlaybackSpeed(safeRate);
    }

    public void setEq(boolean enabled, float[] gains, int rampMs) {
        eqEnabled = enabled;
        eqRampMs = Math.max(0, rampMs);
        currentEqGains = gains == null ? new float[10] : gains;
        applyEqForCurrentTrack();
    }

    private void syncPositionTicker() {
        long delayMs = NativePositionTickerPolicy.nextDelayMs(
            player != null && player.isPlaying(),
            player != null && player.getMediaItemCount() > 0,
            telemetry.hasEventSink()
        );
        mainHandler.removeCallbacks(positionTicker);
        positionTickerStarted = delayMs > 0L;
        if (positionTickerStarted) {
            mainHandler.postDelayed(positionTicker, delayMs);
        }
    }

    private void stopPositionTicker() {
        if (!positionTickerStarted) return;
        positionTickerStarted = false;
        mainHandler.removeCallbacks(positionTicker);
    }

    private void syncNativeMixTicker() {
        publishMixState();
        mainHandler.removeCallbacks(nativeMixTicker);
        nativeMixTickerStarted = false;
        if (
            player == null ||
            mixController == null ||
            (
                !mixController.isTransitionActive() &&
                (
                    crossfadeMs <= 0 ||
                    !player.isPlaying() ||
                    player.getMediaItemCount() == 0 ||
                    !hasMixableAdjacentTrack()
                )
            )
        ) {
            if (player != null && mixController != null) {
                logMixDiagnostic(
                    "ticker idle crossfadeMs=" + crossfadeMs
                        + " playing=" + player.isPlaying()
                        + " items=" + player.getMediaItemCount()
                        + " mixableNext=" + hasMixableAdjacentTrack()
                );
            }
            return;
        }

        long delayMs = activeTransitionPlan == null
            ? evaluatePendingMix().nextCheckDelayMs
            : 20L;
        nativeMixTickerStarted = true;
        mainHandler.postDelayed(nativeMixTicker, delayMs);
    }

    private void stopNativeMixTicker() {
        nativeMixTickerStarted = false;
        mainHandler.removeCallbacks(nativeMixTicker);
    }

    private void evaluateNativeMix() {
        if (player == null || mixController == null) return;
        long nowElapsedMs = SystemClock.elapsedRealtime();
        if (activeTransitionPlan != null) {
            float phaseErrorMs = mixController.measurePhase();
            if (
                mixController.isBeatmatching() &&
                nowElapsedMs - lastBeatmatchLogElapsedMs >= BEATMATCH_LOG_INTERVAL_MS
            ) {
                lastBeatmatchLogElapsedMs = nowElapsedMs;
                Log.i(
                    NativeMixAudioProcessor.QOE_TAG,
                    "beatmatch phase progress=" + mixController.transitionProgress()
                        + " errorMs=" + phaseErrorMs
                        + " speed=" + mixController.beatmatchSpeed()
                );
            }
            float progress = mixController.transitionProgress();
            if (
                progress >= 1.0f ||
                nowElapsedMs - lastTransitionProgressEventElapsedMs >=
                    MIX_PROGRESS_EVENT_INTERVAL_MS
            ) {
                emitNativeTransitionProgress(progress);
                lastTransitionProgressEventElapsedMs = nowElapsedMs;
            }
            mixController.observeProgress(
                mixController.executionId(),
                progress,
                nowElapsedMs
            );
            return;
        }

        int outgoingIndex = player.getCurrentMediaItemIndex();
        NativeTransitionPlan plan = pendingTransitionPlan();
        if (plan == null) return;
        if (mixController.isPrerolling()) {
            mixController.scheduleHeldStart();
            float phaseErrorMs = mixController.measurePhase();
            if (nowElapsedMs - lastBeatmatchLogElapsedMs >= BEATMATCH_LOG_INTERVAL_MS) {
                lastBeatmatchLogElapsedMs = nowElapsedMs;
                Log.i(
                    NativeMixAudioProcessor.QOE_TAG,
                    "beatmatch preroll phase " + mixController.phaseDebug()
                        + " errorMs=" + phaseErrorMs
                );
            }
        }
        maybeBeginPreroll(plan);
        NativeMixTrigger.Decision decision = evaluatePendingMix(plan);
        logMixDiagnostic(
            "decision edge=" + plan.outgoingTrackId + ">" + plan.incomingTrackId
                + " action=" + decision.action
                + " mode=" + plan.mode
                + " cueMs=" + plan.outgoingCueMs
                + " durationMs=" + plan.durationMs
                + " outgoingDurationMs=" + currentTrackDurationMs()
                + " standbyReady=" + mixController.isStandbyReadyAt(
                    readinessCueMs(plan),
                    NativeMixTrigger.STANDBY_BUFFER_MARGIN_MS
                )
        );
        if (decision.action == NativeMixTrigger.Action.FALL_BACK) {
            fallenBackEdge = edgeKey(plan);
            logMixDiagnostic("fell back edge=" + edgeKey(plan));
            return;
        }
        if (decision.action != NativeMixTrigger.Action.START) return;
        ExoPlayer outgoingPlayer = activePhysicalPlayer();
        if (outgoingPlayer == null) return;
        NativeTransitionPlan boundedPlan = plan.withTiming(
            Math.max(0L, player.getCurrentPosition()),
            readinessCueMs(plan),
            decision.durationMs
        );

        transitionOutgoingDeck = outgoingPlayer == deckA.player() ? deckA : deckB;
        transitionOutgoingIndex = outgoingIndex;
        transitionStartedWallMs = System.currentTimeMillis();
        lastTransitionProgressEventElapsedMs = nowElapsedMs;
        activeTransitionPlan = boundedPlan;
        transitionOutgoingDeck.setPauseAtEndOfTrack(true);
        if (!mixController.beginTransition(boundedPlan)) {
            logMixDiagnostic("begin rejected edge=" + edgeKey(boundedPlan));
            clearNativeTransitionState();
            return;
        }
        if (boundedPlan.isBeatmatch()) {
            Log.i(
                NativeMixAudioProcessor.QOE_TAG,
                "beatmatch start " + mixController.phaseDebug()
                    + " engaged=" + mixController.isBeatmatching()
                    + " phaseErrorMs=" + mixController.lastPhaseErrorMs()
                    + " ratio=" + boundedPlan.incomingTempoRatio
                    + " bassHandoff=" + boundedPlan.bassHandoff
            );
        }
        pcmBusMixer.markCapture(
            "start " + edgeKey(boundedPlan)
                + " mode=" + boundedPlan.mode
                + " engaged=" + mixController.isBeatmatching()
                + " bass=" + boundedPlan.bassHandoff
        );
        publishMixState();
        emit("transitionStarted", transitionPayload(boundedPlan, 0.0f));
    }

    private long readinessCueMs(NativeTransitionPlan plan) {
        return mixController.isPrerolling()
            ? plan.startIncomingCueMs()
            : plan.prepareIncomingCueMs();
    }

    private void maybeBeginPreroll(NativeTransitionPlan plan) {
        if (!plan.isBeatmatch() || mixController.isPrerolling() || !player.isPlaying()) {
            return;
        }
        long cueMs = NativeMixTrigger.effectiveCueMs(plan, currentTrackDurationMs());
        long positionMs = Math.max(0L, player.getCurrentPosition());
        long startsAtMs = cueMs - NativeMixController.PREROLL_MS;
        if (positionMs < startsAtMs || positionMs >= cueMs - NativeMixTrigger.START_SAFETY_LEAD_MS) {
            return;
        }
        if (mixController.beginPreroll(plan)) {
            Log.i(
                NativeMixAudioProcessor.QOE_TAG,
                "beatmatch preroll " + mixController.phaseDebug()
                    + " prepareCue=" + plan.prepareIncomingCueMs()
                    + " effectiveCue=" + cueMs
            );
        }
    }

    private NativeMixTrigger.Decision evaluatePendingMix() {
        return evaluatePendingMix(pendingTransitionPlan());
    }

    private NativeMixTrigger.Decision evaluatePendingMix(
        @Nullable NativeTransitionPlan plan
    ) {
        if (plan != null) {
            mixController.prepareStandbyAt(
                readinessCueMs(plan),
                SystemClock.elapsedRealtime()
            );
        }
        return NativeMixTrigger.evaluate(
            player.isPlaying(),
            Math.max(0L, player.getCurrentPosition()),
            currentTrackDurationMs(),
            plan,
            plan != null &&
                mixController.isStandbyReadyAt(
                    readinessCueMs(plan),
                    NativeMixTrigger.STANDBY_BUFFER_MARGIN_MS
                )
        );
    }

    @Nullable
    private NativeTransitionPlan pendingTransitionPlan() {
        int outgoingIndex = player.getCurrentMediaItemIndex();
        NativeTrack outgoing = queueState.get(outgoingIndex);
        NativeTrack incoming = queueState.get(outgoingIndex + 1);
        if (outgoing == null || incoming == null) return null;
        NativeTransitionPlan plan = queueState.transitionPlanFor(
            outgoing.id,
            incoming.id
        );
        if (plan == null) {
            plan = NativeTransitionPlan.safeFallback(
                outgoing.id,
                incoming.id,
                crossfadeMs,
                "missing_plan"
            );
        }
        return fallenBackEdge.equals(edgeKey(plan))
            ? null
            : plan.withPrerollRoom(currentTrackDurationMs());
    }

    private void logMixDiagnostic(String message) {
        if (message.equals(lastMixDiagnostic)) return;
        lastMixDiagnostic = message;
        Log.i(NativeMixAudioProcessor.QOE_TAG, message);
    }

    private String edgeKey(NativeTransitionPlan plan) {
        return queueState.revision() + ":" + plan.outgoingTrackId + ">" + plan.incomingTrackId;
    }

    private boolean hasMixableAdjacentTrack() {
        if (player == null) return false;
        int outgoingIndex = player.getCurrentMediaItemIndex();
        NativeTrack outgoing = queueState.get(outgoingIndex);
        NativeTrack incoming = queueState.get(outgoingIndex + 1);
        if (outgoing == null || incoming == null) {
            return false;
        }
        boolean sameAlbum =
            !outgoing.album.isEmpty() &&
            outgoing.album.equals(incoming.album) &&
            outgoing.artist.equals(incoming.artist);
        return !sameAlbum;
    }

    private void cancelNativeTransition(String reason) {
        if (mixController == null) {
            clearNativeTransitionState();
            return;
        }
        if (mixController.isTransitionActive()) {
            mixController.cancel(reason);
            return;
        }
        mixController.cancelPreroll();
        clearNativeTransitionState();
    }

    private void clearNativeTransitionState() {
        if (transitionOutgoingDeck != null) {
            transitionOutgoingDeck.setPauseAtEndOfTrack(false);
        }
        activeTransitionPlan = null;
        transitionOutgoingDeck = null;
        transitionOutgoingIndex = -1;
        transitionStartedWallMs = 0L;
        lastTransitionProgressEventElapsedMs = 0L;
        publishMixState();
    }

    @Nullable
    private NativeMixState captureMixState() {
        if (player == null || mixController == null || resumeAuthorizationPending) return null;
        NativeMixState active = mixController.activeMixState(queueState.revision());
        if (active != null) return active;
        int index = player.getCurrentMediaItemIndex();
        NativeTrack outgoing = queueState.get(index);
        NativeTrack incoming = queueState.get(index + 1);
        if (outgoing == null || incoming == null) return null;
        NativeTransitionPlan plan = queueState.transitionPlanFor(outgoing.id, incoming.id);
        String currentEdge = queueState.revision() + ":" + outgoing.id + ">" + incoming.id;
        return NativeMixState.confirmedGapless(
            queueState.revision(), mixController.executionId(), outgoing.id, incoming.id,
            crossfadeMs, hasMixableAdjacentTrack(),
            player.getRepeatMode() == Player.REPEAT_MODE_ONE,
            plan != null && plan.mode == NativeTransitionPlan.Mode.GAPLESS,
            fallenBackEdge.equals(currentEdge)
        );
    }

    private void publishMixState() {
        mixStateReporter.publish(queueState.revision(), captureMixState(), this::basePayload);
    }

    private void emitNativeTransitionProgress(float progress) {
        if (activeTransitionPlan == null) return;
        emit(
            "transitionProgress",
            transitionPayload(activeTransitionPlan, progress)
        );
    }

    private JSObject transitionPayload(
        NativeTransitionPlan plan,
        float progress
    ) {
        JSObject payload = basePayload();
        payload.put("type", "crossfade");
        payload.put("executionId", mixController.executionId());
        payload.put("outgoingTrackId", plan.outgoingTrackId);
        payload.put("incomingTrackId", plan.incomingTrackId);
        payload.put("outgoingIndex", transitionOutgoingIndex);
        payload.put("incomingIndex", transitionOutgoingIndex + 1);
        payload.put("durationMs", plan.durationMs);
        payload.put("startedAtNativeMs", transitionStartedWallMs);
        payload.put("progress", progress);
        payload.put(
            "outgoingVolume",
            NativeMixAudioProcessor.equalPowerOutgoing(progress)
        );
        payload.put(
            "incomingVolume",
            NativeMixAudioProcessor.equalPowerIncoming(progress)
        );
        return payload;
    }

    private long currentTrackDurationMs() {
        if (player == null) return 0L;
        long durationMs = safeDuration(player.getDuration());
        if (durationMs > 0L) {
            return durationMs;
        }
        NativeTrack currentTrack = getCurrentNativeTrack();
        return currentTrack == null
            ? 0L
            : Math.max(0L, currentTrack.durationMs);
    }

    private void emitPosition() {
        if (player == null || player.getMediaItemCount() == 0) return;
        JSObject payload = basePayload();
        payload.put("index", player.getCurrentMediaItemIndex());
        MediaItem mediaItem = player.getCurrentMediaItem();
        payload.put("trackId", mediaItem == null ? "" : mediaItem.mediaId);
        payload.put("positionMs", Math.max(0L, player.getCurrentPosition()));
        payload.put("durationMs", safeDuration(player.getDuration()));
        payload.put("isPlaying", player.isPlaying());
        emit("positionChanged", payload);
    }

    private void emitPlayEventCheckpointIfNeeded() {
        if (player == null || player.getMediaItemCount() == 0 || !player.isPlaying()) return;
        int index = player.getCurrentMediaItemIndex();
        if (index < 0) return;

        MediaItem mediaItem = player.getCurrentMediaItem();
        NativePlayEventCheckpoints.Checkpoint checkpoint = playEventCheckpoints.observe(
            index,
            mediaItem == null ? "" : mediaItem.mediaId,
            player.getCurrentPosition(),
            true
        );
        if (checkpoint == null) return;

        JSObject payload = basePayload();
        payload.put("index", checkpoint.index);
        payload.put("trackId", checkpoint.trackId);
        payload.put("positionMs", checkpoint.positionMs);
        payload.put("durationMs", safeDuration(player.getDuration()));
        payload.put("isPlaying", true);
        payload.put("checkpointMs", PLAY_EVENT_CHECKPOINT_MS);
        emit("playEventCheckpoint", payload);
    }

    private void resetPlayEventCheckpoint() {
        playEventCheckpoints.reset();
    }

    private void emitState(String eventName) {
        if (player == null) return;
        publishMixState();
        JSObject payload = getSnapshot();
        emit(eventName, payload);
    }

    private void emitNearQueueEndIfNeeded() {
        if (player == null || queueState.size() < 4) return;
        int remaining =
            queueState.size() - player.getCurrentMediaItemIndex() - 1;
        if (remaining <= 3) {
            JSObject payload = basePayload();
            payload.put("remainingTracks", remaining);
            emit("nearQueueEnd", payload);
        }
    }

    private String currentMediaItemId() {
        if (player == null) return "";
        MediaItem mediaItem = player.getCurrentMediaItem();
        return mediaItem == null ? "" : mediaItem.mediaId;
    }

    private void emit(String eventName, JSObject payload) {
        if (durableEventLog != null) durableEventLog.append(eventName, payload);
        NativePlayReporting reporting = playReporting;
        if (reporting != null) reporting.onEvent(eventName, payload);
        telemetry.emit(eventName, payload);
    }

    static <T> void coalesceLatestPositionEvent(
        List<T> events,
        T latestPosition,
        Predicate<T> isPositionEvent
    ) {
        for (int index = events.size() - 1; index >= 0; index--) {
            if (isPositionEvent.test(events.get(index))) {
                events.remove(index);
            }
        }
        events.add(latestPosition);
    }

    private JSObject basePayload() {
        JSObject payload = new JSObject();
        payload.put("revision", queueState.revision());
        payload.put("nativeSequence", nativeEventSequence.next());
        payload.put("nativeTimeMs", System.currentTimeMillis());
        return payload;
    }

    private MediaItem toMediaItem(NativeTrack track) {
        androidx.media3.common.MediaMetadata.Builder metadata =
            new androidx.media3.common.MediaMetadata.Builder()
                .setTitle(track.title)
                .setArtist(track.artist)
                .setAlbumTitle(track.album);
        if (track.durationMs > 0) {
            metadata.setDurationMs(track.durationMs);
        }
        if (!track.artwork.isEmpty()) {
            metadata.setArtworkUri(Uri.parse(track.artwork));
        }
        return new MediaItem.Builder()
            .setMediaId(track.id)
            .setUri(Uri.parse(track.url))
            .setMediaMetadata(metadata.build())
            .build();
    }

    static MediaItem toCheckpointMediaItem(NativeTrack track) {
        androidx.media3.common.MediaMetadata.Builder metadata =
            new androidx.media3.common.MediaMetadata.Builder()
                .setTitle(track.title)
                .setArtist(track.artist)
                .setAlbumTitle(track.album);
        if (track.durationMs > 0) {
            metadata.setDurationMs(track.durationMs);
        }
        if (!track.artwork.isEmpty()) {
            metadata.setArtworkUri(Uri.parse(track.artwork));
        }
        return new MediaItem.Builder()
            .setMediaId(track.id)
            .setUri(
                new Uri.Builder()
                    .scheme("crate-resume")
                    .authority("pending")
                    .appendPath(track.id)
                    .build()
            )
            .setMediaMetadata(metadata.build())
            .build();
    }

    private void applyEqForCurrentTrack() {
        if (player == null || player.getCurrentMediaItemIndex() < 0) return;
        NativeTrack track = getCurrentNativeTrack();
        boolean hasTrackSpecificGains = track != null && track.eqGains != null;
        float[] gains = hasTrackSpecificGains ? track.eqGains : currentEqGains;
        boolean applied = false;
        if (eqEnabled && !isFlatGains(gains)) {
            applied = applySystemEqualizer(gains);
        } else {
            releaseSystemEqualizer();
        }
        JSObject payload = basePayload();
        payload.put("enabled", eqEnabled);
        payload.put("applied", applied);
        payload.put("trackId", track == null ? "" : track.id);
        payload.put("source", hasTrackSpecificGains ? "track" : "global");
        payload.put("audioSessionId", player == null ? C.AUDIO_SESSION_ID_UNSET : player.getAudioSessionId());
        payload.put("gains", gainsToArray(gains));
        emit("eqChanged", payload);
    }

    private int eqRampFrames() {
        return (int) (eqRampMs * PcmBusMixer.SAMPLE_RATE / 1_000L);
    }

    private boolean applySystemEqualizer(float[] gains) {
        if (USE_PCM_BUS) {
            pcmBusMixer.equalizer().setGains(gains, eqRampFrames());
            return true;
        }
        if (
            eqController == null ||
            deckAPlayer == null ||
            deckBPlayer == null
        ) {
            return false;
        }
        return eqController.apply(
            true,
            new int[] {
                deckAPlayer.getAudioSessionId(),
                deckBPlayer.getAudioSessionId()
            },
            gains
        );
    }

    private void releaseSystemEqualizer() {
        pcmBusMixer.equalizer().setGains(null, eqRampFrames());
        if (eqController != null) {
            eqController.releaseAll();
        }
    }

    private JSArray gainsToArray(float[] gains) {
        JSArray array = new JSArray();
        if (gains == null) return array;
        for (float gain : gains) {
            try {
                array.put(gain);
            } catch (JSONException ignored) {
                // JSArray should accept primitive floats; keep telemetry best-effort.
            }
        }
        return array;
    }

    private static int toRepeatMode(String repeat) {
        if ("one".equals(repeat)) return Player.REPEAT_MODE_ONE;
        if ("all".equals(repeat)) return Player.REPEAT_MODE_ALL;
        return Player.REPEAT_MODE_OFF;
    }

    private static String repeatModeName(int repeatMode) {
        if (repeatMode == Player.REPEAT_MODE_ONE) return "one";
        if (repeatMode == Player.REPEAT_MODE_ALL) return "all";
        return "off";
    }

    private static String playbackStateName(int playbackState, boolean isPlaying) {
        switch (playbackState) {
            case Player.STATE_BUFFERING:
                return "buffering";
            case Player.STATE_READY:
                return isPlaying ? "playing" : "paused";
            case Player.STATE_ENDED:
                return "ended";
            case Player.STATE_IDLE:
            default:
                return "idle";
        }
    }

    private static String transitionReason(int reason) {
        switch (reason) {
            case Player.MEDIA_ITEM_TRANSITION_REASON_AUTO:
                return "auto";
            case Player.MEDIA_ITEM_TRANSITION_REASON_PLAYLIST_CHANGED:
                return "playlist";
            case Player.MEDIA_ITEM_TRANSITION_REASON_REPEAT:
                return "repeat";
            case Player.MEDIA_ITEM_TRANSITION_REASON_SEEK:
                return "seek";
            default:
                return "unknown";
        }
    }

    private static long safeDuration(long durationMs) {
        return durationMs == C.TIME_UNSET ? 0L : Math.max(0L, durationMs);
    }

    private static float clampVolume(float volume) {
        if (Float.isNaN(volume) || Float.isInfinite(volume)) return 1.0f;
        return Math.max(0.0f, Math.min(1.0f, volume));
    }

    private static float clampPlaybackRate(float rate) {
        if (Float.isNaN(rate) || Float.isInfinite(rate)) return 1.0f;
        return Math.max(0.25f, Math.min(4.0f, rate));
    }

    private static boolean isFlatGains(float[] gains) {
        if (gains == null) return true;
        for (float gain : gains) {
            if (Math.abs(gain) > 0.01f) return false;
        }
        return true;
    }

    @Nullable
    private NativeTrack getCurrentNativeTrack() {
        if (player == null) return null;
        return queueState.get(player.getCurrentMediaItemIndex());
    }

    @Nullable
    private static Throwable rootCause(Throwable throwable) {
        Throwable current = throwable;
        while (current != null && current.getCause() != null && current.getCause() != current) {
            current = current.getCause();
        }
        return current;
    }

    @Nullable
    private static Integer httpStatus(Throwable throwable) {
        Throwable current = throwable;
        while (current != null) {
            if (current instanceof HttpDataSource.InvalidResponseCodeException) {
                return ((HttpDataSource.InvalidResponseCodeException) current).responseCode;
            }
            current = current.getCause();
        }
        return null;
    }

    static String redactUrl(String url) {
        if (url == null || url.isEmpty()) return "";
        return url.replaceAll(
            "(?i)([?&](?:token|media_ticket)=)[^&]+",
            "$1<redacted>"
        );
    }

    private static String valueOrDefault(String value, String fallback) {
        return value == null || value.isEmpty() ? fallback : value;
    }
}
