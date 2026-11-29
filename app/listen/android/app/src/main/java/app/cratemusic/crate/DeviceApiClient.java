package app.cratemusic.crate;

import androidx.annotation.Nullable;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;

// The native client for the device API: base URL and Bearer device token
// from the active DeviceProfileStore profile. A 401 means the device token
// (and its session) is gone: the profile is cleared and listeners are told,
// so the service can ask the listener to open Crate on the phone. The token
// is only ever sent in the Authorization header and never logged.
final class DeviceApiClient {
    static final int CONNECT_TIMEOUT_MS = 10_000;
    static final int READ_TIMEOUT_MS = 15_000;

    interface SignInListener {
        void onSignInRequired();
    }

    static final class Request {
        final String method;
        final String url;
        final Map<String, String> headers;
        @Nullable
        final String body;

        Request(String method, String url, Map<String, String> headers, @Nullable String body) {
            this.method = method;
            this.url = url;
            this.headers = Collections.unmodifiableMap(new LinkedHashMap<>(headers));
            this.body = body;
        }

        @Override
        public String toString() {
            // The Authorization header stays out of logs and crash reports.
            return method + " " + url;
        }
    }

    interface Transport {
        Response execute(Request request) throws IOException;
    }

    static final class Response {
        final int status;
        final String body;
        @Nullable
        final String etag;

        Response(int status, String body) {
            this(status, body, null);
        }

        Response(int status, String body, @Nullable String etag) {
            this.status = status;
            this.body = body == null ? "" : body;
            this.etag = etag == null || etag.isEmpty() ? null : etag;
        }
    }

    enum Outcome {
        OK,
        // 304 to an If-None-Match: the caller's cached body is still current.
        NOT_MODIFIED,
        NO_PROFILE,
        UNAUTHORIZED,
        FORBIDDEN,
        HTTP_ERROR,
        NETWORK_ERROR
    }

    static final class Result {
        final Outcome outcome;
        final int status;
        final String body;
        @Nullable
        final String etag;

        Result(Outcome outcome, int status, String body) {
            this(outcome, status, body, null);
        }

        Result(Outcome outcome, int status, String body, @Nullable String etag) {
            this.outcome = outcome;
            this.status = status;
            this.body = body == null ? "" : body;
            this.etag = etag;
        }

        boolean isOk() {
            return outcome == Outcome.OK;
        }

        @Nullable
        JSONObject json() {
            if (!isOk() || body.isEmpty()) return null;
            try {
                return new JSONObject(body);
            } catch (JSONException error) {
                return null;
            }
        }
    }

    interface Clock {
        long nowWallMs();
    }

    // A binary GET (artwork) that reads at most maxBytes of the body.
    interface BinaryTransport {
        BinaryResponse execute(Request request, int maxBytes) throws IOException;
    }

    static final class BinaryResponse {
        final int status;
        final byte[] body;
        // The body had more than maxBytes; what was read is dropped.
        final boolean tooLarge;

        BinaryResponse(int status, @Nullable byte[] body, boolean tooLarge) {
            this.status = status;
            this.body = body == null || tooLarge ? new byte[0] : body;
            this.tooLarge = tooLarge;
        }
    }

    static final class BinaryResult {
        final Outcome outcome;
        final int status;
        final byte[] body;

        BinaryResult(Outcome outcome, int status, @Nullable byte[] body) {
            this.outcome = outcome;
            this.status = status;
            this.body = body == null ? new byte[0] : body;
        }

        boolean isOk() {
            return outcome == Outcome.OK && body.length > 0;
        }
    }

    private final DeviceProfileStore store;
    private final Transport transport;
    private final BinaryTransport binaryTransport;
    private final Clock clock;
    private final CopyOnWriteArrayList<SignInListener> listeners = new CopyOnWriteArrayList<>();

    DeviceApiClient(DeviceProfileStore store) {
        this(store, httpTransport(), httpBinaryTransport(), System::currentTimeMillis);
    }

    DeviceApiClient(DeviceProfileStore store, Transport transport, Clock clock) {
        this(store, transport, httpBinaryTransport(), clock);
    }

    DeviceApiClient(
        DeviceProfileStore store,
        Transport transport,
        BinaryTransport binaryTransport,
        Clock clock
    ) {
        this.store = store;
        this.transport = transport;
        this.binaryTransport = binaryTransport;
        this.clock = clock;
    }

