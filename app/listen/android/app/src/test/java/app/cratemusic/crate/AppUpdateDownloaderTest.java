package app.cratemusic.crate;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.junit.After;
import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

import java.io.BufferedReader;
import java.io.File;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;
import java.util.Random;

public class AppUpdateDownloaderTest {
    @Rule public TemporaryFolder temporary = new TemporaryFolder();

    private ServerSocket server;
    private Thread serving;
    private byte[] apk;
    private File target;

    @Before
    public void startServer() throws Exception {
        apk = new byte[700 * 1024];
        new Random(7).nextBytes(apk);
        target = new File(temporary.newFolder("app-update"), "crate-1.apk");

        server = new ServerSocket(0, 5, InetAddress.getLoopbackAddress());
        serving = new Thread(() -> {
            while (!server.isClosed()) {
                try (Socket client = server.accept()) {
                    respond(client);
                } catch (IOException ignored) {
                    // The server was closed or the client went away.
                }
            }
        });
        serving.setDaemon(true);
        serving.start();
    }

    // Just enough HTTP for the downloader: route on the request line, close.
    private void respond(Socket client) throws IOException {
        BufferedReader request = new BufferedReader(
            new InputStreamReader(client.getInputStream(), StandardCharsets.ISO_8859_1));
        String line = request.readLine();
        if (line == null) return;
        String path = line.split(" ")[1];
        while (!request.readLine().isEmpty()) {
            // Skip the request headers.
        }
        OutputStream out = client.getOutputStream();
        if (path.equals("/apk")) {
            out.write(("HTTP/1.1 200 OK\r\nContent-Length: " + apk.length + "\r\nConnection: close\r\n\r\n")
                .getBytes(StandardCharsets.ISO_8859_1));
            out.write(apk);
        } else if (path.equals("/moved")) {
            out.write(("HTTP/1.1 302 Found\r\nLocation: " + url("/apk") + "\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                .getBytes(StandardCharsets.ISO_8859_1));
        } else {
            out.write("HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                .getBytes(StandardCharsets.ISO_8859_1));
        }
        out.flush();
    }

    @After
    public void stopServer() throws IOException {
        server.close();
    }

    private String url(String path) {
        return "http://127.0.0.1:" + server.getLocalPort() + path;
    }

    private static String sha256(byte[] bytes) throws Exception {
        StringBuilder text = new StringBuilder();
        for (byte value : MessageDigest.getInstance("SHA-256").digest(bytes)) {
            text.append(String.format("%02x", value));
        }
        return text.toString();
    }

    private void assertNothingLeftBehind() {
        assertFalse(target.exists());
        assertFalse(new File(target.getParentFile(), target.getName() + ".part").exists());
    }

    @Test
    public void savesTheVerifiedApkUnderItsFinalName() throws Exception {
        AppUpdateDownloader.download(url("/apk"), target, apk.length, sha256(apk), (received, total) -> {});

        assertArrayEquals(apk, Files.readAllBytes(target.toPath()));
        assertFalse(new File(target.getParentFile(), target.getName() + ".part").exists());
    }

    @Test
    public void reportsGrowingProgressAndEndsAtTheFullSize() throws Exception {
        List<long[]> reports = new ArrayList<>();

        AppUpdateDownloader.download(
            url("/apk"), target, apk.length, sha256(apk), (received, total) -> reports.add(new long[] {received, total}));

        assertTrue(reports.size() >= 2);
        long previous = -1;
        for (long[] report : reports) {
            assertEquals(apk.length, report[1]);
            assertTrue(report[0] >= previous);
            previous = report[0];
        }
        assertEquals(apk.length, reports.get(reports.size() - 1)[0]);
    }

    @Test
    public void followsTheRedirectGithubUsesForReleaseAssets() throws Exception {
        AppUpdateDownloader.download(url("/moved"), target, apk.length, sha256(apk), (received, total) -> {});

        assertArrayEquals(apk, Files.readAllBytes(target.toPath()));
    }

    @Test
    public void refusesAFileThatDoesNotMatchTheChecksum() {
        assertThrows(
            AppUpdateDownloader.VerificationException.class,
            () -> AppUpdateDownloader.download(url("/apk"), target, apk.length, "0".repeat(64), (r, t) -> {}));

        assertNothingLeftBehind();
    }

    @Test
    public void refusesAFileLargerThanAnnounced() throws Exception {
        assertThrows(
            AppUpdateDownloader.VerificationException.class,
            () -> AppUpdateDownloader.download(url("/apk"), target, apk.length - 1, sha256(apk), (r, t) -> {}));

        assertNothingLeftBehind();
    }

    @Test
    public void refusesAFileSmallerThanAnnounced() throws Exception {
        assertThrows(
            AppUpdateDownloader.VerificationException.class,
            () -> AppUpdateDownloader.download(url("/apk"), target, apk.length + 1, sha256(apk), (r, t) -> {}));

        assertNothingLeftBehind();
    }

    @Test
    public void failsOnAnHttpErrorWithoutLeavingAFile() throws Exception {
        IOException error = assertThrows(
            IOException.class,
            () -> AppUpdateDownloader.download(url("/missing"), target, apk.length, sha256(apk), (r, t) -> {}));

        assertTrue(error.getMessage().contains("404"));
        assertNothingLeftBehind();
    }

    @Test
    public void replacesAnApkFromAPreviousAttempt() throws Exception {
        Files.write(target.toPath(), new byte[] {1, 2, 3});

        AppUpdateDownloader.download(url("/apk"), target, apk.length, sha256(apk), (received, total) -> {});

        assertArrayEquals(apk, Files.readAllBytes(target.toPath()));
    }

    @Test
    public void keepsAPreviousApkWhenTheNewDownloadFails() throws Exception {
        Files.write(target.toPath(), new byte[] {1, 2, 3});

        assertThrows(
            AppUpdateDownloader.VerificationException.class,
            () -> AppUpdateDownloader.download(url("/apk"), target, apk.length, "0".repeat(64), (r, t) -> {}));

        assertArrayEquals(new byte[] {1, 2, 3}, Files.readAllBytes(target.toPath()));
    }
}
