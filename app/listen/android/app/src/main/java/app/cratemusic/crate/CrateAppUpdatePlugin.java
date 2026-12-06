package app.cratemusic.crate;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import androidx.core.content.FileProvider;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

// In-app updates for the sideloaded APK (there is no store to do it): check
// compares the release's android-latest.json with the installed versionCode;
// install downloads that APK, verifies it, and hands it to the system
// installer, which still insists on the same signing key and asks the user.
// Installing needs the "install unknown apps" permission for Crate; without it
// install opens that settings screen and rejects with permission_required.
@CapacitorPlugin(name = "CrateAppUpdate")
public class CrateAppUpdatePlugin extends Plugin {
    static final String MANIFEST_URL =
        "https://github.com/thecrateapp/crate/releases/latest/download/android-latest.json";
    static final String PERMISSION_REQUIRED = "permission_required";

    private static final String DOWNLOAD_PROGRESS_EVENT = "downloadProgress";
    private static final String UPDATE_DIRECTORY = "app-update";
    private static final String APK_MIME_TYPE = "application/vnd.android.package-archive";
    private static final int MAX_MANIFEST_BYTES = 64 * 1024;
    private static final int CONNECT_TIMEOUT_MS = 15_000;
    private static final int READ_TIMEOUT_MS = 15_000;

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    // Only touched from the executor thread.
    private AppUpdateManifest pending;

    @PluginMethod
    public void check(PluginCall call) {
        if (BuildConfig.DEBUG) {
            // A debug build is signed with another key and carries versionCode 1:
            // it would be offered a release it could never install.
            JSObject none = new JSObject();
            none.put("available", false);
            call.resolve(none);
            return;
        }
        executor.execute(() -> {
            try {
                AppUpdateManifest manifest = AppUpdateManifest.parse(fetchManifest());
                boolean available = manifest.isNewerThan(installedVersionCode());
                pending = available ? manifest : null;
                JSObject result = new JSObject();
                result.put("available", available);
                if (available) {
                    result.put("versionName", manifest.versionName);
                    result.put("versionCode", manifest.versionCode);
                    result.put("size", manifest.size);
                }
                call.resolve(result);
            } catch (Exception error) {
                call.reject("Could not check for updates");
            }
        });
    }

    @PluginMethod
    public void install(PluginCall call) {
        executor.execute(() -> {
            AppUpdateManifest manifest = pending;
            if (manifest == null) {
                call.reject("No update has been found");
                return;
            }
            if (!canInstallPackages()) {
                openInstallPermissionSettings();
                call.reject("Allow Crate to install updates, then try again", PERMISSION_REQUIRED);
                return;
            }
            try {
                File directory = updateDirectory();
                clearDirectory(directory);
                File apk = new File(directory, "crate-" + manifest.versionCode + ".apk");
                AppUpdateDownloader.download(
                    manifest.url,
                    apk,
                    manifest.size,
                    manifest.sha256,
                    (received, total) -> notifyDownloadProgress(received, total)
                );
                launchInstaller(apk);
                call.resolve();
            } catch (Exception error) {
                call.reject("Could not install the update");
            }
        });
    }

    @Override
    protected void handleOnDestroy() {
        executor.shutdownNow();
        super.handleOnDestroy();
    }

    private void notifyDownloadProgress(long received, long total) {
        JSObject progress = new JSObject();
        progress.put("received", received);
        progress.put("total", total);
        notifyListeners(DOWNLOAD_PROGRESS_EVENT, progress);
    }

    private String fetchManifest() throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(MANIFEST_URL).openConnection();
        connection.setConnectTimeout(CONNECT_TIMEOUT_MS);
        connection.setReadTimeout(READ_TIMEOUT_MS);
        try {
            if (connection.getResponseCode() != HttpURLConnection.HTTP_OK) {
                throw new IOException("Update manifest unavailable");
            }
            try (InputStream input = connection.getInputStream()) {
                ByteArrayOutputStream body = new ByteArrayOutputStream();
                byte[] buffer = new byte[4096];
                int read;
                while ((read = input.read(buffer)) != -1) {
                    body.write(buffer, 0, read);
                    if (body.size() > MAX_MANIFEST_BYTES) throw new IOException("Update manifest is too large");
                }
                return new String(body.toByteArray(), StandardCharsets.UTF_8);
            }
        } finally {
            connection.disconnect();
        }
    }

    @SuppressWarnings("deprecation")
    private long installedVersionCode() throws Exception {
        Context context = getContext();
        PackageInfo info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
        return Build.VERSION.SDK_INT >= Build.VERSION_CODES.P ? info.getLongVersionCode() : info.versionCode;
    }

    private boolean canInstallPackages() {
        return Build.VERSION.SDK_INT < Build.VERSION_CODES.O
            || getContext().getPackageManager().canRequestPackageInstalls();
    }

    private void openInstallPermissionSettings() {
        Context context = getContext();
        Intent settings = new Intent(
            Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
            Uri.parse("package:" + context.getPackageName())
        );
        settings.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(settings);
    }

    private File updateDirectory() {
        return new File(getContext().getCacheDir(), UPDATE_DIRECTORY);
    }

    private static void clearDirectory(File directory) {
        File[] files = directory.listFiles();
        if (files == null) return;
        for (File file : files) {
            // Best effort: a stale APK that stays only wastes cache space.
            //noinspection ResultOfMethodCallIgnored
            file.delete();
        }
    }

    private void launchInstaller(File apk) {
        Context context = getContext();
        Uri uri = FileProvider.getUriForFile(context, context.getPackageName() + ".fileprovider", apk);
        Intent install = new Intent(Intent.ACTION_VIEW);
        install.setDataAndType(uri, APK_MIME_TYPE);
        install.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        context.startActivity(install);
    }
}
