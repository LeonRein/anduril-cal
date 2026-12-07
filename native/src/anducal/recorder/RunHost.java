// Wiring between the run logic (anducal.core.RunController) and the Android layer.
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Threads: the run logic lives on ONE thread ("run"): start(), stop() and every CameraPort.Events
// callback are posted there; the camera / GL / decode threads never call it directly. The run
// logic gets a CameraPort proxy whose setEvents() installs its listener behind that marshalling.
// Its RunUi calls are passed on to the UI thread.
package anducal.recorder;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.util.Log;

import java.io.IOException;
import java.io.Writer;
import java.util.List;

import anducal.core.CameraPort;
import anducal.core.RunController;
import anducal.core.RunFile;
import anducal.core.RunUi;
import anducal.core.Storage;

final class RunHost {
    private static final String TAG = "anducal.run";

    /** UI-thread callbacks: the RunUi calls plus what the host itself knows */
    interface Ui extends RunUi {
        void folder(String name);
        void cameraInfo(String info);
        void cameraError(String message);
        /** the run logic's listen diagnostic (null: none), about 5 times a second */
        void diagnostic(String text);
    }

    private final Context ctx;
    private final CameraController cam;
    private final RunFiles.Run run;
    private final Ui ui;
    private final LiveFrames live;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final HandlerThread thread = new HandlerThread("run");
    private Handler h;
    private volatile CameraPort.Events target;     // the run logic, called on the run thread only
    private final ResultStorage storage;
    private RunController controller;             // lives on the run thread
    private volatile boolean running;
    private final FrameTrace trace = new FrameTrace();

    RunHost(Context c, CameraController cam, RunFiles.Run run, Ui ui, LiveFrames live) {
        this.ctx = c.getApplicationContext();
        this.cam = cam;
        this.run = run;
        this.ui = ui;
        this.live = live;
        this.storage = new ResultStorage(ctx);
    }

    boolean running() { return running; }

    String folder() { return storage.folder(); }

    void start() {
        thread.start();
        h = new Handler(thread.getLooper());
        cam.setEvents(events);
        running = true;
        h.post(() -> {
            try {
                RunController rc = new RunController(RunFile.parse(run.json), port, uiOnMain, storageNotify,
                    appVersion(), device());
                controller = rc;
                target = rc;
                rc.start();
                h.postDelayed(poll, 200);
            } catch (Exception e) {
                Log.e(TAG, "start", e);
                uiOnMain.status("Could not start the run", String.valueOf(e.getMessage()));
                uiOnMain.finished(false, "Start failed: " + e);
            }
        });
    }

    /** stop the run (the run logic saves what it has) */
    void stop() {
        if (h == null) return;
        h.post(() -> {
            if (controller != null) controller.stop();
            running = false;
            writeTrace("stop");
        });
    }

    private volatile boolean traceWritten;

    /** write trace.json into the result folder (once), on a background thread */
    private void writeTrace(String why) {
        if (traceWritten || storage.folder() == null) return;
        traceWritten = true;
        new Thread(() -> {
            try (Writer w = storage.text("trace.json")) {
                trace.write(w);
            } catch (Exception e) {
                Log.e(TAG, "trace", e);
            }
        }, "trace").start();
    }

    /** after stop(): end the run thread */
    void release() {
        cam.setEvents(null);
        if (h != null) h.post(thread::quitSafely);
    }

    // ---- listen diagnostic: polled on the run thread, shown on the UI thread ----

    private final Runnable poll = new Runnable() {
        @Override public void run() {
            if (!running || controller == null) return;
            String d;
            try {
                d = controller.listenDiagnostic();
            } catch (RuntimeException e) {
                d = "diagnostic failed: " + e;
            }
            final String text = d;
            main.post(() -> ui.diagnostic(text));
            h.postDelayed(this, 200);
        }
    };

    String appVersion() {
        try {
            PackageInfo pi = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return "native-" + pi.versionName;
        } catch (Exception e) {
            return "native";
        }
    }

