package app.cratemusic.crate;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Locale;

// Downloads the update APK next to its final name and moves it into place only
// once the size and the SHA-256 match the manifest, so an interrupted or
// tampered download is never offered to the installer.
final class AppUpdateDownloader {
    interface Progress {
        void onProgress(long received, long total);
    }

    static final class VerificationException extends IOException {
        VerificationException(String message) {
            super(message);
        }
    }

    private static final int CONNECT_TIMEOUT_MS = 15_000;
    private static final int READ_TIMEOUT_MS = 30_000;
    private static final long PROGRESS_STEP_BYTES = 256 * 1024;

    private AppUpdateDownloader() {}

    static void download(String url, File target, long expectedSize, String expectedSha256, Progress progress)
        throws IOException {
        File parent = target.getParentFile();
        if (parent == null || (!parent.isDirectory() && !parent.mkdirs())) {
            throw new IOException("Update directory is unavailable");
        }
        File partial = new File(parent, target.getName() + ".part");
        MessageDigest digest = newDigest();
        long received = 0;

        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
        connection.setReadTimeout(READ_TIMEOUT_MS);
        try {
            if (connection.getResponseCode() != HttpURLConnection.HTTP_OK) {
                throw new IOException("Update download failed with HTTP " + connection.getResponseCode());
            }
            long lastReported = -PROGRESS_STEP_BYTES;
            byte[] buffer = new byte[64 * 1024];
            try (InputStream input = connection.getInputStream();
                OutputStream output = new FileOutputStream(partial)) {
                int read;
                while ((read = input.read(buffer)) != -1) {
                    received += read;
                    if (received > expectedSize) {
                        throw new VerificationException("Update is larger than announced");
                    }
                    digest.update(buffer, 0, read);
                    output.write(buffer, 0, read);
                    if (received - lastReported >= PROGRESS_STEP_BYTES) {
                        lastReported = received;
                        progress.onProgress(received, expectedSize);
                    }
                }
            }
            if (received != expectedSize) {
                throw new VerificationException("Update is smaller than announced");
            }
            if (!hex(digest.digest()).equals(expectedSha256.toLowerCase(Locale.ROOT))) {
                throw new VerificationException("Update does not match its checksum");
            }
            progress.onProgress(received, expectedSize);
            if (target.exists() && !target.delete()) throw new IOException("Update file is in use");
            if (!partial.renameTo(target)) throw new IOException("Update file could not be saved");
        } catch (IOException | RuntimeException error) {
            // Best effort: a leftover .part is wiped before the next download.
            //noinspection ResultOfMethodCallIgnored
            partial.delete();
            throw error;
        } finally {
            connection.disconnect();
        }
    }

    private static MessageDigest newDigest() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 is unavailable", error);
        }
    }

    private static String hex(byte[] bytes) {
        StringBuilder text = new StringBuilder(bytes.length * 2);
        for (byte value : bytes) text.append(String.format(Locale.ROOT, "%02x", value));
        return text.toString();
    }
}