    void addSignInListener(SignInListener listener) {
        listeners.addIfAbsent(listener);
    }

    void removeSignInListener(SignInListener listener) {
        listeners.remove(listener);
    }

    // The active profile's server URL, or null without a usable profile.
    @Nullable
    String serverUrl() {
        DeviceProfileStore.Profile profile = store.current();
        if (profile == null || profile.isExpired(clock.nowWallMs())) return null;
        return profile.serverUrl;
    }

    Result get(String path) {
        return send("GET", path, null, null);
    }

    // A conditional GET: with the ETag of a cached body, a 304 answers
    // NOT_MODIFIED and the caller keeps its copy.
    Result get(String path, @Nullable String ifNoneMatch) {
        return send("GET", path, null, ifNoneMatch);
    }

    Result post(String path, JSONObject body) {
        return send("POST", path, body.toString(), null);
    }

    // An image (artwork) under the profile's server, at most maxBytes. A
    // 401 clears the profile like any other device API request; a body over
    // maxBytes answers HTTP_ERROR 413 without keeping it.
    BinaryResult getBinary(String path, int maxBytes) {
        DeviceProfileStore.Profile profile = store.current();
        if (profile == null || profile.isExpired(clock.nowWallMs())) {
            return new BinaryResult(Outcome.NO_PROFILE, 0, null);
        }
        Request request = buildRequest(profile, "GET", path, null, null, "image/*");
        if (request == null) {
            throw new IllegalArgumentException("Device API paths start with /api/");
        }
        BinaryResponse response;
        try {
            response = binaryTransport.execute(request, maxBytes);
        } catch (IOException error) {
            return new BinaryResult(Outcome.NETWORK_ERROR, 0, null);
        }
        if (response.status == 401) {
            if (store.clearIfToken(profile.deviceToken, DeviceProfileStore.ClearReason.UNAUTHORIZED)) {
                for (SignInListener listener : listeners) listener.onSignInRequired();
            }
            return new BinaryResult(Outcome.UNAUTHORIZED, response.status, null);
        }
        if (response.status == 403) return new BinaryResult(Outcome.FORBIDDEN, response.status, null);
        if (response.tooLarge) return new BinaryResult(Outcome.HTTP_ERROR, 413, null);
        if (response.status < 200 || response.status >= 300) {
            return new BinaryResult(Outcome.HTTP_ERROR, response.status, null);
        }
        return new BinaryResult(Outcome.OK, response.status, response.body);
    }

    // The request for path under the profile's server, or null when the path
    // is not an API path.
    @Nullable
    static Request buildRequest(
        DeviceProfileStore.Profile profile,
        String method,
        String path,
        @Nullable String body
    ) {
        return buildRequest(profile, method, path, body, null);
    }

    @Nullable
    static Request buildRequest(
        DeviceProfileStore.Profile profile,
        String method,
        String path,
        @Nullable String body,
        @Nullable String ifNoneMatch
    ) {
        return buildRequest(profile, method, path, body, ifNoneMatch, "application/json");
    }

    @Nullable
    private static Request buildRequest(
        DeviceProfileStore.Profile profile,
        String method,
        String path,
        @Nullable String body,
        @Nullable String ifNoneMatch,
        String accept
    ) {
        if (path == null || !path.startsWith("/api/") || path.contains("..") || path.contains("://")) {
            return null;
        }
        Map<String, String> headers = new LinkedHashMap<>();
        headers.put("Authorization", "Bearer " + profile.deviceToken);
        headers.put("Accept", accept);
        if (body != null) headers.put("Content-Type", "application/json");
        if (ifNoneMatch != null && !ifNoneMatch.isEmpty() && isHeaderSafe(ifNoneMatch)) {
            headers.put("If-None-Match", ifNoneMatch);
        }
        return new Request(method, profile.serverUrl + path, headers, body);
    }

    private static boolean isHeaderSafe(String value) {
        if (value.length() > 256) return false;
        for (int index = 0; index < value.length(); index++) {
            char character = value.charAt(index);
            if (character < 0x20 || character > 0x7e) return false;
        }
        return true;
    }

