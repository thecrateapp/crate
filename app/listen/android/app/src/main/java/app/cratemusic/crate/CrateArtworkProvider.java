package app.cratemusic.crate;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.util.Log;

import androidx.annotation.NonNull;
import androidx.annotation.Nullable;
import androidx.annotation.OptIn;
import androidx.core.content.ContextCompat;
import androidx.media3.common.util.UnstableApi;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;

// Serves browse and search artwork to Android Auto and other media browsers
// (AA6). Car hosts open item artwork as content:// URIs and cannot send the
// device token the artwork routes need; this provider fetches the image with
// the token through DeviceApiClient, keeps it in CarArtworkCache and hands
// the host a read-only file descriptor.
//
// The provider is exported because media hosts open the URIs Media3 passes
// through MediaDescription.iconUri directly, without a URI grant (the Android
// Auto media artwork guidance). It still answers only the packages that may
// browse the library (CrateLibraryCallback.LIBRARY_BROWSERS) and Crate
// itself, only for the artwork paths the device API emits, and never
// returns the token or anything but image bytes. A missing or unreachable
// image answers a neutral icon, never an error the car draws as a warning.
public final class CrateArtworkProvider extends ContentProvider {
    private static final String TAG = "CrateArtwork";
    static final String AUTHORITY_SUFFIX = ".artwork";
    static final String CACHE_DIRECTORY = "car-artwork";
    static final String FALLBACK_DIRECTORY = "car-artwork-fallback";
    static final int FALLBACK_SIZE_PX = 320;
    private static final int FALLBACK_BACKGROUND = 0xFF202124;

    @Nullable
    private CarArtworkCache cache;

    static String authority(Context context) {
        return context.getPackageName() + AUTHORITY_SUFFIX;
    }

    // Crate itself and the media browsers that may read the library.
    @OptIn(markerClass = UnstableApi.class)
    static boolean isAllowedCaller(@Nullable String callingPackage, String ownPackage) {
        if (callingPackage == null || callingPackage.isEmpty()) return false;
        return ownPackage.equals(callingPackage) ||
            CrateLibraryCallback.LIBRARY_BROWSERS.contains(callingPackage);
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Nullable
    @Override
    public ParcelFileDescriptor openFile(@NonNull Uri uri, @NonNull String mode)
        throws FileNotFoundException {
        if (!"r".equals(mode)) throw new SecurityException("Artwork is read-only");
        Context context = getContext();
        if (context == null) throw new FileNotFoundException("No context");
        String caller = callingPackage();
        if (!isAllowedCaller(caller, context.getPackageName())) {
            Log.w(TAG, "Artwork refused for " + caller);
            throw new SecurityException("Not a media browser");
        }
        String apiPath = CarArtwork.apiPath(uri, authority(context));
        if (apiPath == null) throw new FileNotFoundException("Not an artwork URI");
        CarArtworkCache.Lookup lookup = cache(context).get(apiPath);
        File file = lookup.file != null ? lookup.file : fallbackFile(context, apiPath);
        if (file == null) throw new FileNotFoundException("No artwork");
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Nullable
    private String callingPackage() {
        try {
            return getCallingPackage();
        } catch (SecurityException error) {
            return null;
        }
    }

    private synchronized CarArtworkCache cache(Context context) {
        if (cache == null) {
            DeviceApiClient client = new DeviceApiClient(DeviceProfileStore.get(context));
            cache = new CarArtworkCache(
                new File(context.getCacheDir(), CACHE_DIRECTORY),
                client::getBinary,
                client::serverUrl,
                System::currentTimeMillis
            );
        }
        return cache;
    }

    // A neutral raster of the kind's icon (cover or artist), rendered once.
    @Nullable
    static File fallbackFile(Context context, String apiPath) {
        boolean artist = apiPath.startsWith("/api/artists/");
        int icon = artist ? R.drawable.ic_car_artist : R.drawable.ic_car_album;
        File directory = new File(context.getCacheDir(), FALLBACK_DIRECTORY);
        File file = new File(directory, (artist ? "artist" : "album") + ".png");
        synchronized (CrateArtworkProvider.class) {
            if (file.isFile() && file.length() > 0) return file;
            Drawable drawable = ContextCompat.getDrawable(context, icon);
            if (drawable == null || (!directory.isDirectory() && !directory.mkdirs())) return null;
            Bitmap bitmap = Bitmap.createBitmap(FALLBACK_SIZE_PX, FALLBACK_SIZE_PX, Bitmap.Config.ARGB_8888);
            Canvas canvas = new Canvas(bitmap);
            canvas.drawColor(FALLBACK_BACKGROUND);
            int inset = FALLBACK_SIZE_PX / 4;
            drawable.setBounds(inset, inset, FALLBACK_SIZE_PX - inset, FALLBACK_SIZE_PX - inset);
            drawable.draw(canvas);
            File partial = new File(directory, file.getName() + ".part");
            try (FileOutputStream output = new FileOutputStream(partial)) {
                bitmap.compress(Bitmap.CompressFormat.PNG, 100, output);
            } catch (IOException error) {
                partial.delete();
                return null;
            } finally {
                bitmap.recycle();
            }
            if (!partial.renameTo(file)) {
                partial.delete();
                return null;
            }
            return file;
        }
    }

    @Nullable
    @Override
    public String getType(@NonNull Uri uri) {
        return "image/*";
    }

    @Nullable
    @Override
    public Cursor query(
        @NonNull Uri uri,
        @Nullable String[] projection,
        @Nullable String selection,
        @Nullable String[] selectionArgs,
        @Nullable String sortOrder
    ) {
        return null;
    }

    @Nullable
    @Override
    public Uri insert(@NonNull Uri uri, @Nullable ContentValues values) {
        throw new UnsupportedOperationException("Artwork is read-only");
    }

    @Override
    public int delete(@NonNull Uri uri, @Nullable String selection, @Nullable String[] selectionArgs) {
        throw new UnsupportedOperationException("Artwork is read-only");
    }

    @Override
    public int update(
        @NonNull Uri uri,
        @Nullable ContentValues values,
        @Nullable String selection,
        @Nullable String[] selectionArgs
    ) {
        throw new UnsupportedOperationException("Artwork is read-only");
    }
}
