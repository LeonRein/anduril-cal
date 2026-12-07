// Camera test: checks the camera layer on the phone without the light.
// LISTEN 30 -> RAW 60 (two manual exposures) -> YUV 60 -> HS 240 (5 s video, decoded) -> LISTEN.
// Runs as a plain script on its own thread; camera events arrive through a queue.
// Results also go to logcat (tag anducal.test).
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import java.io.File;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

import anducal.core.CameraPort;
import anducal.core.CameraPort.Frame;
import anducal.core.CameraPort.Mode;

final class CameraTest {
    private static final String TAG = "anducal.test";

    static final class Step {
        final String title, what;
        String state = "pending";      // pending, running, pass, fail
        final List<String[]> rows = new ArrayList<>();
        Step(String title, String what) { this.title = title; this.what = what; }
        Step copy() {
            Step s = new Step(title, what);
            s.state = state;
            for (String[] r : rows) s.rows.add(r.clone());
            return s;
        }
    }

    interface Listener {   // UI thread
        void steps(List<Step> steps);
        void status(String headline, String detail);
        void done(boolean ok);
    }

    private final CameraController cam;
    private final LiveFrames live;
    private final Listener ui;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final List<Step> steps = new ArrayList<>();
    private final LinkedBlockingQueue<Object> q = new LinkedBlockingQueue<>();
    private volatile boolean cancel;
    private Thread thread;

    private static final class Ready { String info; }
    private static final class Video { List<Frame> frames; boolean done; String file; }
    private static final class Err { String msg; }

    CameraTest(CameraController cam, LiveFrames live, Listener ui) {
        this.cam = cam;
        this.live = live;
        this.ui = ui;
        steps.add(new Step("Listen", "YUV, auto exposure, 30 fps"));
        steps.add(new Step("RAW 60 fps", "manual exposure: 8 ms, then 4 ms at the same ISO"));
        steps.add(new Step("YUV 60 fps", "fallback mode: manual exposure, linear tone curve"));
        steps.add(new Step("High speed 240 fps", "AE lock, 5 s video, decoded frame by frame"));
        steps.add(new Step("Back to listen", "mode switch after high speed"));
    }

    List<Step> snapshot() {
        List<Step> l = new ArrayList<>();
        synchronized (steps) { for (Step s : steps) l.add(s.copy()); }
        return l;
    }

    void start() {
        cam.setEvents(events);
        thread = new Thread(this::script, "camera-test");
        thread.start();
    }

    void stop() {
        cancel = true;
        if (thread != null) thread.interrupt();
    }

    private final CameraPort.Events events = new CameraPort.Events() {
        @Override public void onModeReady(Mode mode, String info) { Ready r = new Ready(); r.info = info; q.add(r); }
        @Override public void onFrame(Frame f) { live.add(f); q.add(f); }
        @Override public void onVideoFrames(List<Frame> frames, boolean done, String file) {
            Video v = new Video(); v.frames = frames; v.done = done; v.file = file; q.add(v);
        }
        @Override public void onCameraError(String message) { Err e = new Err(); e.msg = message; q.add(e); }
    };

    // ---- helpers (test thread) ----

    private void publish() {
        final List<Step> l = snapshot();
        main.post(() -> ui.steps(l));
    }

    private void status(String h, String d) { main.post(() -> ui.status(h, d)); }

    private void row(Step s, String k, String v) {
        synchronized (steps) { s.rows.add(new String[] { k, v }); }
        Log.i(TAG, s.title + ": " + k + " = " + v);
        publish();
    }

    private void state(Step s, String st) {
        synchronized (steps) { s.state = st; }
        Log.i(TAG, s.title + ": " + st.toUpperCase(Locale.ROOT));
        publish();
    }

    private final List<String> errors = new ArrayList<>();
    private double listenProduct;   // exposure ms x ISO that listen-mode AE found

    /** wait for onModeReady (frames before it are discarded) */
    private String waitReady(long ms) throws InterruptedException {
        long end = System.currentTimeMillis() + ms;
        while (!cancel) {
            long left = end - System.currentTimeMillis();
            if (left <= 0) return null;
            Object o = q.poll(left, TimeUnit.MILLISECONDS);
            if (o instanceof Ready) return ((Ready) o).info;
            if (o instanceof Err) errors.add(((Err) o).msg);
        }
        return null;
    }

    private List<Frame> collect(long ms) throws InterruptedException {
        List<Frame> out = new ArrayList<>();
        long end = System.currentTimeMillis() + ms;
        while (!cancel) {
            long left = end - System.currentTimeMillis();
            if (left <= 0) break;
            Object o = q.poll(left, TimeUnit.MILLISECONDS);
            if (o instanceof Frame) out.add((Frame) o);
            else if (o instanceof Err) errors.add(((Err) o).msg);
        }
        return out;
    }