    static String device() {
        return Build.MANUFACTURER + " " + Build.MODEL + " (Android " + Build.VERSION.RELEASE + ")";
    }

    // ---- camera events: tee to the live view, then marshal to the run thread ----

    private final CameraPort.Events events = new CameraPort.Events() {
        @Override public void onModeReady(CameraPort.Mode mode, String info) {
            trace.event("modeReady " + mode + " " + info);
            main.post(() -> ui.cameraInfo(info));
            post(() -> { CameraPort.Events t = target; if (t != null) t.onModeReady(mode, info); });
        }
        @Override public void onFrame(CameraPort.Frame f) {
            live.add(f);
            trace.frame(f);
            post(() -> { CameraPort.Events t = target; if (t != null) t.onFrame(f); });
        }
        @Override public void onVideoFrames(List<CameraPort.Frame> frames, boolean done, String videoFile) {
            post(() -> { CameraPort.Events t = target; if (t != null) t.onVideoFrames(frames, done, videoFile); });
        }
        @Override public void onCameraError(String message) {
            trace.event("cameraError " + message);
            main.post(() -> ui.cameraError(message));
            post(() -> { CameraPort.Events t = target; if (t != null) t.onCameraError(message); });
        }
    };

    private void post(Runnable r) {
        Handler hh = h;
        if (hh != null) hh.post(r);
    }

    /** what the run logic sees as its camera: the controller, with setEvents() behind the marshalling */
    final CameraPort port = new CameraPort() {
        @Override public void setEvents(Events e) { target = e; }
        @Override public void configure(Mode mode) { trace.configure(mode); cam.configure(mode); }
        @Override public void setManualExposure(long exposureNs, int iso) {
            trace.event("manual " + exposureNs + " ns ISO " + iso);
            cam.setManualExposure(exposureNs, iso);
        }
        @Override public void setAutoExposure(int compensationSteps, boolean lock) {
            trace.event("auto " + compensationSteps + (lock ? " lock" : ""));
            cam.setAutoExposure(compensationSteps, lock);
        }
        @Override public long minExposureNs() { return cam.minExposureNs(); }
        @Override public long maxExposureNs(int fps) { return cam.maxExposureNs(fps); }
        @Override public int minIso() { return cam.minIso(); }
        @Override public int maxIso() { return cam.maxIso(); }
        @Override public double aeStepEv() { return cam.aeStepEv(); }
        @Override public java.util.Map<String, Object> cameraFacts() { return cam.cameraFacts(); }
        @Override public void startVideo(String name) { cam.startVideo(name); }
        @Override public void stopVideo() { cam.stopVideo(); }
        @Override public void close() { /* the activity owns the camera */ }
    };

    // ---- RunUi: from the run thread to the UI thread ----

    final RunUi uiOnMain = new RunUi() {
        @Override public void status(String headline, String detail) {
            trace.event("status " + headline + " | " + detail);
            main.post(() -> ui.status(headline, detail));
        }
        @Override public void progress(int section, String name, String phase, double fraction) {
            main.post(() -> ui.progress(section, name, phase, fraction));
        }
        @Override public void note(String text) {
            trace.event("note " + text);
            main.post(() -> ui.note(text));
        }
        @Override public void finished(boolean ok, String summary) {
            running = false;
            trace.event("finished " + ok + " " + summary);
            writeTrace("finished");
            main.post(() -> ui.finished(ok, summary));
        }
    };

    /** the storage, telling the UI the folder name */
    final Storage storageNotify = new Storage() {
        @Override public String newFolder(String name) throws IOException {
            String f = storage.newFolder(name);
            main.post(() -> ui.folder(f));
            return f;
        }
        @Override public Writer text(String fileName) throws IOException { return storage.text(fileName); }
        @Override public void keepVideo(String videoFile, String fileName) throws IOException {
            storage.keepVideo(videoFile, fileName);
        }
    };
}
