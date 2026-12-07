// Result folders (anducal.core.Storage): Download/anduril-cal/<folder>/ via MediaStore (visible in
// the Files app, no storage permission needed), and a copy of everything in
// <external files>/results/<folder>/ for `adb pull /sdcard/Android/data/anducal.recorder/files/results`.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Log;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

import anducal.core.Storage;

public final class ResultStorage implements Storage {
    private static final String TAG = "anducal.store";
    static final String DOWNLOAD_DIR = "anduril-cal";

    private final Context ctx;
    private volatile String folder;
    private File dir;
    /** problems with the Download copy (the app folder copy is the primary one) */
    volatile String warning;

    public ResultStorage(Context c) { ctx = c.getApplicationContext(); }

    static File resultsRoot(Context c) {
        File r = c.getExternalFilesDir("results");
        return r != null ? r : new File(c.getFilesDir(), "results");
    }

    public String folder() { return folder; }

    @Override
    public synchronized String newFolder(String name) throws IOException {
        String base = name.replaceAll("[^A-Za-z0-9._-]", "_");
        File root = resultsRoot(ctx);
        String f = base;
        for (int i = 2; new File(root, f).exists(); i++) f = base + "-" + i;
        File d = new File(root, f);
        if (!d.mkdirs()) throw new IOException("cannot create " + d);
        dir = d;
        folder = f;
        return f;
    }

    private File need() throws IOException {
        if (dir == null) throw new IOException("no result folder (newFolder first)");
        return dir;
    }

    @Override
    public Writer text(String fileName) throws IOException {
        final File f = new File(need(), fileName);
        final String fold = folder;
        return new BufferedWriter(new OutputStreamWriter(new FileOutputStream(f), StandardCharsets.UTF_8), 1 << 16) {
            boolean closed;
            @Override public void close() throws IOException {
                if (closed) return;
                closed = true;
                super.close();
                copyToDownloads(f, fold, mime(fileName));
            }
        };
    }

    @Override
    public void keepVideo(String videoFile, String fileName) throws IOException {
        File src = new File(videoFile);
        File dst = new File(need(), fileName);
        if (!src.renameTo(dst)) {
            copy(src, dst);
            //noinspection ResultOfMethodCallIgnored
            src.delete();
        }
        copyToDownloads(dst, folder, "video/mp4");
    }

    private static String mime(String name) {
        if (name.endsWith(".json")) return "application/json";
        if (name.endsWith(".mp4")) return "video/mp4";
        if (name.endsWith(".csv")) return "text/csv";
        return "text/plain";
    }

    private void copyToDownloads(File f, String fold, String mime) {
        try {
            ContentValues v = new ContentValues();
            v.put(MediaStore.MediaColumns.DISPLAY_NAME, f.getName());
            v.put(MediaStore.MediaColumns.MIME_TYPE, mime);
            v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + DOWNLOAD_DIR + "/" + fold);
            v.put(MediaStore.MediaColumns.IS_PENDING, 1);
            ContentResolver cr = ctx.getContentResolver();
            Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            if (uri == null) throw new IOException("MediaStore insert failed");
            try (OutputStream os = cr.openOutputStream(uri); InputStream is = new FileInputStream(f)) {
                if (os == null) throw new IOException("no output stream");
                pipe(is, os);
            }
            v.clear();
            v.put(MediaStore.MediaColumns.IS_PENDING, 0);
            cr.update(uri, v, null, null);
        } catch (Exception e) {
            Log.w(TAG, "Download copy of " + f, e);
            warning = "Download copy failed: " + e.getMessage();
        }
    }

    static void copy(File src, File dst) throws IOException {
        try (InputStream is = new FileInputStream(src); OutputStream os = new FileOutputStream(dst)) {
            pipe(is, os);
        }
    }

    static void pipe(InputStream is, OutputStream os) throws IOException {
        byte[] b = new byte[1 << 16];
        int n;
        while ((n = is.read(b)) > 0) os.write(b, 0, n);
    }

    /** result folders in the app folder, newest first */
    static List<File> recent(Context c) {
        File[] fs = resultsRoot(c).listFiles(File::isDirectory);
        List<File> out = new ArrayList<>();
        if (fs == null) return out;
        Arrays.sort(fs, (a, b) -> Long.compare(b.lastModified(), a.lastModified()));
        out.addAll(Arrays.asList(fs));
        return out;
    }
}