    private static double fps(List<Frame> f) {
        if (f.size() < 2) return 0;
        return (f.size() - 1) * 1e9 / (f.get(f.size() - 1).tNs - f.get(0).tNs);
    }

    /** frame-number gaps (missing frames) */
    private static long gaps(List<Frame> f) {
        long g = 0;
        for (int i = 1; i < f.size(); i++) {
            long d = f.get(i).frame - f.get(i - 1).frame;
            if (d > 1) g += d - 1;
        }
        return g;
    }

    /** timestamp gaps longer than 1.5 frame intervals */
    private static int tsGaps(List<Frame> f, double fps) {
        int g = 0;
        double lim = 1.5e9 / fps;
        for (int i = 1; i < f.size(); i++) if (f.get(i).tNs - f.get(i - 1).tNs > lim) g++;
        return g;
    }

    /** reported value matches the requested one (ISO is quantized by the sensor) */
    private static boolean near(long got, long want) {
        return Math.abs(got - want) <= Math.max(1, want / 100);
    }

    private static double median(double[] a) {
        if (a.length == 0) return Double.NaN;
        double[] b = a.clone();
        Arrays.sort(b);
        return b[b.length / 2];
    }

    private static String f1(double v) { return String.format(Locale.ROOT, "%.1f", v); }
    private static String f2(double v) { return String.format(Locale.ROOT, "%.2f", v); }
    private static String f3(double v) { return String.format(Locale.ROOT, "%.3g", v); }

    private static String rgb(Frame f) {
        return f == null ? "-" : String.format(Locale.ROOT, "%s / %s / %s", f3(f.r), f3(f.g), f3(f.b));
    }

    private Frame last(List<Frame> f) { return f.isEmpty() ? null : f.get(f.size() - 1); }

    private boolean checkErrors(Step s) {
        if (errors.isEmpty()) return true;
        for (String e : errors) row(s, "camera error", e);
        errors.clear();
        return false;
    }

    // ---- the script ----

    private void script() {
        boolean allOk = true;
        try {
            status("Camera test", String.format(Locale.ROOT,
                "exposure %.3f-%.0f ms at 30 fps, ISO %d-%d, AE step %.2f EV",
                cam.minExposureNs() / 1e6, cam.maxExposureNs(30) / 1e6, cam.minIso(), cam.maxIso(), cam.aeStepEv()));
            allOk &= listen(steps.get(0), 4000);
            if (!cancel) allOk &= raw(steps.get(1));
            if (!cancel) allOk &= yuv(steps.get(2));
            if (!cancel) allOk &= hs(steps.get(3));
            if (!cancel) allOk &= listen(steps.get(4), 2000);
        } catch (InterruptedException e) {
            allOk = false;
        } catch (RuntimeException e) {
            Log.e(TAG, "test", e);
            allOk = false;
            status("Test failed", e.toString());
        }
        final boolean ok = allOk && !cancel;
        Log.i(TAG, "camera test " + (cancel ? "cancelled" : ok ? "PASSED" : "FAILED"));
        if (!cancel) cam.configure(new Mode(Mode.LISTEN, 30, 0));
        main.post(() -> ui.done(ok));
    }

    private boolean listen(Step s, long ms) throws InterruptedException {
        state(s, "running");
        status("Listen mode", "Auto exposure at 30 fps (used for the light's header code)");
        long t0 = System.currentTimeMillis();
        cam.configure(new Mode(Mode.LISTEN, 30, 0));
        String info = waitReady(8000);
        if (info == null) { row(s, "mode", "not ready after 8 s"); checkErrors(s); state(s, "fail"); return false; }
        row(s, "mode", info);
        row(s, "switch time", (System.currentTimeMillis() - t0) + " ms");
        List<Frame> f = collect(ms);
        double fps = fps(f);
        CameraController.Stats st = cam.stats();
        Frame l = last(f);
        row(s, "frames / fps", f.size() + " / " + f1(fps));
        row(s, "missing frames", gaps(f) + " (camera drops " + st.drops + ")");
        if (l != null) {
            row(s, "exposure / ISO", f3(l.exposureNs / 1e6) + " ms / " + l.iso);
            row(s, "ROI r / g / b", rgb(l) + ", sat " + f1(l.sat * 100) + " %");
            listenProduct = l.exposureNs / 1e6 * l.iso;
        }
        row(s, "ROI time", f2(st.procMs) + " ms/frame");
        boolean ok = fps >= 27 && fps <= 31 && checkErrors(s);
        state(s, ok ? "pass" : "fail");
        return ok;
    }

