package com.hfutone.app;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;

import java.io.File;
import java.io.FileNotFoundException;
import java.util.regex.Pattern;

/**
 * 零依赖 APK 安装文件提供器：把私有目录 files/config/updates/HFUTone-*.apk
 * 暴露给系统安装器（Android 7+ 禁止 file:// URI 跨进程传递）。
 *
 * 严格限制只允许读取 updates/ 目录下匹配 HFUTone-*.apk 的单个文件，拒绝路径穿越。
 */
public class UpdateApkProvider extends ContentProvider {
    public static final String AUTHORITY = "com.hfutone.app.updateprovider";
    private static final String MIME_APK = "application/vnd.android.package-archive";
    private static final Pattern SAFE_NAME =
            Pattern.compile("^HFUTone-[0-9A-Za-z._-]+\\.apk$");

    public static Uri uriFor(String fileName) {
        return new Uri.Builder()
                .scheme("content")
                .authority(AUTHORITY)
                .appendPath(fileName)
                .build();
    }

    public static boolean isSafeName(String fileName) {
        return fileName != null && SAFE_NAME.matcher(fileName).matches();
    }

    public static File resolveApk(Context ctx, String fileName) {
        if (ctx == null || !isSafeName(fileName)) {
            return null;
        }
        File dir = new File(ctx.getFilesDir(), "config/updates");
        return new File(dir, fileName);
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    private File fileFromUri(Uri uri) throws FileNotFoundException {
        if (uri == null) {
            throw new FileNotFoundException("empty uri");
        }
        String name = uri.getLastPathSegment();
        File f = resolveApk(getContext(), name);
        if (f == null || !f.isFile()) {
            throw new FileNotFoundException("apk not found: " + name);
        }
        return f;
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        File f = fileFromUri(uri);
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public String getType(Uri uri) {
        return MIME_APK;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection,
                        String[] selectionArgs, String sortOrder) {
        File f;
        try {
            f = fileFromUri(uri);
        } catch (FileNotFoundException e) {
            return null;
        }
        String[] cols = (projection != null && projection.length > 0)
                ? projection
                : new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        MatrixCursor cursor = new MatrixCursor(cols, 1);
        Object[] row = new Object[cols.length];
        for (int i = 0; i < cols.length; i++) {
            if (OpenableColumns.DISPLAY_NAME.equals(cols[i])) {
                row[i] = f.getName();
            } else if (OpenableColumns.SIZE.equals(cols[i])) {
                row[i] = f.length();
            }
        }
        cursor.addRow(row);
        return cursor;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("read-only");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only");
    }
}
