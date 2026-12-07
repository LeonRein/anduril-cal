// Free recording: 240 fps video of the light while the user ramps it by hand (normal firmware,
// no run file, no light protocol). Auto exposure stays on and unlocked (metered on the ROI square),
// every frame reports its exposure / ISO. On Stop the video is decoded frame by frame and saved as
// Download/anduril-cal/free_<time>/free.json (anduril-cal-recording, mode "hs-free") + free.mp4.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.Writer;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;

import anducal.core.CameraPort;

final class FreeScreen {
    static final int FPS = 240;
    static final long MAX_MS = 60_000;

    private final MainActivity a;
    private final LiveFrames live;
    private final Handler main = new Handler(Looper.getMainLooper());
    final View root;
    final PreviewView preview;
    private final TextView headline, detail;
    final TextView button;
    private final GraphView graph;

    private CameraController cam;
    private boolean ready, recording, decoding;
    private long recStartMs, recMs;
    private String startedAt, stamp;
    private final List<CameraPort.Frame> frames = new ArrayList<>();

    FreeScreen(MainActivity act, LiveFrames live) {
        a = act;
        this.live = live;
        LinearLayout col = Ui.vbox(a);
        col.addView(a.topBar("Free recording", FPS + " fps"));
        preview = new PreviewView(a);
        int ph = (int) (a.getResources().getDisplayMetrics().heightPixels * 0.42f);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(-1, ph);
        plp.setMargins(dp(16), dp(4), dp(16), 0);
        col.addView(preview, plp);

        LinearLayout st = Ui.vbox(a);
        st.setPadding(dp(20), dp(18), dp(20), dp(4));
        headline = Ui.text(a, "Starting the camera…", 24, Ui.TEXT, Ui.MEDIUM);
        detail = Ui.text(a, "", 14, Ui.TEXT2, Ui.REGULAR);
        st.addView(headline);
        st.addView(detail, Ui.lpm(a, -1, -2, 4));
        col.addView(st);

        LinearLayout gc = Ui.card(a);
        gc.setPadding(dp(8), dp(8), dp(8), dp(8));
        graph = new GraphView(a);
        graph.live = live;
        gc.addView(graph, new LinearLayout.LayoutParams(-1, -1));
        LinearLayout.LayoutParams glp = new LinearLayout.LayoutParams(-1, 0, 1f);
        glp.setMargins(dp(16), dp(12), dp(16), 0);
        col.addView(gc, glp);

        LinearLayout bb = Ui.hbox(a);
        bb.setPadding(dp(16), dp(12), dp(16), dp(12));
        lockButton = Ui.button(a, "Lock exposure", Ui.Kind.TONAL, v -> toggleLock());
        lockButton.setTextSize(15);
        LinearLayout.LayoutParams llp = new LinearLayout.LayoutParams(0, dp(60), 1f);
        llp.setMargins(0, 0, dp(12), 0);
        bb.addView(lockButton, llp);
        button = Ui.button(a, "Start recording", Ui.Kind.PRIMARY, v -> click());
        button.setTextSize(17);
        bb.addView(button, new LinearLayout.LayoutParams(0, dp(60), 1.4f));
        col.addView(bb);
        root = col;
        setButton();
    }

    private int dp(float v) { return Ui.dp(a, v); }

    // exposure lock: set the light to its brightest level first, let the exposure settle,
    // lock, then ramp (auto exposure is far too slow to follow a ramp)
    private android.widget.TextView lockButton;
    private boolean aeLocked;

    private void toggleLock() {
        if (cam == null || decoding) return;
        aeLocked = !aeLocked;
        cam.setAutoExposure(0, aeLocked);
        lockButton.setText(aeLocked ? "Unlock exposure" : "Lock exposure");
        if (!recording) {
            headline.setText(aeLocked ? "Exposure locked" : "Exposure follows the light");
            detail.setText(aeLocked ? "Now start the recording and ramp the light."
                : "Set the light to its brightest level, wait 2 s, then lock the exposure.");
        }
    }

    boolean busy() { return recording || decoding; }

    /** the camera is open: 240 fps, auto exposure on and unlocked, metered on the square */
    void start(CameraController c) {
        cam = c;
        preview.setCamera(c);
        live.clear();
        c.setEvents(events);
        c.configure(new CameraPort.Mode(CameraPort.Mode.HS, FPS, 0));
        aeLocked = false;
        c.setAutoExposure(0, false);
        if (lockButton != null) lockButton.setText("Lock exposure");
        headline.setText("Starting the camera…");
        detail.setText("");
    }

    private void click() {
        if (cam == null || decoding) return;
        if (!recording) startRec();
        else stopRec();
    }

