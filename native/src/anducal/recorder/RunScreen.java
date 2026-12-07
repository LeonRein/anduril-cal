// The run screen: ONE instruction for what to do now (with the button to press on the light),
// the preview with the ROI square and the light dot, the overall progress with the time left,
// and the user's actions as a stepper. Technical details (diagnostic, camera, sections, log,
// folder) are behind "Details". Receives the run logic's RunUi calls on the UI thread.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.media.AudioManager;
import android.media.ToneGenerator;
import android.os.SystemClock;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import anducal.core.CameraPort;

final class RunScreen implements RunHost.Ui {
    private final MainActivity a;
    private final RunFiles.Run run;
    private final LiveFrames live;
    private final List<RunActions.Action> actions;
    final RunProgress prog;

    final View root;
    final PreviewView preview;
    private final TextView badge, instruction, detail, pct, left, detailsToggle, diag, camLine, folder;
    private final Ui.Bar bar;
    private final Stepper stepper;
    private final LinearLayout details, notes;
    final TextView bottom;
    private final Map<Integer, Object[]> rows = new HashMap<>();

    private boolean ended, ok, started, detailsOpen;
    private String summary = "", coreHead = "", coreDetail = "", modeInfo = "";
    private boolean lightOn;
    private long lightSinceMs;
    private String lastKey = "";
    private final float[] lw = new float[LiveFrames.RING];
    private ToneGenerator tone;