    private boolean raw(Step s) throws InterruptedException {
        state(s, "running");
        status("RAW 60 fps", "Manual exposure; every frame matched to its capture result");
        long t0 = System.currentTimeMillis();
        // A: about the listen-mode exposure (exposure x ISO), at 8 ms; B: half of it (4 ms, same ISO)
        long e1 = 8_000_000L, e2 = 4_000_000L;
        int i1 = 100;
        if (listenProduct > 0) i1 = (int) Math.round(listenProduct / 8.0);
        i1 = Math.max(cam.minIso(), Math.min(cam.maxIso(), i1));
        int i2 = i1;
        cam.setManualExposure(e1, i1);
        cam.configure(new Mode(Mode.RAW, 60, 0));
        String info = waitReady(8000);
        if (info == null) { row(s, "mode", "not ready after 8 s"); checkErrors(s); state(s, "fail"); return false; }
        row(s, "mode", info);
        row(s, "switch time", (System.currentTimeMillis() - t0) + " ms");
        collect(300);
        List<Frame> a = collect(2000);
        cam.setManualExposure(e2, i2);
        List<Frame> b = collect(2500);
        List<Frame> all = new ArrayList<>(a);
        all.addAll(b);
        CameraController.Stats st = cam.stats();
        double fps = fps(all);
        long gaps = gaps(all);
        int tg = tsGaps(all, 60);
        row(s, "stream", st.format + " " + st.width + "x" + st.height + ", preview " + st.previewW + "x" + st.previewH);
        row(s, "black / white level", f1(st.black) + " / " + f1(st.white) + "  (ROI max " + f1(st.rawMax) + ")");
        row(s, "frames / fps", all.size() + " / " + f2(fps));
        row(s, "drops", "frame gaps " + gaps + ", time gaps " + tg + ", camera " + st.drops);
        row(s, "ROI time", f2(st.procMs) + " ms/frame (2 workers)");
        // per-frame exposure: frames of phase A all at e1; in phase B the new value appears after a
        // few frames and stays; no frame may report anything else
        int badA = 0;
        for (Frame f : a) if (!near(f.exposureNs, e1) || !near(f.iso, i1)) badA++;
        int switchAt = -1, badB = 0;
        for (int i = 0; i < b.size(); i++) {
            Frame f = b.get(i);
            boolean isNew = near(f.exposureNs, e2) && near(f.iso, i2);
            boolean isOld = near(f.exposureNs, e1) && near(f.iso, i1);
            if (isNew && switchAt < 0) switchAt = i;
            if (switchAt >= 0 && !isNew) badB++;
            if (switchAt < 0 && !isOld) badB++;
        }
        if (!a.isEmpty() && !b.isEmpty()) row(s, "reported", "A " + f3(a.get(a.size() - 1).exposureNs / 1e6) + " ms ISO "
            + a.get(a.size() - 1).iso + ", B " + f3(b.get(b.size() - 1).exposureNs / 1e6) + " ms ISO " + b.get(b.size() - 1).iso);
        row(s, "exposure per frame", "A: " + (a.size() - badA) + "/" + a.size() + " at " + f3(e1 / 1e6) + " ms ISO " + i1
            + "; B: new value from frame " + switchAt + ", " + badB + " wrong");
        // linearity: normalized brightness should not change with the exposure (if not clipped / dark)
        double[] ga = new double[a.size()], gb = new double[Math.max(0, b.size() - Math.max(0, switchAt))];
        for (int i = 0; i < a.size(); i++) ga[i] = a.get(i).g;
        for (int i = 0; i < gb.length; i++) gb[i] = b.get(i + Math.max(0, switchAt)).g;
        double ma = median(ga), mb = median(gb);
        // frames around the switch: normalized values must not jump (each frame carries its own exposure)
        if (switchAt >= 0) {
            double dev = 0;
            for (int i = Math.max(0, switchAt - 3); i < Math.min(b.size(), switchAt + 4); i++)
                dev = Math.max(dev, Math.abs(b.get(i).g / ma - 1));
            for (int i = Math.max(0, a.size() - 3); i < a.size(); i++) dev = Math.max(dev, Math.abs(a.get(i).g / ma - 1));
            row(s, "around the switch", "normalized g within " + f1(dev * 100) + " % of the median");
        }
        Frame lb = last(b);
        row(s, "normalized g (A / B)", f3(ma) + " / " + f3(mb) + "  ratio " + f3(mb / ma) + " (1 = linear)");
        if (lb != null) row(s, "last frame", "r/g/b " + rgb(lb) + ", peak " + f1(lb.peak * 100) + " %, sat "
            + f2(lb.sat * 100) + " %");
        boolean ok = fps > 59 && fps < 61 && gaps == 0 && tg == 0 && st.drops == 0 && badA == 0 && badB == 0
            && switchAt >= 0 && checkErrors(s);
        state(s, ok ? "pass" : "fail");
        return ok;
    }