    private Result send(
        String method,
        String path,
        @Nullable String body,
        @Nullable String ifNoneMatch
    ) {
        DeviceProfileStore.Profile profile = store.current();
        if (profile == null || profile.isExpired(clock.nowWallMs())) {
            return new Result(Outcome.NO_PROFILE, 0, "");
        }
        Request request = buildRequest(profile, method, path, body, ifNoneMatch);
        if (request == null) {
            throw new IllegalArgumentException("Device API paths start with /api/");
        }
        Response response;
        try {
            response = transport.execute(request);
        } catch (IOException error) {
            return new Result(Outcome.NETWORK_ERROR, 0, "");
        }
        if (response.status == 401) {
            if (store.clearIfToken(profile.deviceToken, DeviceProfileStore.ClearReason.UNAUTHORIZED)) {
                for (SignInListener listener : listeners) listener.onSignInRequired();
            }
            return new Result(Outcome.UNAUTHORIZED, response.status, response.body);
        }
        if (response.status == 304) {
            return new Result(Outcome.NOT_MODIFIED, response.status, "", response.etag);
        }
        if (response.status == 403) {
            return new Result(Outcome.FORBIDDEN, response.status, response.body);
        }
        if (response.status < 200 || response.status >= 300) {
            return new Result(Outcome.HTTP_ERROR, response.status, response.body);
        }
        return new Result(Outcome.OK, response.status, response.body, response.etag);
    }

    interface ConnectionFactory {
        HttpURLConnection open(URL url) throws IOException;
    }

    static Transport httpTransport() {
        return httpTransport(url -> (HttpURLConnection) url.openConnection());
    }

    static Transport httpTransport(ConnectionFactory factory) {
        return request -> {
            HttpURLConnection connection = factory.open(new URL(request.url));
            try {
                connection.setRequestMethod(request.method);
                connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
                connection.setReadTimeout(READ_TIMEOUT_MS);
                // A redirect must not carry the device token to another host.
                connection.setInstanceFollowRedirects(false);
                connection.setUseCaches(false);
                for (Map.Entry<String, String> header : request.headers.entrySet()) {
                    connection.setRequestProperty(header.getKey(), header.getValue());
                }
                if (request.body != null) {
                    connection.setDoOutput(true);
                    try (OutputStream output = connection.getOutputStream()) {
                        output.write(request.body.getBytes(StandardCharsets.UTF_8));
                    }
                }
                int status = connection.getResponseCode();
                String etag = connection.getHeaderField("ETag");
                if (status == 304) return new Response(status, "", etag);
                InputStream stream = status >= 400
                    ? connection.getErrorStream()
                    : connection.getInputStream();
                return new Response(status, readFully(stream), etag);
            } finally {
                connection.disconnect();
            }
        };
    }

    static BinaryTransport httpBinaryTransport() {
        return httpBinaryTransport(url -> (HttpURLConnection) url.openConnection());
    }

    static BinaryTransport httpBinaryTransport(ConnectionFactory factory) {
        return (request, maxBytes) -> {
            HttpURLConnection connection = factory.open(new URL(request.url));
            try {
                connection.setRequestMethod(request.method);
                connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
                connection.setReadTimeout(READ_TIMEOUT_MS);
                // A redirect must not carry the device token to another host.
                connection.setInstanceFollowRedirects(false);
                connection.setUseCaches(false);
                for (Map.Entry<String, String> header : request.headers.entrySet()) {
                    connection.setRequestProperty(header.getKey(), header.getValue());
                }
                int status = connection.getResponseCode();
                if (status < 200 || status >= 300) return new BinaryResponse(status, null, false);
                long declared = connection.getContentLengthLong();
                if (declared > maxBytes) return new BinaryResponse(status, null, true);
                try (InputStream input = connection.getInputStream()) {
                    return readBounded(status, input, maxBytes);
                }
            } finally {
                connection.disconnect();
            }
        };
    }

    static BinaryResponse readBounded(int status, @Nullable InputStream input, int maxBytes)
        throws IOException {
        if (input == null) return new BinaryResponse(status, null, false);
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        byte[] chunk = new byte[8192];
        int read;
        while ((read = input.read(chunk)) != -1) {
            if (buffer.size() + read > maxBytes) return new BinaryResponse(status, null, true);
            buffer.write(chunk, 0, read);
        }
        return new BinaryResponse(status, buffer.toByteArray(), false);
    }

    private static String readFully(@Nullable InputStream stream) throws IOException {
        if (stream == null) return "";
        try (InputStream input = stream) {
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int read;
            while ((read = input.read(chunk)) != -1) {
                buffer.write(chunk, 0, read);
            }
            return buffer.toString(StandardCharsets.UTF_8.name());
        }
    }
}