    RunScreen(MainActivity act, RunFiles.Run r, LiveFrames live) {
        a = act;
        run = r;
        this.live = live;
        actions = RunActions.of(r);
        prog = new RunProgress(r);

        LinearLayout col = Ui.vbox(a);
        col.addView(a.topBar(r.title, null));
        preview = new PreviewView(a);
        int ph = (int) (a.getResources().getDisplayMetrics().heightPixels * 0.22f);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(-1, ph);
        plp.setMargins(dp(16), dp(4), dp(16), 0);
        col.addView(preview, plp);

        // the instruction
        LinearLayout act1 = Ui.hbox(a);
        act1.setPadding(dp(20), dp(18), dp(20), dp(4));
        badge = Ui.text(a, "", 26, Ui.ON_ACCENT, Ui.MEDIUM);
        badge.setGravity(Gravity.CENTER);
        badge.setBackground(Ui.round(Ui.ACCENT, dp(18)));
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(dp(76), dp(64));
        blp.rightMargin = dp(16);
        act1.addView(badge, blp);
        LinearLayout tc = Ui.vbox(a);
        instruction = Ui.text(a, "Starting the camera…", 22, Ui.TEXT, Ui.MEDIUM);
        instruction.setLineSpacing(0, 1.05f);
        detail = Ui.text(a, "", 14, Ui.TEXT2, Ui.REGULAR);
        detail.setMaxLines(3);
        detail.setEllipsize(TextUtils.TruncateAt.END);
        tc.addView(instruction);
        tc.addView(detail, Ui.lpm(a, -1, -2, 4));
        act1.addView(tc, Ui.weight(1));
        col.addView(act1);

        // progress
        LinearLayout pg = Ui.vbox(a);
        pg.setPadding(dp(20), dp(14), dp(20), 0);
        bar = new Ui.Bar(a);
        pg.addView(bar, new LinearLayout.LayoutParams(-1, dp(6)));
        LinearLayout pl = Ui.hbox(a);
        pct = Ui.text(a, "", 13, Ui.TEXT2, Ui.MEDIUM);
        pl.addView(pct, Ui.weight(1));
        left = Ui.text(a, "", 13, Ui.TEXT2, Ui.REGULAR);
        pl.addView(left);
        pg.addView(pl, Ui.lpm(a, -1, -2, 6));
        col.addView(pg);

        // the user's actions
        stepper = new Stepper(a, actions, false);
        stepper.setPadding(dp(20), dp(14), dp(20), dp(4));
        col.addView(stepper);

        LinearLayout sc = Ui.vbox(a);
        sc.setPadding(dp(16), dp(4), dp(16), dp(16));

        // sections, always visible: what happens in each, with its own bar
        sc.addView(Ui.overline(a, "Sections"), Ui.lpm(a, -1, -2, 14));
        LinearLayout secs = Ui.card(a);
        secs.setPadding(dp(14), dp(6), dp(14), dp(10));
        sc.addView(secs, Ui.lpm(a, -1, -2, 6));
        int i = 0;
        for (RunFiles.Section s : r.sections) {
            if (i++ > 0) secs.addView(Ui.divider(a), Ui.lpm(a, -1, Math.max(1, dp(1) / 2), 8));
            LinearLayout line = Ui.hbox(a);
            line.setPadding(0, dp(8), 0, 0);
            TextView num = Ui.badge(a, String.valueOf(s.index + 1), Ui.TEXT2, Ui.SURFACE2);
            line.addView(num);
            LinearLayout t = Ui.vbox(a);
            t.setPadding(dp(12), 0, dp(8), 0);
            TextView title = Ui.text(a, s.title, 15, Ui.TEXT, Ui.MEDIUM);
            title.setSingleLine(true);
            title.setEllipsize(TextUtils.TruncateAt.END);
            t.addView(title);
            TextView st = Ui.text(a, "", 13, Ui.TEXT3, Ui.REGULAR);
            t.addView(st);
            line.addView(t, Ui.weight(1));
            secs.addView(line);
            Ui.Bar b = new Ui.Bar(a);
            LinearLayout.LayoutParams lp = Ui.lpm(a, -1, dp(4), 8);
            lp.leftMargin = dp(40);
            secs.addView(b, lp);
            rows.put(s.index, new Object[] { st, b, num });
        }

        // brightness, always visible
        sc.addView(Ui.overline(a, "Brightness (brightest channel, last 4 s)"), Ui.lpm(a, -1, -2, 14));
        LinearLayout gc = Ui.card(a);
        gc.setPadding(dp(8), dp(8), dp(8), dp(8));
        graph = new GraphView(a);
        graph.live = live;
        gc.addView(graph, new LinearLayout.LayoutParams(-1, dp(96)));
        sc.addView(gc, Ui.lpm(a, -1, -2, 6));

        // technical details (collapsed)
        detailsToggle = Ui.text(a, "Details  \u25be", 14, Ui.TEXT3, Ui.MEDIUM);
        detailsToggle.setPadding(dp(8), dp(10), dp(8), dp(10));
        Ui.clickable(detailsToggle, v -> toggleDetails(), Ui.BG, dp(12));
        sc.addView(detailsToggle, Ui.lpm(a, -2, -2, 10));
        details = Ui.vbox(a);
        details.setVisibility(View.GONE);
        sc.addView(details);

        LinearLayout cam = card("Camera");
        diag = Ui.mono(a, "");
        diag.setTextSize(12);
        cam.addView(diag);
        camLine = Ui.mono(a, "");
        camLine.setTextSize(12);
        cam.addView(camLine, Ui.lpm(a, -1, -2, 4));
        LinearLayout tech = card("Sections (technical)");
        for (RunFiles.Section s : r.sections)
            tech.addView(Ui.small(a, (s.index + 1) + ". " + s.title + " \u00b7 " + modeLabel(s.mode, s.fps)
                + (s.pwmMs > 0 ? " \u00b7 PWM " + s.pwmMs + " ms" : "") + (s.waitBefore ? " \u00b7 waits for 1C" : "")
                + " \u00b7 " + RunProgress.clock(s.ticks() / run.tickHz) + "\n" + s.setup), Ui.lpm(a, -1, -2, 4));

        LinearLayout res = card("Results");
        folder = Ui.text(a, "Not saved yet", 14, Ui.TEXT2, Ui.REGULAR);
        res.addView(folder);

        notes = card("Log");

        ScrollView sv = new ScrollView(a);
        sv.addView(sc);
        col.addView(sv, new LinearLayout.LayoutParams(-1, 0, 1f));

        LinearLayout bb = Ui.hbox(a);
        bb.setPadding(dp(16), dp(10), dp(16), dp(12));
        bottom = Ui.button(a, "Stop run", Ui.Kind.OUTLINE, v -> {
            if (ended) a.showHomeFromRun();
            else a.askStopRun();
        });
        bb.addView(bottom, new LinearLayout.LayoutParams(-1, dp(52)));
        col.addView(bb);
        root = col;
        badge.setVisibility(View.GONE);
        render();
    }

    private GraphView graph;

    private int dp(float v) { return Ui.dp(a, v); }

    private LinearLayout card(String title) {
        details.addView(Ui.overline(a, title), Ui.lpm(a, -1, -2, 14));
        LinearLayout c = Ui.card(a);
        details.addView(c, Ui.lpm(a, -1, -2, 6));
        return c;
    }

    private void toggleDetails() {
        detailsOpen = !detailsOpen;
        details.setVisibility(detailsOpen ? View.VISIBLE : View.GONE);
        detailsToggle.setText(detailsOpen ? "Hide details  ▴" : "Details  ▾");
    }