    private void startRec() {
        if (!ready) return;
        frames.clear();
        Date now = new Date();
        SimpleDateFormat iso = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.ROOT);
        iso.setTimeZone(TimeZone.getTimeZone("UTC"));
        startedAt = iso.format(now);
        stamp = new SimpleDateFormat("yyyy-MM-dd'T'HH-mm-ss", Locale.ROOT).format(now);
        cam.setAutoExposure(0, aeLocked);
        cam.startVideo("free_" + stamp);
        recording = true;
        recStartMs = SystemClock.elapsedRealtime();
        a.keepScreenOn(true);
        headline.setText("Recording 0:00");
        headline.setTextColor(Ui.BAD);
        detail.setText("Ramp the light by hand. Stops by itself after " + MAX_MS / 1000 + " s.");
        setButton();
    }

    private void stopRec() {
        if (!recording) return;
        recording = false;
        recMs = SystemClock.elapsedRealtime() - recStartMs;
        cam.stopVideo();
        decoding = true;
        headline.setText("Decoding … 0 %");
        headline.setTextColor(Ui.TEXT);
        detail.setText("Every frame of the video, please wait.");
        setButton();
    }

    private void setButton() {
        if (recording) {
            button.setText("Stop");
            button.setTextColor(0xFF2A0508);
            button.setBackground(Ui.ripple(Ui.round(Ui.BAD, dp(30)), Ui.alpha(0xFF000000, 0.18f), dp(30)));
        } else {
            button.setText(decoding ? "Decoding…" : "Start recording");
            boolean on = ready && !decoding;
            button.setTextColor(on ? Ui.ON_ACCENT : Ui.TEXT3);
            button.setBackground(Ui.ripple(Ui.round(on ? Ui.ACCENT : Ui.SURFACE2, dp(30)), Ui.alpha(0xFF000000, 0.18f), dp(30)));
        }
        button.setEnabled(!decoding);
    }

    /** ~15 Hz from the activity */
    void tick() {
        if (cam == null) return;
        CameraController.Stats s = cam.stats();
        CameraPort.Frame f = live.last();
        String mode = s.kind.equals("hs") ? s.fps + " fps" + (s.recording ? "  ·  ● recording" : s.decoding ? "  ·  decoding" : "")
            + (s.ready ? "" : "  ·  starting") : s.kind.isEmpty() ? "" : "starting";
        String vals = f == null ? "" : String.format(Locale.ROOT, "%.2f ms · ISO %d · peak %.0f%%%s",
            f.exposureNs / 1e6, f.iso, f.peak * 100, f.sat > 0.001 ? String.format(Locale.ROOT, " · sat %.1f%%", f.sat * 100) : "");
        preview.refresh(mode, vals);
        graph.invalidate();
        if (recording) {
            long ms = SystemClock.elapsedRealtime() - recStartMs;
            headline.setText("Recording " + RunProgress.clock(ms / 1000.0));
            if (ms >= MAX_MS) stopRec();
        }
    }

    // ---- camera events (camera / GL / decode threads) ----

    private final CameraPort.Events events = new CameraPort.Events() {
        @Override public void onModeReady(CameraPort.Mode mode, String info) {
            main.post(() -> {
                if (ready || !CameraPort.Mode.HS.equals(mode.kind)) return;
                ready = true;
                headline.setText("Ready");
                headline.setTextColor(Ui.TEXT);
                detail.setText("Aim the light spot into the square, press Start, then ramp the light.");
                setButton();
            });
        }
        @Override public void onFrame(CameraPort.Frame f) { live.add(f); }
        @Override public void onVideoFrames(List<CameraPort.Frame> fr, boolean done, String file) {
            main.post(() -> {
                frames.addAll(fr);
                double expected = Math.max(1, recMs / 1000.0 * FPS);
                if (!done) {
                    headline.setText(String.format(Locale.ROOT, "Decoding … %.0f %%", Math.min(99, frames.size() / expected * 100)));
                    return;
                }
                save(new ArrayList<>(frames), file);
            });
        }
        @Override public void onCameraError(String message) {
            main.post(() -> {
                headline.setText("Camera problem");
                headline.setTextColor(Ui.WARN);
                detail.setText(message);
            });
        }
    };

    private void save(final List<CameraPort.Frame> fr, final String video) {
        headline.setText("Saving …");
        final CameraController.Stats s = cam == null ? null : cam.stats();
        final String appVersion = "native-" + version();
        new Thread(() -> {
            String folderName = null, err = null;
            try {
                ResultStorage st = new ResultStorage(a);
                folderName = st.newFolder("free_" + stamp);
                try (Writer w = st.text("free.json")) {
                    write(w, fr, appVersion, s);
                }
                if (video != null && new java.io.File(video).exists()) st.keepVideo(video, "free.mp4");
                if (st.warning != null) err = st.warning;
            } catch (Exception e) {
                err = "Saving failed: " + e.getMessage();
            }
            final String f = folderName, e = err;
            final int n = fr.size();
            main.post(() -> {
                decoding = false;
                frames.clear();
                a.keepScreenOn(false);
                if (f != null) {
                    headline.setText("Saved " + n + " frames");
                    headline.setTextColor(Ui.GOOD);
                    detail.setText("Download/" + ResultStorage.DOWNLOAD_DIR + "/" + f + (e != null ? "\n" + e : ""));
                } else {
                    headline.setText("Not saved");
                    headline.setTextColor(Ui.BAD);
                    detail.setText(e);
                }
                setButton();
            });
        }, "free-save").start();
    }

    private String version() {
        try { return a.getPackageManager().getPackageInfo(a.getPackageName(), 0).versionName; } catch (Exception e) { return "?"; }
    }

    private static String q(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') sb.append('\\').append(c);
            else if (c < 0x20) sb.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
            else sb.append(c);
        }
        return sb.append('"').toString();
    }

    /** maps, lists, strings, numbers, booleans as JSON */
    static String json(Object v) {
        if (v == null) return "null";
        if (v instanceof String) return q((String) v);
        if (v instanceof Boolean) return v.toString();
        if (v instanceof Double || v instanceof Float) {
            double d = ((Number) v).doubleValue();
            return Double.isFinite(d) ? Double.toString(d) : "null";
        }
        if (v instanceof Number) return v.toString();
        StringBuilder sb = new StringBuilder();
        if (v instanceof java.util.Map) {
            sb.append('{');
            boolean first = true;
            for (java.util.Map.Entry<?, ?> e : ((java.util.Map<?, ?>) v).entrySet()) {
                if (!first) sb.append(", ");
                first = false;
                sb.append(q(String.valueOf(e.getKey()))).append(": ").append(json(e.getValue()));
            }
            return sb.append('}').toString();
        }
        if (v instanceof Iterable) {
            sb.append('[');
            boolean first = true;
            for (Object o : (Iterable<?>) v) {
                if (!first) sb.append(", ");
                first = false;
                sb.append(json(o));
            }
            return sb.append(']').toString();
        }
        return q(v.toString());
    }

    private interface Col { String at(int i); }

    private static void column(Writer w, String name, int n, Col c, boolean last) throws java.io.IOException {
        w.write("  " + q(name) + ": [");
        for (int i = 0; i < n; i++) {
            if (i > 0) w.write(i % 16 == 0 ? ",\n   " : ", ");
            w.write(c.at(i));
        }
        w.write(last ? "]\n" : "],\n");
    }

    private static String f(double v, int d) {
        return Double.isFinite(v) ? String.format(Locale.ROOT, "%." + d + "f", v) : "null";
    }

    /** anduril-cal-recording, mode "hs-free": t in ms from the first frame */
    private void write(Writer w, List<CameraPort.Frame> fr, String appVersion, CameraController.Stats s) throws java.io.IOException {
        final int n = fr.size();
        final long t0 = n == 0 ? 0 : fr.get(0).tNs;
        int width = s == null ? 0 : s.width, height = s == null ? 0 : s.height;
        String camId = cam == null ? "" : cam.hsId;
        w.write("{\n");
        w.write("\"format\": \"anduril-cal-recording\",\n");
        w.write("\"version\": 1,\n");
        w.write("\"source\": \"native\",\n");
        w.write("\"appVersion\": " + q(appVersion) + ",\n");
        w.write("\"device\": " + q(RunHost.device()) + ",\n");
        w.write("\"mode\": \"hs-free\",\n");
        w.write("\"label\": " + q("free_" + stamp) + ",\n");
        w.write("\"startedAt\": " + q(startedAt) + ",\n");
        w.write("\"timeUnit\": \"ms\",\n");
        w.write("\"channel\": \"max\",\n");
        w.write("\"linear\": false,\n");
        w.write("\"camera\": {\"mode\": \"hs\", \"fps\": " + FPS + ", \"width\": " + width + ", \"height\": " + height
            + ", \"cameraId\": " + q(camId) + ", \"autoExposure\": true, \"aeLocked\": false, \"metering\": \"roi\", "
            + "\"roiFraction\": " + f(cam == null ? 0 : cam.roiFraction(), 3) + "},\n");
        java.util.Map<String, Object> facts = cam == null ? null : cam.cameraFacts();
        if (facts != null) w.write("\"cameraFacts\": " + json(facts) + ",\n");
        w.write("\"video\": \"free.mp4\",\n");
        w.write("\"notes\": [" + q(String.format(Locale.ROOT, "recorded %.2f s (wall clock), %d frames decoded", recMs / 1000.0, n))
            + ", \"r, g, b: ROI means 0..255 as the camera delivers them (auto exposure, not linear)\"],\n");
        w.write("\"samples\": {\n");
        column(w, "t", n, i -> f((fr.get(i).tNs - t0) / 1e6, 3), false);
        column(w, "frame", n, i -> Long.toString(fr.get(i).frame), false);
        column(w, "r", n, i -> f(fr.get(i).r, 3), false);
        column(w, "g", n, i -> f(fr.get(i).g, 3), false);
        column(w, "b", n, i -> f(fr.get(i).b, 3), false);
        column(w, "sat", n, i -> f(fr.get(i).sat, 5), false);
        column(w, "peak", n, i -> f(fr.get(i).peak, 5), false);
        column(w, "exposureMs", n, i -> f(fr.get(i).exposureNs / 1e6, 4), false);
        column(w, "iso", n, i -> Integer.toString(fr.get(i).iso), true);
        w.write("}\n}\n");
    }
}
