// The state machine of one run (docs/RUNS.md): listen for each section's header, set the camera up in
// the setup window, record the section through its end sync, save it, listen for the next one.
//
// Threading: every call into the controller (start, stop and all CameraPort.Events callbacks) must
// come on ONE thread; the controller never blocks it (file writing is the only slow part: a few
// hundred ms for a long hs section). Time comes only from the frames' sensor timestamps.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.io.IOException;
import java.io.Writer;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public final class RunController implements CameraPort.Events {
    public static final int LISTEN_FPS = 30;

    private enum State { IDLE, LISTEN, SECTION, VIDEO_WAIT, DONE }
    private enum Phase { SETUP, SYNC_START, BODY, END_SYNC, TAIL }

    private final RunFile run;
    private final CameraPort cam;
    private final RunUi ui;
    private final Storage store;
    private final String appVersion, device;

    private State state = State.IDLE;
    private String folder;
    private String runStartedAt;
    private CameraPort.Mode awaiting;          // configure() sent, onModeReady not yet
    private String modeInfo = "";
    private Map<String, Object> cameraFacts;    // CameraPort.cameraFacts() (colour matrices etc.), once the camera is open
    private int expected;                      // index of the next section
    private final String[] status;             // per section: null, ok, timeout, missed, stopped, error, ...
    private final String[] files, videos;
    private final List<List<String>> secNotes = new ArrayList<>();
    private final List<Map<String, Object>> headers = new ArrayList<>();
    private final List<String> runNotes = new ArrayList<>();

    // listening
    private HeaderDecoder decoder;
    private long listenStartNs = Long.MIN_VALUE;
    private boolean listenWarned, prompted;
    private double hintL = -1;                 // rough linear level of the header pulses (listen mode)
    private long lastWrongHeaderNs = Long.MIN_VALUE;
    // listen diagnostics: the last 90 s of listen frames and the decoder's events (listen-<n>.json)
    private final ListenRing ring = new ListenRing();
    private int listenCount;
    private long listenWrittenNs = Long.MIN_VALUE;
    private final List<String> listenFiles = new ArrayList<>();
    // frames arriving while waiting for onModeReady (it may be missed): assume ready after 3 s of them
    private long awaitFirstNs = Long.MIN_VALUE;

    // the section being recorded, and an hs section whose video is being decoded
    private Sec cur, pendingVideo;

    public RunController(RunFile run, CameraPort cam, RunUi ui, Storage store, String appVersion, String device) {
        this.run = run;
        this.cam = cam;
        this.ui = ui;
        this.store = store;
        this.appVersion = appVersion;
        this.device = device;
        int n = run.sections.size();
        status = new String[n];
        files = new String[n];
        videos = new String[n];
        for (int k = 0; k < n; k++) secNotes.add(new ArrayList<String>());
    }

    // ---------------- public API ----------------

    public void start() {
        if (state != State.IDLE) return;
        runStartedAt = isoNow();
        try {
            folder = store.newFolder(run.name + "_" + new SimpleDateFormat("yyyy-MM-dd'T'HH-mm-ss", Locale.ROOT).format(new Date()));
        } catch (IOException e) {
            state = State.DONE;
            ui.finished(false, "Cannot create the result folder: " + e.getMessage());
            return;
        }
        ui.note("run " + run.name + " (" + run.title + "), hash " + run.hash + ", folder " + folder);
        listen(0);
    }

    /** stop at any time: saves what was recorded and ends the run */
    public void stop() {
        if (state == State.DONE || state == State.IDLE) {
            if (state == State.IDLE) { state = State.DONE; ui.finished(false, "stopped"); }
            return;
        }
        if (cur != null) {
            Sec c = cur;
            cur = null;
            if (c.hs && c.videoStarted) cam.stopVideo();
            c.stopReason = "stopped";
            c.note("stopped by the user");
            if (c.hs) c.note("stopped before the video was decoded: samples from the live frames");
            writeSection(c, "stopped");
        }
        if (pendingVideo != null) {
            Sec c = pendingVideo;
            pendingVideo = null;
            c.note("stopped before the video was decoded: samples from the live frames");
            writeSection(c, c.statusIfDone);
        }
        finishRun(false, "stopped by the user");
    }

    /** a short state description (for logs / the UI) */
    public String describe() {
        if (state == State.SECTION && cur != null) return "section " + cur.s.index + " " + cur.phase;
        return state.toString().toLowerCase(Locale.ROOT) + (state == State.LISTEN ? " for section " + expected : "");
    }

    public boolean isFinished() { return state == State.DONE; }
    public String folder() { return folder; }

    // ---------------- camera events ----------------

    @Override
    public void onModeReady(CameraPort.Mode mode, String info) {
        if (state == State.DONE) return;
        if (awaiting == null || !awaiting.kind.equals(mode.kind)) {
            ui.note("camera mode " + mode + " ready, but " + awaiting + " was asked for (ignored)");
            return;
        }
        awaiting = null;
        modeInfo = info == null ? "" : info;
        if (cameraFacts == null) {
            try {
                Map<String, Object> cf = cam.cameraFacts();
                cameraFacts = cf != null ? cf : new LinkedHashMap<String, Object>();
            } catch (RuntimeException e) {
                cameraFacts = new LinkedHashMap<String, Object>();
                ui.note("cameraFacts: " + e);
            }
        }
        if (state == State.LISTEN) {
            ring.event(-1L, "mode ready", "mode", mode.toString(), "info", modeInfo);
            cam.setAutoExposure(0, false);      // (a guard: never listen with an exposure locked by an hs section)
            decoder.reset();
            listenStartNs = Long.MIN_VALUE;
            prompt();
        } else if (state == State.SECTION && cur != null) {
            cur.modeReady(info);
        }
    }

    @Override
    public void onFrame(CameraPort.Frame f) {
        if (state == State.DONE) return;
        if (awaiting != null) {
            if (awaitFirstNs == Long.MIN_VALUE || f.tNs < awaitFirstNs) awaitFirstNs = f.tNs;
            if (f.tNs - awaitFirstNs < 3_000_000_000L) return;
            // frames keep coming but onModeReady did not: the mode is assumed ready
            String m = "no onModeReady for " + awaiting + " after 3 s of frames: assumed ready";
            runNotes.add(m);
            ui.note(m);
            if (state == State.LISTEN) ring.event(f.tNs, "mode assumed ready", "mode", awaiting.toString());
            onModeReady(awaiting, "(assumed)");
        }
        switch (state) {
            case LISTEN: listenFrame(f); break;
            case SECTION: if (cur != null) cur.frame(f); break;
            case VIDEO_WAIT: videoWaitFrame(f); break;
            default: break;
        }
    }

    @Override
    public void onVideoFrames(List<CameraPort.Frame> frames, boolean done, String videoFile) {
        Sec c = pendingVideo;
        if (c == null || state == State.DONE) return;
        if (frames != null) c.video.addAll(frames);
        if (!done) return;
        pendingVideo = null;
        c.videoFile = videoFile;
        if (c.video.isEmpty()) c.note("the decoded video has no frames: samples from the live frames");
        writeSection(c, c.statusIfDone);
        if (videoFile != null) {
            String name = c.s.index + "-" + c.s.name + ".mp4";
            try {
                store.keepVideo(videoFile, name);
                videos[c.s.index] = name;
            } catch (IOException e) {
                warn(c.s.index, "could not keep the video: " + e.getMessage());
            }
        }
        if (state == State.VIDEO_WAIT) listen(expected);
        else if (state == State.LISTEN && !prompted && awaiting == null) prompt();
    }

    @Override
    public void onCameraError(String message) {
        if (state == State.DONE) return;
        ui.note("camera error: " + message);
        if (cur != null) {
            Sec c = cur;
            cur = null;
            c.note("camera error: " + message);
            c.stopReason = "error";
            writeSection(c, "error");
        }
        if (pendingVideo != null) {
            Sec c = pendingVideo;
            pendingVideo = null;
            c.note("camera error before the video was decoded: " + message);
            writeSection(c, c.statusIfDone);
        }
        finishRun(false, "Camera error: " + message);
    }

    // ---------------- listening ----------------

    private void listen(int index) {
        expected = index;
        if (index >= run.sections.size()) {
            if (pendingVideo == null) finishRun(true, null);
            else state = State.VIDEO_WAIT;
            return;
        }
        state = State.LISTEN;
        listenCount++;
        ring.clear();
        listenWrittenNs = Long.MIN_VALUE;
        ring.event(-1L, "listen", "section", index);
        if (decoder == null) decoder = new HeaderDecoder(run.protocol, run.tickHzNominal);
        decoder.reset();
        listenStartNs = Long.MIN_VALUE;
        listenWarned = false;
        prompted = false;
        hintL = -1;
        litSinceNs = Long.MIN_VALUE;
        readingNs = Long.MIN_VALUE;
        aimShown = false;
        configure(new CameraPort.Mode(CameraPort.Mode.LISTEN, LISTEN_FPS, 0));
        RunFile.Section s = run.sections.get(index);
        ui.progress(index, s.name, "wait", 0);
        ui.status("Preparing the camera", "");
    }

    private void prompt() {
        RunFile.Section s = run.sections.get(expected);
        if (pendingVideo != null && s.waitBefore) {
            ui.status("Saving the video …", "");
            return;
        }
        prompted = true;
        showPrompt();
        ui.progress(expected, s.name, "header", 0);
    }

    /** the short, action-oriented prompt for the section we listen for */
    private void showPrompt() {
        RunFile.Section s = run.sections.get(expected);
        if (expected == 0 && !anyHeaderSeen()) {
            ui.status("Press " + run.button + " on the light", s.setup);
        } else if (s.waitBefore) {
            ui.status("Set up, then click the light once", s.setup);
        } else {
            ui.status("Waiting for the light", "Section " + (expected + 1) + " of " + run.sections.size() + ": " + s.title + ".");
        }
        aimShown = false;
    }

    private boolean anyHeaderSeen() {
        for (Map<String, Object> h : headers) if (Boolean.TRUE.equals(h.get("accepted"))) return true;
        return false;
    }

    private void listenFrame(CameraPort.Frame f) {
        if (listenStartNs == Long.MIN_VALUE) {
            listenStartNs = f.tNs;
            listenWrittenNs = f.tNs;
        }
        HeaderDecoder.Result r = decoder.feed(f);
        lastListenFrame = f;
        ring.add(f, decoder);
        for (Map<String, Object> e : decoder.drainEvents()) ring.event(e);
        // (not while a code is being read: the file would end in the middle of it)
        if (r == null && f.tNs - listenWrittenNs >= 60_000_000_000L && !decoder.lockedToStartMark()) {
            listenWrittenNs = f.tNs;
            writeListen("no header after " + Math.round((f.tNs - listenStartNs) / 1e9) + " s of listening");
        }
        if (decoder.state() == 1 && f.peak > 0.05 && f.peak < 0.95 && f.exposureNs > 0) {
            // tone mapped -> roughly linear (sRGB-like curve); only a start value for the RAW search
            double x = f.exposureNs / 1e6 * (f.iso > 0 ? f.iso : 100) / 100.0;
            hintL = Math.pow(f.peak, 2.2) / x;
        }
        if (r != null) {
            header(r);
            return;
        }
        if (!prompted) return;
        // the light steadily on before its code (aim_ticks): help aiming
        if (decoder.lightOn()) {
            offSinceNs = Long.MIN_VALUE;
            if (litSinceNs == Long.MIN_VALUE) litSinceNs = f.tNs;
            if (!aimShown && f.tNs - litSinceNs > 1_500_000_000L && !decoder.lockedToStartMark()) {
                aimShown = true;
                ui.status("Aim: put the light spot into the square", "The light shows its code next.");
            }
        } else {
            litSinceNs = Long.MIN_VALUE;
            if (offSinceNs == Long.MIN_VALUE) offSinceNs = f.tNs;
            if (aimShown && f.tNs - offSinceNs >= 300_000_000L) {
                aimShown = false;
                readingNs = f.tNs;
                ui.status("Reading the light's code", "Keep everything still.");
            }
        }
        if (readingNs != Long.MIN_VALUE && f.tNs - readingNs > 12_000_000_000L) {
            readingNs = Long.MIN_VALUE;
            showPrompt();          // no code after the aiming: back to the prompt
        }
        double waited = (f.tNs - listenStartNs) / 1e9;
        RunFile.Section s = run.sections.get(expected);
        boolean started = expected > 0 || anyHeaderSeen();
        if (!started) return;    // the user starts the run when ready
        if (s.waitBefore) {
            if (waited > 10.5 * 60 + 30) {
                warn(expected, "no header for section " + expected + " (" + s.name + ") within 11 min: the light stops waiting after 10 min");
                finishRun(false, "No header for section " + (expected + 1) + " (" + s.title + "): the light gave up waiting (10 min).");
            }
            return;
        }
        if (waited > 20 && !listenWarned) {
            listenWarned = true;
            String m = "No header for section " + (expected + 1) + " (" + s.title + ") yet: is the light in view of the camera?";
            warn(expected, m);
            ui.status("Light not seen: is it in the square?", "It plays its code by itself; do not click it.");
        }
        // give up when the light must have finished everything up to the next waiting section
        double rest = 0;
        for (int k = expected; k < run.sections.size(); k++) {
            RunFile.Section x = run.sections.get(k);
            if (k > expected && x.waitBefore) break;
            rest += (x.headerTicks + x.totalTicks + x.trailerTicks) / run.tickHzNominal;
        }
        if (waited > rest * 1.07 + 30) {
            warn(expected, "no header for section " + expected + " (" + s.name + ")");
            finishRun(false, "No header for section " + (expected + 1) + " (" + s.title + ") within " + Math.round(waited)
                    + " s: the camera did not see the light's code (light in view? room dark enough?).");
        }
    }

    private void header(HeaderDecoder.Result r) {
        Map<String, Object> h = new LinkedHashMap<>();
        h.put("endNs", r.endNs);
        h.put("run", r.run);
        h.put("section", r.section);
        h.put("hash8", r.hash8);
        h.put("tickHz", r.tickHz);
        h.put("accepted", false);
        headers.add(h);
        ui.note("header: " + r);
        String why = null;
        if (r.run != run.run) {
            why = "The light plays run " + r.run + ", not run " + run.run + " (" + run.name + ")";
            h.put("problem", "wrong run");
        } else if (r.hash8 != run.hash8) {
            why = "The light's run " + r.run + " is a different version (hash8 " + r.hash8 + ", run file " + run.hash8
                    + "): firmware and run file do not match";
            h.put("problem", "wrong hash");
        } else if (r.section >= run.sections.size()) {
            why = "The light plays section " + r.section + ", the run file has only " + run.sections.size();
            h.put("problem", "unknown section");
        } else if (r.section < expected) {
            why = "Header of section " + r.section + " again (already done), ignored";
            h.put("problem", "old section");
        }
        if (why != null) {
            runNotes.add(why);
            ui.note(why);
            if (lastWrongHeaderNs == Long.MIN_VALUE || r.endNs - lastWrongHeaderNs > 5e9)
                ui.status(h.get("problem").equals("wrong hash") ? "Firmware and app do not match" : "Wrong run on the light",
                        why.length() > 90 ? why.substring(0, 90) + "…" : why + ".");
            lastWrongHeaderNs = r.endNs;
            ring.event(r.endNs, "header rejected", "why", why);
            writeListen("header rejected: " + why);
            return;
        }
        if (r.section > expected) {
            for (int k = expected; k < r.section; k++) {
                status[k] = "missed";
                warn(k, "section " + k + " (" + run.sections.get(k).name + ") missed: its header was not seen");
            }
        }
        h.put("accepted", true);
        startSection(r);
    }

    // ---------------- sections ----------------

    private void startSection(HeaderDecoder.Result r) {
        RunFile.Section s = run.sections.get(r.section);
        expected = r.section;
        cur = new Sec(s, r, hintL);
        state = State.SECTION;
        configure(s.camera.toMode());
        ui.progress(s.index, s.name, "setup", 0);
        ui.status("Measuring — keep everything still", "Section " + (s.index + 1) + " of " + run.sections.size() + ": " + s.title + ".");
    }

    private void configure(CameraPort.Mode m) {
        awaiting = m;
        awaitFirstNs = Long.MIN_VALUE;
        cam.configure(m);
    }

    /** the section's recording is over (end sync, timeout) */
    private void sectionDone(Sec c, String reason) {
        cur = null;
        c.stopReason = reason;
        String st = "complete".equals(reason) ? "ok" : reason;
        int next = c.s.index + 1;
        expected = next;
        if (c.hs) {
            c.statusIfDone = st;
            if (c.videoStarted) cam.stopVideo();
            if (!c.videoStarted) {
                writeSection(c, st);
                listen(next);
                return;
            }
            pendingVideo = c;
            c.videoWaitStartNs = c.lastNs;
            ui.progress(c.s.index, c.s.name, "save", 0);
            boolean nextWaits = next >= run.sections.size() || run.sections.get(next).waitBefore;
            if (nextWaits) {
                state = State.VIDEO_WAIT;
                ui.status("Saving the video …", "");
            } else {
                listen(next);     // the light goes on by itself: listen while the video is decoded
            }
            return;
        }
        writeSection(c, st);
        listen(next);
    }

    private void videoWaitFrame(CameraPort.Frame f) {
        Sec c = pendingVideo;
        if (c == null) { listen(expected); return; }
        double limit = Math.max(60, 2 * c.s.durationS(run.tickHzNominal));
        if ((f.tNs - c.videoWaitStartNs) / 1e9 > limit) {
            pendingVideo = null;
            c.note("the decoded video did not arrive within " + Math.round(limit) + " s: samples from the live frames");
            writeSection(c, c.statusIfDone);
            listen(expected);
        }
    }

    private void warn(int section, String text) {
        if (section >= 0 && section < secNotes.size()) secNotes.get(section).add(text);
        else runNotes.add(text);
        ui.note(text);
    }

    // ---------------- writing ----------------

    private void writeSection(Sec c, String st) {
        int i = c.s.index;
        status[i] = st;
        String name = i + "-" + c.s.name + ".json";
        ui.progress(i, c.s.name, "save", 1);
        try {
            Writer w = store.text(name);
            try {
                c.write(w);
            } finally {
                w.close();
            }
            files[i] = name;
        } catch (IOException e) {
            status[i] = "write-error";
            warn(i, "could not write " + name + ": " + e.getMessage());
        }
        secNotes.get(i).addAll(0, c.notes);
        ui.note("saved " + name + " (" + c.sampleCount() + " samples, " + st + ")");
    }

    /** listen-<n>.json: the last 90 s of listen frames and the decoder's log (overwritten within one listen) */
    private void writeListen(String reason) {
        String name = "listen-" + listenCount + ".json";
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("format", "anduril-cal-listen");
        m.put("version", 1);
        m.put("run", Json.map("name", run.name, "run", run.run, "hash8", run.hash8));
        m.put("expectedSection", expected);
        m.put("listen", listenCount);
        m.put("reason", reason);
        m.put("writtenAt", isoNow());
        m.put("appVersion", appVersion);
        m.put("device", device);
        m.put("modeInfo", modeInfo);
        m.put("modeReady", awaiting == null);
        m.put("decoder", Json.map("diagnostic", decoder.diagnostic(), "crcErrors", decoder.crcErrors(),
                "decoded", decoder.decodedCount(), "lastProblem", decoder.lastProblem(), "exposureLag", decoder.exposureLag(),
                "darkRoom", decoder.darkRoom(), "noise", decoder.noise()));
        try {
            Writer w = store.text(name);
            try {
                ring.write(w, m);
            } finally {
                w.close();
            }
            if (!listenFiles.contains(name)) listenFiles.add(name);
            ui.note("wrote " + name + " (" + reason + ")");
        } catch (IOException e) {
            ui.note("could not write " + name + ": " + e.getMessage());
        }
    }

    /** a one-line diagnostic of the header listening (for the UI to poll); describe() when not listening */
    public String listenDiagnostic() {
        if (state != State.LISTEN || decoder == null) return describe();
        if (awaiting != null) return "waiting for the camera (" + awaiting + ")";
        StringBuilder sb = new StringBuilder(decoder.diagnostic());
        if (lastListenFrame != null) {
            sb.append(String.format(Locale.ROOT, ", exp %.1f ms ISO %d", lastListenFrame.exposureNs / 1e6, lastListenFrame.iso));
        }
        sb.append(", frames ").append(ring.frames());
        return sb.toString();
    }

    private CameraPort.Frame lastListenFrame;
    private long litSinceNs = Long.MIN_VALUE, offSinceNs = Long.MIN_VALUE;
    private boolean aimShown;
    private long readingNs = Long.MIN_VALUE;

    private void finishRun(boolean ok, String failure) {
        if (state == State.DONE) return;
        if (state == State.LISTEN && ring.frames() > 0) writeListen(failure != null ? failure : "run ended while listening");
        state = State.DONE;
        int good = 0;
        for (String s : status) if ("ok".equals(s)) good++;
        boolean all = ok && good == run.sections.size();
        StringBuilder sum = new StringBuilder();
        if (failure != null) sum.append(failure).append(" ");
        sum.append(good).append(" of ").append(run.sections.size()).append(" sections recorded");
        for (int k = 0; k < status.length; k++)
            if (status[k] != null && !"ok".equals(status[k])) sum.append("; ").append(run.sections.get(k).name).append(": ").append(status[k]);
        sum.append(". Folder: ").append(folder);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("format", "anduril-cal-run-result");
        m.put("version", 1);
        m.put("name", run.name);
        m.put("run", run.run);
        m.put("title", run.title);
        m.put("hash", run.hash);
        m.put("hash8", run.hash8);
        m.put("appVersion", appVersion);
        m.put("device", device);
        m.put("startedAt", runStartedAt);
        m.put("finishedAt", isoNow());
        m.put("ok", all);
        m.put("summary", sum.toString());
        Map<String, Object> caps = new LinkedHashMap<>();
        caps.put("minExposureNs", cam.minExposureNs());
        Map<String, Object> maxe = new LinkedHashMap<>();
        maxe.put(String.valueOf(LISTEN_FPS), cam.maxExposureNs(LISTEN_FPS));
        for (RunFile.Section s : run.sections) maxe.put(String.valueOf(s.camera.fps), cam.maxExposureNs(s.camera.fps));
        caps.put("maxExposureNs", maxe);
        caps.put("minIso", cam.minIso());
        caps.put("maxIso", cam.maxIso());
        caps.put("aeStepEv", cam.aeStepEv());
        caps.put("info", modeInfo);
        m.put("camera", caps);
        m.put("cameraFacts", cameraFacts == null || cameraFacts.isEmpty() ? null : cameraFacts);
        List<Object> secs = new ArrayList<>();
        for (int k = 0; k < run.sections.size(); k++) {
            RunFile.Section s = run.sections.get(k);
            secs.add(Json.map("index", k, "name", s.name, "file", files[k], "video", videos[k],
                    "status", status[k] == null ? "not-recorded" : status[k], "notes", secNotes.get(k)));
        }
        m.put("sections", secs);
        m.put("headers", headers);
        m.put("listenFiles", listenFiles);
        m.put("notes", runNotes);
        try {
            Writer w = store.text("run.json");
            try {
                w.write(Json.write(m, 1));
                w.write("\n");
            } finally {
                w.close();
            }
        } catch (IOException e) {
            ui.note("could not write run.json: " + e.getMessage());
        }
        ui.progress(-1, run.name, "done", 1);
        ui.status(all ? "Run finished" : "Run ended", good + " of " + run.sections.size() + " sections recorded.");
        ui.finished(all, sum.toString());
    }

    private static String isoNow() {
        return new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssZ", Locale.ROOT).format(new Date());
    }

    // ---------------- one section ----------------

    private final class Sec {
        final RunFile.Section s;
        final HeaderDecoder.Result header;
        final SectionClock clock;
        final boolean hs;
        final Samples live = new Samples();
        final List<CameraPort.Frame> video = new ArrayList<>();
        final List<String> notes = new ArrayList<>();
        final List<Map<String, Object>> aeLog = new ArrayList<>();
        final List<Map<String, Object>> changes = new ArrayList<>();
        final List<Map<String, Object>> gapLog = new ArrayList<>();
        final String startedAt = isoNow();
        final ExposurePlanner planner;
        final ExposurePlanner.Hs ae;
        final double hint;
        String cameraInfo = "";
        String videoFile, stopReason, statusIfDone;
        boolean modeReady, videoStarted;
        long baseNs = Long.MIN_VALUE, lastNs, lockedNs = Long.MIN_VALUE, endNs = Long.MIN_VALUE, videoWaitStartNs;
        Phase phase = Phase.SETUP;
        int gapCount, flashes, anchorsUsed, anchorsRejected;
        double refL = Double.NaN, darkL = 0;
        final LitTracker lit = new LitTracker();
        boolean afterGap;
        long lastProgressNs = Long.MIN_VALUE;
        long pendingClipNs = Long.MIN_VALUE;

        Sec(RunFile.Section s, HeaderDecoder.Result h, double hintL) {
            this.s = s;
            this.header = h;
            this.hint = hintL;
            clock = new SectionClock(run.tickHzNominal, h, run.protocol);
            hs = s.camera.isHs();
            ExposurePlanner.Limits lim = ExposurePlanner.Limits.of(cam, s.camera.fps);
            planner = hs ? null : new ExposurePlanner(s, lim);
            ae = hs ? new ExposurePlanner.Hs(lim.aeStepEv, cam.minAeCompensationSteps(), cam.maxAeCompensationSteps()) : null;
        }

        void note(String t) { notes.add(t); ui.note(s.name + ": " + t); }

        int sampleCount() { return hs && !video.isEmpty() ? video.size() : live.n; }

        void modeReady(String info) {
            modeReady = true;
            cameraInfo = info == null ? "" : info;
        }

        double ms(long tNs) { return (tNs - baseNs) / 1e6; }

        void setManual(ExposurePlanner.Setting st, String reason, int group, long tNs) {
            cam.setManualExposure(st.exposureNs, st.iso);
            if (planner != null && planner.planned()) planner.applied(st);
            Map<String, Object> m = Json.map("t", ms(tNs), "exposureMs", st.exposureNs / 1e6, "iso", st.iso, "reason", reason);
            if (group >= 0) m.put("group", group);
            if ("setup".equals(reason) || "plan".equals(reason)) {
                m.put("phase", "setup");
                aeLog.add(m);
            }
            if (!"setup".equals(reason)) changes.add(m);
        }

        // ---- per frame ----

        void frame(CameraPort.Frame f) {
            if (!modeReady) return;
            if (baseNs == Long.MIN_VALUE) {
                baseNs = f.tNs;
                start(f);
            }
            lastNs = f.tNs;
            live.add(f);
            double tick = clock.tick(f.tNs);
            if (lastProgressNs == Long.MIN_VALUE || f.tNs - lastProgressNs > 500000000L) {
                lastProgressNs = f.tNs;
                ui.progress(s.index, s.name, phase == Phase.SETUP ? "setup" : "measure", Math.max(0, Math.min(1, tick / s.totalTicks)));
            }
            // timeout: expected duration x 1.07 + 3 s after the start of the setup window
            double limit = s.totalTicks / run.tickHzNominal * 1.07 + 3;
            if ((f.tNs - clock.timeOf(0)) / 1e9 > limit && phase != Phase.TAIL) {
                note("end sync not seen: stopped after " + Math.round(limit) + " s (timeout)");
                sectionDone(this, "timeout");
                return;
            }
            switch (phase) {
                case SETUP: setup(f, tick); break;
                case SYNC_START: syncStart(f, tick); break;
                case BODY: body(f, tick); break;
                case END_SYNC: endSync(f, tick); break;
                case TAIL:
                    if (f.tNs >= endNs + 500000000L) sectionDone(this, "complete");
                    break;
            }
        }

        void start(CameraPort.Frame f) {
            if (hs) {
                ExposurePlanner.Hs.Command c = ae.start(f.tNs);
                cam.setAutoExposure(c.comp, c.lock);
            } else {
                ExposurePlanner.Setting st = planner.startSetup(hint);
                setManual(st, "setup", -1, f.tNs);
            }
        }

        double xOf(CameraPort.Frame f) {
            if (f.exposureNs <= 0) return 1;
            return f.exposureNs / 1e6 * (f.iso > 0 ? f.iso : 100) / 100.0;
        }

        /** linear level of a frame (peak per ms at ISO 100) */
        double level(CameraPort.Frame f) { return f.peak / xOf(f); }

        /** lit / dark of a frame against `levelL` (the expected level), updates the edge tracker */
        int track(CameraPort.Frame f, double levelL, double frac) {
            double x = xOf(f);
            double l = f.peak / x;
            double floor = (f.linear ? 0.002 : 0.012) / x;
            double thr = darkL + Math.max(floor, frac * levelL);
            // a clipped frame is lit (its level is only a lower bound)
            boolean on = l > thr || f.peak > 0.96 || f.sat > 0.05;
            // dark level: follows down at once, up only very slowly (slowly rising dim steps are not dark)
            if (l < darkL) darkL = Math.max(0, l);
            else if (!on) darkL += 0.002 * (l - darkL);
            return lit.update(f.tNs, f.exposureNs, on);
        }

        void setup(CameraPort.Frame f, double tick) {
            double tol = clock.tolTicks(f.tNs);
            if (hs) {
                ExposurePlanner.Hs.Command c = null;
                if (!ae.locked()) {
                    c = ae.onFrame(f);
                    if (c == null && tick >= s.setupTicks - 1.0 * clock.hz()) c = ae.forceLock(f.tNs);
                    if (c != null) cam.setAutoExposure(c.comp, c.lock);
                    if (ae.locked()) {
                        if (ae.clipsAtMinimum())
                            ui.status("Move the light further away", "Too bright for the camera even at the lowest exposure.");
                        lockedNs = f.tNs;
                        refL = level(f);
                        cam.startVideo(s.index + "-" + s.name);
                        videoStarted = true;
                    }
                }
                if (ae.locked() && tick >= s.setupTicks - tol) {
                    phase = Phase.SYNC_START;
                    ui.progress(s.index, s.name, "measure", tick / s.totalTicks);
                }
                return;
            }
            if (!planner.planned()) {
                ExposurePlanner.Setting st = planner.onSetupFrame(f);
                if (st == null && tick >= s.setupTicks - 0.7 * clock.hz()) st = planner.forcePlan();
                if (st != null) setManual(st, planner.planned() ? "plan" : "setup", planner.planned() ? 0 : -1, f.tNs);
                if (planner.planned()) refL = planner.refL();
                return;
            }
            markLocked(f);
            if (tick >= s.setupTicks - tol) {
                phase = Phase.SYNC_START;
                ui.progress(s.index, s.name, "measure", tick / s.totalTicks);
            }
        }

        void markLocked(CameraPort.Frame f) {
            if (lockedNs == Long.MIN_VALUE && planner != null && planner.current() != null) {
                ExposurePlanner.Setting c = planner.current();
                if (f.exposureNs > 0 && Math.abs(f.exposureNs - c.exposureNs) <= 0.02 * c.exposureNs + 2000) lockedNs = f.tNs;
            }
        }

        void syncStart(CameraPort.Frame f, double tick) {
            markLocked(f);
            int e = track(f, refL, 0.25);
            long seg = lit.prevSegmentNs;
            if (e > 0 && flashes < s.startSyncRises.length) {
                if (clock.anchor(s.startSyncRises[flashes], lit.sinceNs)) anchorsUsed++; else anchorsRejected++;
            } else if (e < 0) {
                if (seg > 0.08e9 && seg < 0.6e9 && flashes < s.startSyncRises.length) {
                    flashes++;
                } else if (seg >= 0.6e9 && flashes == 0) {
                    // the end of the setup window
                    if (clock.anchor(s.setupTicks, lit.sinceNs)) anchorsUsed++; else anchorsRejected++;
                }
                if (flashes == s.startSyncRises.length) {
                    phase = Phase.BODY;
                    lit.reset();
                    return;
                }
            }
            if (tick > s.bodyStartTick + clock.tolTicks(f.tNs)) {
                note("start sync: " + flashes + " of " + s.startSyncRises.length + " flashes seen; measuring by timing");
                phase = Phase.BODY;
                lit.reset();
            }
        }

        void body(CameraPort.Frame f, double tick) {
            markLocked(f);
            int g = gapCount;
            RunFile.Group gr = s.groups.get(g);
            double lvl = planner != null ? planner.groupMaxL(g) : refL * gr.maxExpect / s.ref.expect;
            int e = track(f, lvl, 0.03);
            if (e > 0 && afterGap) {
                afterGap = false;
                int at = riseAnchor(gr);
                if (at >= 0) { if (clock.anchor(at, lit.sinceNs)) anchorsUsed++; else anchorsRejected++; }
            }
            // exposure: clipping inside the group halves it at once
            if (planner != null && tick >= gr.firstTick - clock.tolTicks(f.tNs)) {
                // the step the whole frame lies in (well inside: the clock is good to a frame or two)
                RunFile.Step in = null;
                double expTicks = f.exposureNs / 1e9 * clock.hz();
                RunFile.Step a = s.stepAt(tick), b = s.stepAt(tick + expTicks);
                if (a != null && a == b && tick - a.startTick >= 3 && a.endTick() - (tick + expTicks) >= 3) in = a;
                ExposurePlanner.Setting st = planner.onGroupFrame(g, f, in);
                if (st != null) setManual(st, "clip", g, f.tNs);
            }
            double tol = clock.tolTicks(f.tNs);
            double hz = clock.hz();
            if (!lit.lit && lit.known) {
                double dark = (f.tNs - lit.sinceNs) / 1e9;
                if (dark >= 0.6 && tick >= gr.gapStart + 0.6 * hz - tol && tick <= gr.gapEnd + tol) {
                    gap(f, g, "dark " + Math.round(dark * 1000) + " ms");
                    // the fall into the gap, when the group's last step is bright enough to see it
                    if (fallAnchor(gr)) { if (clock.anchor(gr.gapStart, lit.sinceNs)) anchorsUsed++; else anchorsRejected++; }
                    return;
                }
            }
            if (tick > gr.gapEnd + tol) {
                note("gap after group " + g + " not seen: next group by timing (exposure not changed)");
                gap(f, g, "timing");
            }
        }

        int riseAnchor(RunFile.Group gr) {
            // the first step of the group bright enough to be seen, if all before it are clearly dark
            for (RunFile.Step st : s.steps) {
                if (st.group != gr.group || st.startTick < gr.firstTick || "gap".equals(st.tag)) continue;
                if (st.expect >= 0.06 * gr.maxExpect) return st.startTick;
                if (st.expect > 0.015 * gr.maxExpect) return -1;
            }
            return -1;
        }

        boolean fallAnchor(RunFile.Group gr) {
            RunFile.Step last = s.stepAt(gr.endTick - 1);
            return last != null && last.expect >= 0.06 * gr.maxExpect;
        }

        void gap(CameraPort.Frame f, int g, String how) {
            gapLog.add(Json.map("group", g, "t", ms(f.tNs), "tick", clock.tick(f.tNs), "how", how));
            if (planner != null) planner.endGroup(g);
            gapCount = g + 1;
            afterGap = true;
            if (gapCount < s.groups.size()) {
                if (planner != null && !"timing".equals(how)) setManual(planner.setting(gapCount), "gap", gapCount, f.tNs);
                else if (planner != null) planner.setting(gapCount);
            } else {
                phase = Phase.END_SYNC;
                flashes = 0;
                lit.reset();
            }
        }

        void endSync(CameraPort.Frame f, double tick) {
            int e = track(f, refL, 0.25);
            double tol = clock.tolTicks(f.tNs);
            if (e > 0) {
                long darkBefore = lit.prevSegmentNs;
                double riseTick = clock.tick(lit.sinceNs);
                if (flashes == 0) {
                    boolean longDark = darkBefore < 0 || darkBefore >= 0.75e9;
                    if (!longDark || riseTick < s.endSyncRises[0] - tol) {
                        pendingRise = false;
                        return;
                    }
                }
                pendingRise = true;
            } else if (e < 0 && pendingRise) {
                pendingRise = false;
                long on = lit.prevSegmentNs;
                if (on > 0.08e9 && on < 0.6e9) {
                    flashes++;
                    if (flashes == s.endSyncRises.length) {
                        endNs = lit.sinceNs;
                        phase = Phase.TAIL;
                    }
                } else {
                    flashes = 0;
                }
            }
        }

        boolean pendingRise;

        // ---- output ----

        void write(Writer w) throws IOException {
            boolean useVideo = hs && !video.isEmpty();
            Samples smp = live;
            if (useVideo) {
                smp = new Samples();
                for (CameraPort.Frame f : video) smp.add(f);
            }
            long base = baseNs != Long.MIN_VALUE ? baseNs : (smp.n > 0 ? smp.t[0] : header.endNs);
            if (baseNs == Long.MIN_VALUE) baseNs = base;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("format", "anduril-cal-recording");
            m.put("version", 1);
            m.put("source", "native");
            m.put("appVersion", appVersion);
            m.put("device", device);
            m.put("label", run.title + " / " + s.title);
            m.put("sequence", s.name);
            m.put("run", Json.map("name", run.name, "run", run.run, "hash", run.hash, "hash8", run.hash8));
            m.put("section", s.index);
            m.put("startedAt", startedAt);
            m.put("timeUnit", "ms");
            m.put("channel", s.camera.channel);
            boolean linear = smp.n > 0 ? (useVideo ? video.get(0).linear : !hs && "raw".equals(s.camera.mode)) : "raw".equals(s.camera.mode);
            m.put("linear", linear);
            Map<String, Object> camm = new LinkedHashMap<>();
            camm.put("mode", s.camera.mode);
            camm.put("fps", s.camera.fps);
            camm.put("pwmMs", s.camera.pwmMs);
            camm.put("info", cameraInfo);
            if (planner != null && planner.planned()) camm.put("isoPerGroup", true);
            if (ae != null) camm.put("aeCompensation", ae.comp());
            camm.put("samplesFrom", useVideo ? "video" : "live");
            m.put("camera", camm);
            m.put("cameraFacts", cameraFacts == null || cameraFacts.isEmpty() ? null : cameraFacts);
            m.put("sequenceInfo", Json.map("name", s.name, "total_ticks", s.totalTicks, "tick_hz_nominal", s.timelineTickHz));
            m.put("t0Ns", base);
            m.put("headerEndT", (header.endNs - base) / 1e6);
            m.put("setupStartT", (clock.timeOf(0) - base) / 1e6);
            m.put("tickHz", clock.hz());
            m.put("headerTickHz", header.tickHz);
            m.put("exposureLockedT", lockedNs == Long.MIN_VALUE ? null : (Object) ((lockedNs - base) / 1e6));
            m.put("endSyncT", endNs == Long.MIN_VALUE ? null : (Object) ((endNs - base) / 1e6));
            if (planner != null) {
                m.put("exposurePlan", planner.toJson());
                for (String n : planner.notes()) if (!notes.contains(n)) notes.add(n);
            }
            m.put("exposureChanges", changes);
            List<Object> log = new ArrayList<Object>(aeLog);
            if (ae != null) {
                for (Map<String, Object> e : ae.log()) {
                    Map<String, Object> x = new LinkedHashMap<>(e);
                    Object t = x.remove("tNs");
                    if (t instanceof Long) x.put("t", ((Long) t - base) / 1e6);
                    log.add(x);
                }
                for (String n : ae.notes()) if (!notes.contains(n)) notes.add(n);
            }
            m.put("aeLog", log);
            m.put("gaps", gapLog);
            m.put("anchors", Json.map("used", anchorsUsed, "rejected", anchorsRejected));
            m.put("stopReason", stopReason);
            if (videoFile != null) m.put("video", s.index + "-" + s.name + ".mp4");
            m.put("notes", notes);
            String head = Json.write(m, 1);
            int end = head.lastIndexOf('}');                 // without the closing brace
            while (end > 0 && Character.isWhitespace(head.charAt(end - 1))) end--;
            w.write(head, 0, end);
            w.write(",\n \"samples\": ");
            smp.write(w, base);
            w.write("\n}\n");
        }
    }
}