    static String modeLabel(String mode, int fps) {
        switch (mode == null ? "" : mode) {
            case "raw": return "RAW " + fps + " fps";
            case "yuv": return "YUV " + fps + " fps";
            case "hs": return "high speed " + fps + " fps";
            default: return mode + " " + fps + " fps";
        }
    }

    boolean ended() { return ended; }

    // ================= what to do now =================

    private static final class Instr {
        String button, text, detail;
        int color = Ui.TEXT;
        boolean act;        // the user has to do something: sound + vibration when it appears
    }

    private boolean listening() { return !ended && prog.listening(); }

    private static final java.util.regex.Pattern PRESS = java.util.regex.Pattern.compile("\\bPress (\\d+C)\\b");

    /** the run logic's headline is the instruction; the badge is the press it asks for */
    private Instr instr() {
        Instr i = new Instr();
        if (ended) {
            i.text = ok ? "Done" : "Run ended";
            i.detail = ok ? "All sections recorded." : (coreDetail.isEmpty() ? summary : coreDetail);
            i.color = ok ? Ui.GOOD : Ui.TEXT;
            return i;
        }
        String h = coreHead;
        if (h.isEmpty()) {
            i.text = "Starting the camera\u2026";
            return i;
        }
        i.text = h;
        i.detail = coreDetail;
        java.util.regex.Matcher m = PRESS.matcher(h);
        if (m.find()) i.button = m.group(1);
        else if (h.contains("click the light once")) i.button = "1C";
        if (h.startsWith("Aim")) {
            i.color = Ui.ACCENT;
            i.act = true;
        } else if (!neutral(h)) {
            i.color = Ui.WARN;          // a problem the user has to fix
            i.act = true;
        }
        if (i.button != null) i.act = true;
        return i;
    }

    private static boolean neutral(String h) {
        for (String p : new String[] { "Preparing", "Saving", "Waiting", "Reading", "Measuring", "Run finished",
                "Run ended", "Press", "Set up", "Aim", "Section " })
            if (h.startsWith(p)) return true;
        return false;
    }

    private RunActions.Action actionFor(int section) {
        for (RunActions.Action ac : actions) if (ac.section == section) return ac;
        return null;
    }

    private void render() {
        Instr i = instr();
        instruction.setText(i.text);
        instruction.setTextColor(i.color);
        detail.setText(i.detail == null ? "" : i.detail);
        detail.setVisibility(i.detail == null || i.detail.isEmpty() ? View.GONE : View.VISIBLE);
        if (i.button != null) {
            badge.setText(i.button);
            badge.setVisibility(View.VISIBLE);
        } else badge.setVisibility(View.GONE);
        String key = i.text + "|" + i.button;
        if (!key.equals(lastKey)) {
            if (i.act && !lastKey.isEmpty()) alert();
            lastKey = key;
        }
        // stepper
        for (int k = 0; k < actions.size(); k++) {
            int sec = actions.get(k).section;
            int st;
            if (ended && ok) st = Stepper.DONE;
            else if (prog.section > sec || prog.section == sec && !listening() && started) st = Stepper.DONE;
            else if (!ended && (prog.section == sec || prog.section < 0 && sec == 0) && listening()) st = Stepper.CURRENT;
            else st = Stepper.PENDING;
            stepper.set(k, st);
        }
        stepper.set(actions.size(), ended && ok ? Stepper.CURRENT : Stepper.PENDING);
    }

    /** a short sound and vibration: the user has to act */
    private void alert() {
        try {
            if (tone == null) tone = new ToneGenerator(AudioManager.STREAM_NOTIFICATION, 70);
            tone.startTone(ToneGenerator.TONE_PROP_ACK, 160);
        } catch (RuntimeException ignored) { }
        try {
            Vibrator v = a.getSystemService(Vibrator.class);
            if (v != null) v.vibrate(VibrationEffect.createOneShot(140, VibrationEffect.DEFAULT_AMPLITUDE));
        } catch (RuntimeException ignored) { }
    }

    void release() {
        if (tone != null) { tone.release(); tone = null; }
    }

    // ================= ~15 Hz =================