    private boolean yuv(Step s) throws InterruptedException {
        state(s, "running");
        status("YUV 60 fps", "Fallback mode with a linear tone curve");
        long t0 = System.currentTimeMillis();
        cam.setManualExposure(4_000_000L, 200);
        cam.configure(new Mode(Mode.YUV, 60, 0));
        String info = waitReady(8000);
        if (info == null) { row(s, "mode", "not ready after 8 s"); checkErrors(s); state(s, "fail"); return false; }
        row(s, "mode", info);
        row(s, "switch time", (System.currentTimeMillis() - t0) + " ms");
        collect(300);
        List<Frame> f = collect(2500);
        CameraController.Stats st = cam.stats();
        double fps = fps(f);
        Frame l = last(f);
        row(s, "frames / fps", f.size() + " / " + f2(fps));
        row(s, "drops", "frame gaps " + gaps(f) + ", time gaps " + tsGaps(f, 60) + ", camera " + st.drops);
        if (l != null) {
            row(s, "exposure / ISO", f3(l.exposureNs / 1e6) + " ms / " + l.iso);
            row(s, "ROI r / g / b", rgb(l) + ", sat " + f1(l.sat * 100) + " %");
        }
        boolean ok = fps > 59 && fps < 61 && gaps(f) == 0 && st.drops == 0 && checkErrors(s);
        state(s, ok ? "pass" : "fail");
        return ok;
    }

    private boolean hs(Step s) throws InterruptedException {
        state(s, "running");
        status("High speed 240 fps", "Auto exposure settles, then locks");
        long t0 = System.currentTimeMillis();
        cam.setAutoExposure(0, false);
        cam.configure(new Mode(Mode.HS, 240, 0));
        String info = waitReady(8000);
        if (info == null) { row(s, "mode", "not ready after 8 s"); checkErrors(s); state(s, "fail"); return false; }
        row(s, "mode", info);
        row(s, "switch time", (System.currentTimeMillis() - t0) + " ms");
        List<Frame> pre = collect(1500);
        row(s, "live preview fps", f1(fps(pre)) + " (lossy, for the screen)");
        cam.setAutoExposure(0, true);
        collect(500);
        Frame l = last(pre);
        if (l != null) row(s, "locked exposure / ISO", f3(l.exposureNs / 1e6) + " ms / " + l.iso);
        status("High speed 240 fps", "Recording 5 s of video");
        long r0 = System.nanoTime();
        cam.startVideo("camera-test");
        collect(5000);
        cam.stopVideo();
        double recS = (System.nanoTime() - r0) / 1e9;
        status("High speed 240 fps", "Decoding the video frame by frame");
        List<Frame> v = new ArrayList<>();
        String file = null;
        boolean done = false;
        long end = System.currentTimeMillis() + 90_000;
        while (!cancel && !done && System.currentTimeMillis() < end) {
            Object o = q.poll(500, TimeUnit.MILLISECONDS);
            if (o instanceof Video) {
                Video vv = (Video) o;
                v.addAll(vv.frames);
                done = vv.done;
                file = vv.file;
                status("High speed 240 fps", "Decoding: " + v.size() + " frames");
            } else if (o instanceof Err) errors.add(((Err) o).msg);
        }
        long decMs = System.currentTimeMillis() - end + 90_000;
        cam.setAutoExposure(0, false);
        if (!done) { row(s, "decode", "no result"); checkErrors(s); state(s, "fail"); return false; }
        double dur = v.size() < 2 ? 0 : (v.get(v.size() - 1).tNs - v.get(0).tNs) / 1e9;
        double fps = fps(v);
        int tg = tsGaps(v, 240);
        double maxDt = 0, minDt = 1e9;
        for (int i = 1; i < v.size(); i++) {
            double d = (v.get(i).tNs - v.get(i - 1).tNs) / 1e6;
            maxDt = Math.max(maxDt, d);
            minDt = Math.min(minDt, d);
        }
        long size = file == null ? 0 : new File(file).length();
        row(s, "video", (file == null ? "?" : new File(file).getName()) + ", " + f1(size / 1e6) + " MB, recorded "
            + f2(recS) + " s (wall clock)");
        row(s, "decoded frames", v.size() + " in " + f2(dur) + " s = " + f2(fps) + " fps (decode " + decMs + " ms)");
        row(s, "frame spacing", "min " + f2(minDt) + " ms, max " + f2(maxDt) + " ms, gaps " + tg);
        Frame lv = last(v);
        if (lv != null) row(s, "ROI r / g / b", rgb(lv) + ", exposure " + f3(lv.exposureNs / 1e6) + " ms ISO " + lv.iso);
        boolean ok = Math.abs(fps - 240) < 4 && tg == 0 && v.size() >= 0.9 * recS * 240 && checkErrors(s);
        state(s, ok ? "pass" : "fail");
        return ok;
    }
}
