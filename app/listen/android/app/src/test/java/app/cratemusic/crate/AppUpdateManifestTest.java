package app.cratemusic.crate;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertThrows;
import static org.junit.Assert.assertTrue;

import org.json.JSONObject;
import org.junit.Test;

public class AppUpdateManifestTest {
    private static final String SHA256 = "a".repeat(64);
    private static final String URL =
        "https://github.com/thecrateapp/crate/releases/download/v3.9.0/crate-v3.9.0.apk";

    private static JSONObject valid() throws Exception {
        return new JSONObject()
            .put("versionCode", 309009900L)
            .put("versionName", "3.9.0")
            .put("url", URL)
            .put("sha256", SHA256)
            .put("size", 9_490_527L);
    }

    private static void assertRejected(JSONObject manifest) {
        assertThrows(IllegalArgumentException.class, () -> AppUpdateManifest.parse(manifest.toString()));
    }

    @Test
    public void parsesTheManifestTheReleaseWorkflowWrites() throws Exception {
        AppUpdateManifest manifest = AppUpdateManifest.parse(valid().toString());

        assertEquals(309009900L, manifest.versionCode);
        assertEquals("3.9.0", manifest.versionName);
        assertEquals(URL, manifest.url);
        assertEquals(SHA256, manifest.sha256);
        assertEquals(9_490_527L, manifest.size);
    }

    @Test
    public void onlyAHigherVersionCodeIsAnUpdate() throws Exception {
        AppUpdateManifest manifest = AppUpdateManifest.parse(valid().toString());

        assertTrue(manifest.isNewerThan(309009899L));
        assertFalse(manifest.isNewerThan(309009900L));
        assertFalse(manifest.isNewerThan(400000000L));
        assertTrue(manifest.isNewerThan(1L));
    }

    @Test
    public void rejectsInvalidJson() {
        assertThrows(IllegalArgumentException.class, () -> AppUpdateManifest.parse("<html>"));
        assertThrows(IllegalArgumentException.class, () -> AppUpdateManifest.parse(""));
    }

    @Test
    public void rejectsMissingOrInvalidFields() throws Exception {
        JSONObject withoutVersionCode = valid();
        withoutVersionCode.remove("versionCode");

        assertRejected(withoutVersionCode);
        assertRejected(valid().put("versionCode", 0));
        assertRejected(valid().put("versionName", ""));
        assertRejected(valid().put("size", 0));
        assertRejected(valid().put("size", AppUpdateManifest.MAX_APK_BYTES + 1));
    }

    @Test
    public void rejectsAHashThatIsNotLowercaseSha256Hex() throws Exception {
        assertRejected(valid().put("sha256", "A".repeat(64)));
        assertRejected(valid().put("sha256", "a".repeat(63)));
        assertRejected(valid().put("sha256", "g".repeat(64)));
    }

    @Test
    public void onlyAcceptsApksFromTheProjectReleaseDownloads() {
        assertTrue(AppUpdateManifest.isReleaseApkUrl(URL));
        assertTrue(AppUpdateManifest.isReleaseApkUrl(
            "https://github.com/thecrateapp/crate/releases/download/v3.9.0-beta.1/crate-v3.9.0-beta.1.apk"));

        assertFalse(AppUpdateManifest.isReleaseApkUrl(null));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(""));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(
            "http://github.com/thecrateapp/crate/releases/download/v3.9.0/crate-v3.9.0.apk"));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(
            "https://evil.example/thecrateapp/crate/releases/download/v3.9.0/crate-v3.9.0.apk"));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(
            "https://github.com/someone-else/crate/releases/download/v3.9.0/crate-v3.9.0.apk"));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(
            "https://github.com/thecrateapp/crate/releases/download/v3.9.0/crate-v3.9.0.aab"));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(
            "https://github.com/thecrateapp/crate/releases/download/../../x/crate.apk"));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(
            "https://github.com/thecrateapp/crate/releases/download/v3.9.0/crate.apk?x=1"));
        assertFalse(AppUpdateManifest.isReleaseApkUrl(
            "https://github.com/thecrateapp/crate/releases/download/v3.9.0/cra te.apk"));
    }

    @Test
    public void rejectsAManifestPointingAtAnotherHost() throws Exception {
        assertRejected(valid().put("url", "https://evil.example/crate.apk"));
    }
}