    void tick(CameraController cam) {
        // light on / off: ROI brightness (independent of exposure) well above the darkest level of the last 30 s
        int n = live.lumWindow(30_000_000_000L, lw);
        boolean on = false;
        CameraPort.Frame lf = live.last();
        if (n >= 5 && lf != null) {
            float[] v = Arrays.copyOf(lw, n);
            Arrays.sort(v);
            float lo = v[n / 20];
            float cur = (lw[n - 1] + lw[n - 2]) / 2;
            on = cur > 3 * lo && cur > 0 && lf.peak > 0.08;
        }
        if (on != lightOn) { lightOn = on; lightSinceMs = SystemClock.elapsedRealtime(); }
        preview.setLight(cam == null || n < 5 ? null : lightOn);

        // the camera mode as the user should understand it (always), technical values in Details
        if (cam != null) {
            CameraController.Stats s = cam.stats();
            String mode;
            switch (s.kind) {
                case "listen": mode = "Listening"; break;
                case "raw": mode = "RAW " + s.fps + " fps"; break;
                case "yuv": mode = "YUV " + s.fps + " fps"; break;
                case "hs": mode = s.fps + " fps" + (s.recording ? "  \u00b7  \u25cf recording" : s.decoding ? "  \u00b7  decoding" : ""); break;
                default: mode = "";
            }
            if (!s.ready && !mode.isEmpty()) mode += "  \u00b7  starting";
            String vals = lf == null ? "" : String.format(Locale.ROOT, "%.2f ms \u00b7 ISO %d \u00b7 peak %.0f%%",
                lf.exposureNs / 1e6, lf.iso, lf.peak * 100);
            preview.refresh(mode, detailsOpen ? vals : "");
            if (detailsOpen) {
                String rate = s.ready ? String.format(Locale.ROOT, "%s %.1f fps", "hs".equals(s.kind) ? "capture" : "measured",
                    s.fpsMeasured) + ("hs".equals(s.kind) ? String.format(Locale.ROOT, " (live preview %.0f fps)", s.previewFps) : "") : "starting";
                camLine.setText(s.kind + " \u00b7 " + rate + (vals.isEmpty() ? "" : "\n" + vals)
                    + (modeInfo.isEmpty() ? "" : "\n" + modeInfo) + (s.drops > 0 ? "\ndrops " + s.drops : ""));
            }
        }
        graph.invalidate();

        // progress
        double f = prog.fraction();
        bar.set((float) f, ended ? (ok ? Ui.GOOD : Ui.TEXT3) : Ui.ACCENT);
        pct.setText(String.format(Locale.ROOT, "%.0f %%", f * 100));
        String l;
        if (ended) l = ok ? "complete" : "stopped";
        else if (!started && prog.elapsedTicks() <= 0) l = RunProgress.clock(prog.totalSeconds()) + " once started";
        else l = "about " + RunProgress.clock(prog.remainingSeconds()) + " left";
        int w = ended ? 0 : prog.waitsAhead();
        if (w > 0) l += " + " + w + "× 1C";
        left.setText(l);
        renderSections();
        render();
    }

    // ================= RunUi (UI thread) =================

    @Override public void status(String headline, String det) {
        coreHead = headline == null ? "" : headline;
        coreDetail = det == null ? "" : det;
        render();
    }

    // per section: last phase, its fraction, saved
    private final Map<Integer, String> secPhase = new HashMap<>();
    private final Map<Integer, Double> secFrac = new HashMap<>();
    private final java.util.Set<Integer> saved = new java.util.HashSet<>();

    @Override public void progress(int section, String name, String phase, double fraction) {
        prog.update(section, phase, fraction);
        if ("setup".equals(phase) || "measure".equals(phase)) started = true;
        if (section >= 0) {
            secPhase.put(section, phase);
            secFrac.put(section, fraction);
            if ("done".equals(phase) || "save".equals(phase) && fraction >= 1) saved.add(section);
        }
        renderSections();
        render();
    }

