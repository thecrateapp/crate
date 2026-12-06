package app.cratemusic.crate;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.regex.Pattern;

// android-latest.json of the latest release: the one APK the in-app updater
// may download. The URL is pinned to the project's release downloads and the
// APK is verified against the hash, so a tampered manifest cannot point the
// installer at another file; the system installer still refuses an APK that
// is not signed with the installed app's key.
final class AppUpdateManifest {
    static final String RELEASE_URL_PREFIX =
        "https://github.com/thecrateapp/crate/releases/download/";
    static final long MAX_APK_BYTES = 300L * 1024 * 1024;

    private static final Pattern SHA256 = Pattern.compile("^[0-9a-f]{64}$");
    private static final Pattern URL_TAIL = Pattern.compile("^[A-Za-z0-9._~%+-]+(/[A-Za-z0-9._~%+-]+)*$");

    final long versionCode;
    final String versionName;
    final String url;
    final String sha256;
    final long size;

    private AppUpdateManifest(long versionCode, String versionName, String url, String sha256, long size) {
        this.versionCode = versionCode;
        this.versionName = versionName;
        this.url = url;
        this.sha256 = sha256;
        this.size = size;
    }

    static AppUpdateManifest parse(String json) {
        JSONObject root;
        try {
            root = new JSONObject(json);
        } catch (JSONException error) {
            throw new IllegalArgumentException("Update manifest is not valid JSON");
        }

        long versionCode = root.optLong("versionCode", 0);
        if (versionCode <= 0) throw new IllegalArgumentException("Update manifest has no version code");

        String versionName = root.optString("versionName", "");
        if (versionName.isEmpty() || versionName.length() > 64) {
            throw new IllegalArgumentException("Update manifest has no valid version name");
        }

        String url = root.optString("url", "");
        if (!isReleaseApkUrl(url)) throw new IllegalArgumentException("Update manifest URL is not a release APK");

        String sha256 = root.optString("sha256", "");
        if (!SHA256.matcher(sha256).matches()) throw new IllegalArgumentException("Update manifest hash is invalid");

        long size = root.optLong("size", 0);
        if (size <= 0 || size > MAX_APK_BYTES) throw new IllegalArgumentException("Update manifest size is invalid");

        return new AppUpdateManifest(versionCode, versionName, url, sha256, size);
    }

    boolean isNewerThan(long installedVersionCode) {
        return versionCode > installedVersionCode;
    }

    static boolean isReleaseApkUrl(String url) {
        if (url == null || !url.startsWith(RELEASE_URL_PREFIX) || !url.endsWith(".apk")) return false;
        String tail = url.substring(RELEASE_URL_PREFIX.length());
        return URL_TAIL.matcher(tail).matches() && !tail.contains("..");
    }
}
