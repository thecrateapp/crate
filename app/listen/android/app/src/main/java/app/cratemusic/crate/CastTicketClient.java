package app.cratemusic.crate;

import android.net.Uri;

import androidx.annotation.Nullable;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

// Asks the server for the Cast stream ticket of one track with the device
// token (POST /api/me/cast/tickets, on the device token allowlist), then reads
// the ticket's public metadata so the receiver gets the right content type.
// Blocking: call it off the main thread. Ticket URLs are credentials for their
// lifetime, so neither they nor the device token are ever logged.
final class CastTicketClient {
    static final String TICKETS_PATH = "/api/me/cast/tickets";
    // The server's maximum; the design asks for an hour per window item.
    static final int TICKET_LIFETIME_SECONDS = 3600;
    static final String TARGET_DEVICE_ID = "google-cast:default";

    private static final Pattern TRACK_ID_STREAM = Pattern.compile("^/api/tracks/(\\d+)/stream$");
    private static final Pattern ENTITY_STREAM = Pattern.compile(
        "^/api/tracks/by-entity/([^/]+)/stream$"
    );
    private static final Pattern PATH_STREAM = Pattern.compile("^/api/stream/(.+)$");
    private static final Pattern UUID = Pattern.compile(
        "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    );

    enum Outcome {
        OK,
        // The receiver-safe variant is still transcoding: retry shortly.
        PREPARING,
        // Network failure or server error: retry with backoff.
        RETRY,
        // No usable device profile, or the token was refused (the client
        // already cleared it): stop until JS hands a new profile.
        NO_PROFILE,
        // This track cannot be cast (no library reference, 403 or 404).
        UNAVAILABLE
    }

    static final class Media {
        final String streamUrl;
        final String contentType;
        final String title;
        final String artist;
        final String album;
        final long durationMs;
        final long expiresAtMs;

        Media(
            String streamUrl,
            String contentType,
            String title,
            String artist,
            String album,
            long durationMs,
            long expiresAtMs
        ) {
            this.streamUrl = streamUrl;
            this.contentType = contentType;
            this.title = title;
            this.artist = artist;
            this.album = album;
            this.durationMs = durationMs;
            this.expiresAtMs = expiresAtMs;
        }
    }

    static final class Result {
        final Outcome outcome;
        @Nullable
        final Media media;

        Result(Outcome outcome, @Nullable Media media) {
            this.outcome = outcome;
            this.media = media;
        }
    }

    // GET without credentials: the metadata URL is public and ticket-bound.
    interface MetadataTransport {
        DeviceApiClient.Response get(String url) throws IOException;
    }

    interface Clock {
        long nowWallMs();
    }

    private final DeviceApiClient apiClient;
    private final MetadataTransport metadataTransport;
    private final Clock clock;

    CastTicketClient(DeviceApiClient apiClient) {
        this(apiClient, httpMetadataTransport(DeviceApiClient.httpTransport()), System::currentTimeMillis);
    }

    CastTicketClient(DeviceApiClient apiClient, MetadataTransport metadataTransport, Clock clock) {
        this.apiClient = apiClient;
        this.metadataTransport = metadataTransport;
        this.clock = clock;
    }

    Result request(NativeTrack track) {
        JSONObject body = buildRequestBody(track);
        if (body == null) return new Result(Outcome.UNAVAILABLE, null);
        DeviceApiClient.Result ticket = apiClient.post(TICKETS_PATH, body);
        switch (ticket.outcome) {
            case OK:
                break;
            case NO_PROFILE:
            case UNAUTHORIZED:
                return new Result(Outcome.NO_PROFILE, null);
            case FORBIDDEN:
                return new Result(Outcome.UNAVAILABLE, null);
            case HTTP_ERROR:
                return new Result(
                    ticket.status == 404 || ticket.status == 422
                        ? Outcome.UNAVAILABLE
                        : Outcome.RETRY,
                    null
                );
            case NETWORK_ERROR:
            default:
                return new Result(Outcome.RETRY, null);
        }
        JSONObject ticketJson = ticket.json();
        String streamUrl = ticketJson == null ? "" : ticketJson.optString("stream_url", "");
        String metadataUrl = ticketJson == null ? "" : ticketJson.optString("metadata_url", "");
        if (!isReceiverUrl(streamUrl) || !isReceiverUrl(metadataUrl)) {
            return new Result(Outcome.RETRY, null);
        }
        long expiresAtMs = clock.nowWallMs() + TICKET_LIFETIME_SECONDS * 1000L;

        DeviceApiClient.Response metadata;
        try {
            metadata = metadataTransport.get(metadataUrl);
        } catch (IOException error) {
            return new Result(Outcome.RETRY, null);
        }
        if (metadata.status == 425) return new Result(Outcome.PREPARING, null);
        if (metadata.status == 404) return new Result(Outcome.UNAVAILABLE, null);
        if (metadata.status < 200 || metadata.status >= 300) return new Result(Outcome.RETRY, null);
        JSONObject media;
        try {
            media = new JSONObject(metadata.body);
        } catch (JSONException error) {
            return new Result(Outcome.RETRY, null);
        }
        String resolvedStreamUrl = media.optString("stream_url", "");
        if (!isReceiverUrl(resolvedStreamUrl)) resolvedStreamUrl = streamUrl;
        String contentType = media.optString("content_type", "");
        long durationMs = media.optLong("duration_ms", 0L);
        return new Result(
            Outcome.OK,
            new Media(
                resolvedStreamUrl,
                contentType.isEmpty() ? "audio/mpeg" : contentType,
                firstNonEmpty(media.optString("title", ""), track.title),
                firstNonEmpty(media.optString("artist", ""), track.artist),
                firstNonEmpty(media.optString("album", ""), track.album),
                durationMs > 0 ? durationMs : track.durationMs,
                expiresAtMs
            )
        );
    }

    // The ticket request for track, or null when it has no library reference
    // the server can resolve (a catalog or offline-only track).
    @Nullable
    static JSONObject buildRequestBody(NativeTrack track) {
        JSONObject body = new JSONObject();
        try {
            if (!putTrackReference(body, track)) return null;
            body.put("purpose", "google_cast");
            body.put("target_device_id", TARGET_DEVICE_ID);
            body.put("expires_in_seconds", TICKET_LIFETIME_SECONDS);
            body.put("delivery", "auto");
            JSONObject capabilities = new JSONObject();
            capabilities.put("formats", new JSONArray().put("mp3").put("aac").put("m4a"));
            capabilities.put(
                "content_types",
                new JSONArray().put("audio/mpeg").put("audio/aac").put("audio/mp4")
            );
            body.put("receiver_capabilities", capabilities);
        } catch (JSONException error) {
            return null;
        }
        return body;
    }

    private static boolean putTrackReference(JSONObject body, NativeTrack track) throws JSONException {
        if (UUID.matcher(track.entityUid).matches()) {
            body.put("track_entity_uid", track.entityUid);
            return true;
        }
        String path = apiPath(track.url);
        if (path == null) return false;
        Matcher byId = TRACK_ID_STREAM.matcher(path);
        if (byId.matches()) {
            long trackId = Long.parseLong(byId.group(1));
            if (trackId <= 0) return false;
            body.put("track_id", trackId);
            return true;
        }
        Matcher byEntity = ENTITY_STREAM.matcher(path);
        if (byEntity.matches() && UUID.matcher(byEntity.group(1)).matches()) {
            body.put("track_entity_uid", byEntity.group(1));
            return true;
        }
        Matcher byPath = PATH_STREAM.matcher(path);
        if (byPath.matches()) {
            String trackPath = Uri.decode(byPath.group(1));
            if (trackPath.isEmpty() || trackPath.length() > 2048) return false;
            body.put("track_path", trackPath);
            return true;
        }
        return false;
    }

    @Nullable
    private static String apiPath(String url) {
        if (url == null || url.isEmpty()) return null;
        Uri parsed = Uri.parse(url);
        String scheme = parsed.getScheme();
        if (!"https".equalsIgnoreCase(scheme) && !"http".equalsIgnoreCase(scheme)) return null;
        String path = parsed.getEncodedPath();
        return path == null || !path.startsWith("/api/") ? null : path;
    }

    // A receiver fetches these itself: they must be absolute http(s) URLs.
    static boolean isReceiverUrl(String url) {
        if (url == null || url.isEmpty()) return false;
        Uri parsed = Uri.parse(url);
        String scheme = parsed.getScheme();
        return (
            ("https".equalsIgnoreCase(scheme) || "http".equalsIgnoreCase(scheme)) &&
            parsed.getHost() != null &&
            !parsed.getHost().isEmpty()
        );
    }

    private static String firstNonEmpty(String value, String fallback) {
        return value == null || value.isEmpty() ? (fallback == null ? "" : fallback) : value;
    }

    static MetadataTransport httpMetadataTransport(DeviceApiClient.Transport transport) {
        return url -> {
            Map<String, String> headers = new LinkedHashMap<>();
            headers.put("Accept", "application/json");
            return transport.execute(
                new DeviceApiClient.Request("GET", url, Collections.unmodifiableMap(headers), null)
            );
        };
    }
}