    /** what is happening in section i right now, in a few words, and its colour */
    private Object[] sectionStatus(int i) {
        RunFiles.Section s = run.sections.get(i);
        String ph = secPhase.get(i);
        int cur = prog.section < 0 ? 0 : prog.section;
        if (saved.contains(i) || ended && ok) return new Object[] { "saved \u2713", Ui.GOOD };
        if ("save".equals(ph))
            return new Object[] { "hs".equals(s.mode) ? "decoding video" : "saving", Ui.INFO };
        if (ended) return new Object[] { ph == null ? "not recorded" : "stopped", Ui.TEXT3 };
        if (i < cur) return new Object[] { "missed", Ui.BAD };
        if (i > cur) return new Object[] { s.waitBefore ? "waits for 1C" : "next", Ui.TEXT3 };
        if (ph == null || "wait".equals(ph) || "header".equals(ph)) {
            String h = coreHead;
            if (h.startsWith("Aim")) return new Object[] { "aim the light", Ui.ACCENT };
            if (h.startsWith("Reading")) return new Object[] { "reading the code", Ui.INFO };
            java.util.regex.Matcher m = PRESS.matcher(h);
            if (m.find()) return new Object[] { "waiting for " + m.group(1), Ui.WARN };
            if (h.startsWith("Set up")) return new Object[] { "set up, then 1C", Ui.WARN };
            if (h.startsWith("Preparing")) return new Object[] { "preparing the camera", Ui.TEXT2 };
            if (!neutral(h)) return new Object[] { h.length() > 40 ? h.substring(0, 40) + "\u2026" : h, Ui.WARN };
            return new Object[] { "waiting for the light", Ui.TEXT2 };
        }
        if ("setup".equals(ph)) return new Object[] { "setting up the camera", Ui.INFO };
        if ("measure".equals(ph)) {
            Double fr = secFrac.get(i);
            return new Object[] { String.format(Locale.ROOT, "measuring %.0f %%", (fr == null ? 0 : fr) * 100), Ui.ACCENT };
        }
        return new Object[] { ph, Ui.TEXT2 };
    }

    private void renderSections() {
        int cur = ended ? -1 : Math.max(0, prog.section);
        for (Map.Entry<Integer, Object[]> e : rows.entrySet()) {
            int i = e.getKey();
            Object[] st = sectionStatus(i);
            TextView t = (TextView) e.getValue()[0];
            t.setText((String) st[0]);
            t.setTextColor((Integer) st[1]);
            double fr = prog.sectionFraction(i);
            boolean done = saved.contains(i) || ended && ok;
            ((Ui.Bar) e.getValue()[1]).set((float) (done ? 1 : fr), done ? Ui.GOOD : (Integer) st[1]);
            TextView num = (TextView) e.getValue()[2];
            if (done) {
                num.setText("\u2713");
                num.setTextColor(0xFF04140B);
                num.setBackground(Ui.round(Ui.GOOD, dp(14)));
            } else if (i == cur) {
                num.setText(String.valueOf(i + 1));
                num.setTextColor(Ui.ON_ACCENT);
                num.setBackground(Ui.round(Ui.ACCENT, dp(14)));
            } else {
                num.setText(String.valueOf(i + 1));
                num.setTextColor(Ui.TEXT2);
                num.setBackground(Ui.round(Ui.SURFACE2, dp(14)));
            }
        }
    }

    @Override public void note(String text) { note(text, Ui.TEXT2); }

    void note(String text, int color) {
        String t = new SimpleDateFormat("HH:mm:ss", Locale.ROOT).format(new Date());
        LinearLayout row = Ui.hbox(a);
        row.setGravity(Gravity.TOP);
        row.setPadding(0, dp(3), 0, dp(3));
        row.addView(Ui.text(a, t, 12, Ui.TEXT3, Ui.MONO));
        TextView tx = Ui.text(a, text, 13, color, Ui.REGULAR);
        tx.setPadding(dp(10), 0, 0, 0);
        row.addView(tx, Ui.weight(1));
        notes.addView(row, 0);
        while (notes.getChildCount() > 200) notes.removeViewAt(notes.getChildCount() - 1);
    }

    @Override public void finished(boolean okRun, String sum) {
        ended = true;
        ok = okRun;
        summary = sum == null ? "" : sum;
        prog.finish(ok);
        renderSections();
        diag.setText("");
        note(summary, ok ? Ui.GOOD : Ui.WARN);
        a.keepScreenOn(false);
        bottom.setText("Done");
        bottom.setTextColor(Ui.ON_ACCENT);
        bottom.setBackground(Ui.ripple(Ui.round(Ui.ACCENT, dp(24)), Ui.alpha(0xFF000000, 0.18f), dp(24)));
        render();
        if (ok) alert();
    }

    @Override public void folder(String name) {
        folder.setText("Download/" + ResultStorage.DOWNLOAD_DIR + "/" + name);
        folder.setTextColor(Ui.TEXT);
    }

    @Override public void cameraInfo(String info) {
        modeInfo = info;
        note("Camera: " + info, Ui.TEXT3);
    }

    @Override public void cameraError(String message) { note(message, Ui.BAD); }

    @Override public void diagnostic(String text) {
        if (ended) return;
        diag.setText(text == null || text.isEmpty() ? "(no listen diagnostic)" : text);
    }
}
