// anduril-cal: brightness calibration of an Anduril light with the phone camera.
// One activity, screens built in code: run picker (home), run, camera test, settings.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.hardware.camera2.CameraManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;

import java.io.File;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import anducal.core.CameraPort;

public class MainActivity extends Activity {
    private static final int REQ_CAMERA = 1, REQ_IMPORT = 2;
    static final String PREF_ROI = "roi";
    private static final int DIALOG = android.R.style.Theme_DeviceDefault_Dialog_Alert;

    private final Handler main = new Handler(Looper.getMainLooper());
    private FrameLayout content;
    private SharedPreferences prefs;
    private final LiveFrames live = new LiveFrames();

    private CameraController cam;
    private Runnable afterPermission;
    private RunHost host;
    private CameraTest test;

    private List<RunFiles.Run> runs = new ArrayList<>();
    private final List<String> runErrors = new ArrayList<>();
    private boolean runsLoaded;

    private String screen = "home";
    private RunFiles.Run currentRun;

    // views of the camera screens (run / test)
    private PreviewView preview;
    private GraphView graph;
    private TextView headline, detail;
    private TextView[] tiles;
    private LinearLayout notes, stepsBox, sectionsBox;
    private TextView bottomButton;
    private LinearLayout resultCard;
    private TextView resultPath;
    private final Map<Integer, Object[]> sectionRows = new HashMap<>();

    // ================= lifecycle =================

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = getSharedPreferences("anducal", MODE_PRIVATE);
        getWindow().getDecorView().setBackgroundColor(Ui.BG);
        content = new FrameLayout(this);
        content.setBackgroundColor(Ui.BG);
        content.setOnApplyWindowInsetsListener((v, ins) -> {
            android.graphics.Insets i = ins.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(i.left, i.top, i.right, i.bottom);
            return WindowInsets.CONSUMED;
        });
        setContentView(content);
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) c.setSystemBarsAppearance(0, WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
        }
        if (Build.VERSION.SDK_INT >= 33)
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::back);
        // testing over adb with a locked phone: `am start ... --ez over_lock true` shows this activity
        // (only this one) over the lock screen and turns the screen on
        if (getIntent() != null && getIntent().getBooleanExtra("over_lock", false)) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
        }
        loadRuns();
        String start = getIntent() != null ? getIntent().getStringExtra("screen") : null;
        if ("test".equals(start)) showTest();
        else if ("free".equals(start)) showFree();
        else if ("settings".equals(start)) showSettings();
        else if (start != null && start.startsWith("run:")) {
            showHome();
            pendingRun = start.substring(4);
        } else showHome();
    }

    private String pendingRun;

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() { back(); }

    private void back() {
        if ("home".equals(screen)) { finish(); return; }
        if ("free".equals(screen) && freeScreen != null && freeScreen.busy()) {
            Toast.makeText(this, "Stop the recording and wait for the decoding first.", Toast.LENGTH_SHORT).show();
            return;
        }
        if ("run".equals(screen) && host != null && host.running()) {
            askStopRun();
            return;
        }
        showHome();
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (afterPermission != null) return;      // the permission dialog
        if ("run".equals(screen) && host != null && host.running()) {
            if (runScreen != null) runScreen.note("The app was left: run stopped.", Ui.BAD);
            stopRun();
        }
        if (test != null) { test.stop(); test = null; }
        closeCamera();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (afterPermission != null) return;
        if ("test".equals(screen) && cam == null) showTest();
        if ("free".equals(screen) && cam == null) showFree();
    }

    @Override
    protected void onDestroy() {
        closeCamera();
        super.onDestroy();
    }

    // ================= camera =================

    private void withCamera(Runnable then) {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            afterPermission = then;
            requestPermissions(new String[] { Manifest.permission.CAMERA }, REQ_CAMERA);
            return;
        }
        if (cam == null) {
            try {
                cam = new CameraController(this);
                cam.setRoiFraction(prefs.getFloat(PREF_ROI, 0.4f));
            } catch (Exception e) {
                status("No camera", "The camera could not be opened: " + e.getMessage());
                return;
            }
        }
        then.run();
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        Runnable r = afterPermission;
        afterPermission = null;
        if (code != REQ_CAMERA) return;
        if (res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED && r != null) withCamera(r);
        else status("Camera permission needed", "Allow the camera in the app settings, then try again.");
    }

    private void closeCamera() {
        stopTicker();
        if (host != null) { host.release(); host = null; }
        if (preview != null) preview.setCamera(null);
        if (cam != null) { cam.close(); cam = null; }
        live.clear();
    }

    private void stopRun() {
        if (host != null) host.stop();
    }

    void keepScreenOn(boolean on) {
        if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    // ================= run files =================

    private void loadRuns() {
        new Thread(() -> {
            List<String> errs = new ArrayList<>();
            List<RunFiles.Run> l = RunFiles.load(this, errs);
            main.post(() -> {
                runs = l;
                runErrors.clear();
                runErrors.addAll(errs);
                runsLoaded = true;
                if ("home".equals(screen)) showHome();
                if (pendingRun != null) {
                    for (RunFiles.Run r : runs) if (r.name.equals(pendingRun)) showRun(r);
                    pendingRun = null;
                }
            });
        }, "runs").start();
    }

    private void importRun() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("*/*");
        i.putExtra(Intent.EXTRA_MIME_TYPES, new String[] { "application/json", "text/plain", "application/octet-stream" });
        try {
            startActivityForResult(i, REQ_IMPORT);
        } catch (Exception e) {
            Toast.makeText(this, "No file picker: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onActivityResult(int code, int result, Intent data) {
        if (code != REQ_IMPORT || result != RESULT_OK || data == null || data.getData() == null) return;
        final Uri uri = data.getData();
        new Thread(() -> {
            String msg;
            try {
                RunFiles.Run r = RunFiles.importFrom(this, uri);
                msg = "Imported \"" + r.title + "\"";
            } catch (Exception e) {
                msg = "Not imported: " + e.getMessage();
            }
            final String m = msg;
            main.post(() -> { Toast.makeText(this, m, Toast.LENGTH_LONG).show(); loadRuns(); });
        }, "import").start();
    }

    // ================= common pieces =================

    private int dp(float v) { return Ui.dp(this, v); }

    private void setScreen(String name, View v) {
        screen = name;
        content.removeAllViews();
        content.addView(v, new FrameLayout.LayoutParams(-1, -1));
        content.requestApplyInsets();
    }

    LinearLayout topBar(String title, String chip) {
        LinearLayout bar = Ui.hbox(this);
        bar.setPadding(dp(8), dp(8), dp(16), dp(8));
        TextView back = Ui.text(this, "←", 22, Ui.TEXT, Ui.REGULAR);
        back.setGravity(Gravity.CENTER);
        Ui.clickable(back, v -> back(), Ui.BG, dp(22));
        bar.addView(back, new LinearLayout.LayoutParams(dp(44), dp(44)));
        TextView t = Ui.title(this, title);
        t.setSingleLine(true);
        t.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams lp = Ui.weight(1);
        lp.leftMargin = dp(8);
        bar.addView(t, lp);
        if (chip != null) bar.addView(Ui.chip(this, chip, Ui.ACCENT));
        return bar;
    }

    private ScrollView scroll(View inner) {
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setClipToPadding(false);
        sv.addView(inner);
        return sv;
    }

    private static String modeLabel(String mode, int fps) {
        String m = mode == null ? "?" : mode;
        switch (m) {
            case "raw": return "RAW " + fps + " fps";
            case "yuv": return "YUV " + fps + " fps";
            case "hs": return "High speed " + fps + " fps";
            case "listen": return "Listen";
            default: return m + " " + fps + " fps";
        }
    }

    private void status(String h, String d) {
        if (headline != null) headline.setText(h);
        if (detail != null) detail.setText(d);
        if (headline == null) Toast.makeText(this, h + ": " + d, Toast.LENGTH_LONG).show();
    }

    // ================= home: run picker =================

    private void showHome() {
        if (test != null) { test.stop(); test = null; }
        if (runScreen != null) { runScreen.release(); runScreen = null; }
        closeCamera();
        keepScreenOn(false);
        headline = detail = null;
        preview = null;
        LinearLayout col = Ui.vbox(this);
        col.setPadding(dp(20), dp(24), dp(20), dp(32));

        col.addView(Ui.overline(this, "anduril-cal"));
        TextView h = Ui.display(this, "Calibration runs");
        col.addView(h, Ui.lpm(this, -1, -2, 4));
        TextView sub = Ui.body(this, "Pick a run, then follow the steps on the screen.");
        col.addView(sub, Ui.lpm(this, -1, -2, 6));

        if (!runsLoaded) {
            col.addView(Ui.body(this, "Loading run files…"), Ui.lpm(this, -1, -2, 24));
        }
        for (RunFiles.Run r : runs) col.addView(runCard(r), Ui.lpm(this, -1, -2, 16));
        col.addView(freeCard(), Ui.lpm(this, -1, -2, 16));
        if (runsLoaded && runs.isEmpty())
            col.addView(Ui.body(this, "No run files found."), Ui.lpm(this, -1, -2, 24));
        for (String e : runErrors) {
            TextView t = Ui.text(this, "Run file problem: " + e, 13, Ui.BAD, Ui.REGULAR);
            col.addView(t, Ui.lpm(this, -1, -2, 12));
        }

        LinearLayout tools = Ui.hbox(this);
        tools.addView(Ui.button(this, "Camera test", Ui.Kind.TONAL, v -> showTest()), Ui.weight(1));
        tools.addView(Ui.space(this, 8));
        tools.addView(Ui.button(this, "Import run", Ui.Kind.TONAL, v -> importRun()), Ui.weight(1));
        tools.addView(Ui.space(this, 8));
        tools.addView(Ui.button(this, "Settings", Ui.Kind.TONAL, v -> showSettings()), Ui.weight(1));
        col.addView(tools, Ui.lpm(this, -1, -2, 24));

        List<File> recent = ResultStorage.recent(this);
        if (!recent.isEmpty()) {
            col.addView(Ui.overline(this, "Recent results"), Ui.lpm(this, -1, -2, 32));
            LinearLayout card = Ui.card(this);
            card.setPadding(dp(16), dp(6), dp(16), dp(6));
            SimpleDateFormat df = new SimpleDateFormat("d MMM, HH:mm", Locale.ROOT);
            int n = 0;
            for (File f : recent) {
                if (n++ >= 8) break;
                if (n > 1) card.addView(Ui.divider(this));
                LinearLayout row = Ui.vbox(this);
                row.setPadding(0, dp(10), 0, dp(10));
                row.addView(Ui.text(this, f.getName(), 15, Ui.TEXT, Ui.MEDIUM));
                String[] files = f.list();
                row.addView(Ui.small(this, (files == null ? 0 : files.length) + " files · "
                    + df.format(new Date(f.lastModified())) + " · Download/" + ResultStorage.DOWNLOAD_DIR + "/" + f.getName()));
                card.addView(row);
            }
            col.addView(card, Ui.lpm(this, -1, -2, 8));
        }

        TextView foot = Ui.small(this, "Own run files: adb push <run>.json /sdcard/Android/data/" + getPackageName()
            + "/files/runs/ (overrides a bundled run of the same name), or Import run.");
        col.addView(foot, Ui.lpm(this, -1, -2, 24));
        setScreen("home", scroll(col));
    }

    private View runCard(RunFiles.Run r) {
        LinearLayout card = Ui.card(this);
        card.setPadding(dp(18), dp(18), dp(18), dp(14));
        Ui.clickable(card, v -> showRun(r), Ui.SURFACE, dp(18));

        LinearLayout top = Ui.hbox(this);
        top.setGravity(Gravity.TOP);
        LinearLayout tcol = Ui.vbox(this);
        tcol.addView(Ui.text(this, r.title, 18, Ui.TEXT, Ui.MEDIUM));
        LinearLayout meta = Ui.hbox(this);
        meta.addView(Ui.chip(this, RunActions.duration(r), Ui.TEXT2));
        meta.addView(Ui.space(this, 8));
        meta.addView(Ui.small(this, r.sections.size() + (r.sections.size() == 1 ? " section" : " sections")));
        tcol.addView(meta, Ui.lpm(this, -2, -2, 8));
        top.addView(tcol, Ui.weight(1));
        // the button that starts the run, big
        LinearLayout btn = Ui.vbox(this);
        btn.setGravity(Gravity.CENTER_HORIZONTAL);
        TextView press = Ui.text(this, r.button.isEmpty() ? "?" : r.button, 22, Ui.ON_ACCENT, Ui.MEDIUM);
        press.setGravity(Gravity.CENTER);
        press.setBackground(Ui.round(Ui.ACCENT, dp(16)));
        btn.addView(press, new LinearLayout.LayoutParams(dp(64), dp(52)));
        TextView pl = Ui.small(this, "to start");
        pl.setTextSize(11);
        btn.addView(pl, Ui.lpm(this, -2, -2, 4));
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(-2, -2);
        blp.leftMargin = dp(12);
        top.addView(btn, blp);
        card.addView(top);

        List<RunActions.Action> acts = RunActions.of(r);
        Stepper st = new Stepper(this, acts, true);
        card.addView(st, Ui.lpm(this, -2, -2, 14));
        int later = acts.size() - 1;
        TextView what = Ui.text(this, "Start with " + (acts.isEmpty() ? r.button : acts.get(0).button)
            + (later > 0 ? ", then 1C " + (later == 1 ? "once" : later + " times") + " when the red LED blinks" : "")
            + ".", 14, Ui.TEXT2, Ui.REGULAR);
        card.addView(what, Ui.lpm(this, -1, -2, 10));
        if (!r.sections.isEmpty()) {
            TextView setup = Ui.text(this, "Setup: " + r.sections.get(0).setup, 14, Ui.TEXT2, Ui.REGULAR);
            setup.setLineSpacing(0, 1.1f);
            card.addView(setup, Ui.lpm(this, -1, -2, 4));
        }

        // technical details, collapsed
        final LinearLayout more = Ui.vbox(this);
        more.setVisibility(View.GONE);
        for (RunFiles.Section s : r.sections) {
            TextView t = Ui.small(this, (s.index + 1) + ". " + s.title + " \u00b7 " + RunScreen.modeLabel(s.mode, s.fps)
                + (s.waitBefore ? " \u00b7 waits for 1C" : "") + "\n" + s.setup);
            t.setPadding(0, dp(6), 0, 0);
            more.addView(t);
        }
        more.addView(Ui.small(this, r.name + " \u00b7 run " + r.run + " \u00b7 hash " + r.hash + " \u00b7 " + r.source),
            Ui.lpm(this, -1, -2, 8));
        final TextView tog = Ui.text(this, "Section details  \u25be",
            13, Ui.TEXT3, Ui.MEDIUM);
        tog.setPadding(dp(6), dp(8), dp(6), dp(4));
        Ui.clickable(tog, v -> {
            boolean open = more.getVisibility() != View.VISIBLE;
            more.setVisibility(open ? View.VISIBLE : View.GONE);
            tog.setText(open ? "Section details  \u25b4" : "Section details  \u25be");
        }, Ui.SURFACE, dp(10));
        LinearLayout.LayoutParams tlp = Ui.lpm(this, -2, -2, 8);
        tlp.leftMargin = -dp(6);
        card.addView(tog, tlp);
        card.addView(more);
        return card;
    }

    // ================= camera screens: shared layout =================

    private LinearLayout cameraScreen(String title, String chip, float previewFrac) {
        LinearLayout root = Ui.vbox(this);
        root.addView(topBar(title, chip));
        preview = new PreviewView(this);
        int ph = (int) (getResources().getDisplayMetrics().heightPixels * previewFrac);
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(-1, ph);
        plp.setMargins(dp(16), dp(4), dp(16), 0);
        root.addView(preview, plp);

        LinearLayout st = Ui.vbox(this);
        st.setPadding(dp(20), dp(16), dp(20), dp(4));
        headline = Ui.headline(this, "Starting the camera…");
        detail = Ui.body(this, "");
        st.addView(headline);
        st.addView(detail, Ui.lpm(this, -1, -2, 4));
        root.addView(st);
        return root;
    }

    private TextView bottom(LinearLayout root, String text, Ui.Kind k, View.OnClickListener l) {
        LinearLayout bar = Ui.hbox(this);
        bar.setPadding(dp(16), dp(10), dp(16), dp(12));
        bottomButton = Ui.button(this, text, k, l);
        bar.addView(bottomButton, new LinearLayout.LayoutParams(-1, dp(52)));
        root.addView(bar);
        return bottomButton;
    }

    private LinearLayout section(LinearLayout parent, String title) {
        parent.addView(Ui.overline(this, title), Ui.lpm(this, -1, -2, 20));
        LinearLayout card = Ui.card(this);
        parent.addView(card, Ui.lpm(this, -1, -2, 8));
        return card;
    }

    private final Runnable ticker = new Runnable() {
        @Override public void run() {
            tick();
            main.postDelayed(this, 66);
        }
    };

    private void startTicker() { main.removeCallbacks(ticker); main.post(ticker); }

    private void stopTicker() { main.removeCallbacks(ticker); }

    private void tick() {
        if ("run".equals(screen) && runScreen != null) { runScreen.tick(cam); return; }
        if ("free".equals(screen) && freeScreen != null) { freeScreen.tick(); return; }
        CameraController c = cam;
        if (c == null || preview == null) return;
        CameraController.Stats s = c.stats();
        String mode = s.kind.isEmpty() ? "" : modeLabel(s.kind, s.fps) + (s.ready ? String.format(Locale.ROOT,
            "  ·  %.1f fps", s.fpsMeasured) : "  ·  starting");
        if (s.recording) mode += "  ·  ● REC";
        else if (s.decoding) mode += "  ·  decoding";
        String vals = "";
        CameraPort.Frame f = live.last();
        if (f != null && s.ready) {
            vals = String.format(Locale.ROOT, "%s ms · ISO %d · peak %.0f%%%s",
                fmtMs(f.exposureNs), f.iso, f.peak * 100, f.sat > 0.001 ? String.format(Locale.ROOT, " · sat %.1f%%", f.sat * 100) : "");
        }
        preview.refresh(mode, vals);
        if (graph != null) graph.invalidate();

        if (tiles != null) {
            tiles[0].setText(s.ready ? String.format(Locale.ROOT, "%.1f", s.fpsMeasured) : "–");
            tiles[1].setText(String.valueOf(s.drops));
            tiles[1].setTextColor(s.drops > 0 ? Ui.BAD : Ui.TEXT);
            tiles[2].setText(f != null ? fmtMs(f.exposureNs) + " ms" : "–");
            tiles[3].setText(f != null ? String.valueOf(f.iso) : "–");
        }
    }

    private static String fmtMs(long ns) {
        double ms = ns / 1e6;
        return ms >= 10 ? String.format(Locale.ROOT, "%.1f", ms) : String.format(Locale.ROOT, "%.2f", ms);
    }

    // ================= run screen =================

    private RunScreen runScreen;

    private void showRun(RunFiles.Run r) {
        currentRun = r;
        keepScreenOn(true);
        if (runScreen != null) runScreen.release();
        runScreen = new RunScreen(this, r, live);
        headline = detail = null;
        graph = null;
        tiles = null;
        stepsBox = null;
        notes = null;
        preview = runScreen.preview;
        setScreen("run", runScreen.root);
        withCamera(() -> {
            preview.setCamera(cam);
            live.clear();
            host = new RunHost(this, cam, r, runScreen, live);
            host.start();
            startTicker();
        });
    }

    void showHomeFromRun() { showHome(); }

    // ================= free recording =================

    private FreeScreen freeScreen;

    private View freeCard() {
        LinearLayout card = Ui.card(this);
        card.setPadding(dp(18), dp(18), dp(18), dp(18));
        Ui.clickable(card, v -> showFree(), Ui.SURFACE, dp(18));
        LinearLayout top = Ui.hbox(this);
        LinearLayout tc = Ui.vbox(this);
        tc.addView(Ui.text(this, "Free recording \u00b7 240 fps", 18, Ui.TEXT, Ui.MEDIUM));
        TextView d = Ui.text(this, "Film the light while you ramp it by hand (normal firmware). Up to 60 s, every frame.",
            14, Ui.TEXT2, Ui.REGULAR);
        tc.addView(d, Ui.lpm(this, -1, -2, 6));
        top.addView(tc, Ui.weight(1));
        TextView rec = Ui.text(this, "\u25cf", 22, Ui.BAD, Ui.MEDIUM);
        rec.setGravity(Gravity.CENTER);
        rec.setBackground(Ui.round(Ui.alpha(Ui.BAD, 0.14f), dp(16)));
        LinearLayout.LayoutParams rlp = new LinearLayout.LayoutParams(dp(64), dp(52));
        rlp.leftMargin = dp(12);
        top.addView(rec, rlp);
        card.addView(top);
        return card;
    }

    private void showFree() {
        if (test != null) { test.stop(); test = null; }
        if (runScreen != null) { runScreen.release(); runScreen = null; }
        closeCamera();
        keepScreenOn(true);
        headline = detail = null;
        graph = null;
        tiles = null;
        stepsBox = null;
        notes = null;
        freeScreen = new FreeScreen(this, live);
        preview = freeScreen.preview;
        setScreen("free", freeScreen.root);
        withCamera(() -> {
            freeScreen.start(cam);
            startTicker();
        });
    }

    void askStopRun() {
        if (host == null || !host.running()) { showHome(); return; }
        new AlertDialog.Builder(this, DIALOG)
            .setTitle("Stop the run?")
            .setMessage("What was recorded so far is saved.")
            .setPositiveButton("Stop", (d, w) -> stopRun())
            .setNegativeButton("Continue", null)
            .show();
    }

    // ================= camera test =================

    private void showTest() {
        if (test != null) { test.stop(); test = null; }
        closeCamera();
        keepScreenOn(true);
        LinearLayout root = cameraScreen("Camera test", null, 0.27f);

        LinearLayout tl = Ui.hbox(this);
        tl.setPadding(dp(16), dp(10), dp(16), 0);
        String[] names = { "fps", "drops", "exposure", "ISO" };
        tiles = new TextView[names.length];
        for (int i = 0; i < names.length; i++) {
            LinearLayout t = Ui.vbox(this);
            t.setBackground(Ui.round(Ui.SURFACE, dp(14)));
            t.setPadding(dp(12), dp(10), dp(12), dp(10));
            tiles[i] = Ui.text(this, "–", 19, Ui.TEXT, Ui.MEDIUM);
            tiles[i].setSingleLine(true);
            t.addView(tiles[i]);
            t.addView(Ui.small(this, names[i]));
            LinearLayout.LayoutParams lp = Ui.weight(1);
            if (i > 0) lp.leftMargin = dp(8);
            tl.addView(t, lp);
        }
        root.addView(tl);

        LinearLayout col = Ui.vbox(this);
        col.setPadding(dp(16), 0, dp(16), dp(16));
        LinearLayout gcard = section(col, "Brightness (brightest channel, last 4 s)");
        gcard.setPadding(dp(8), dp(8), dp(8), dp(8));
        graph = new GraphView(this);
        graph.live = live;
        gcard.addView(graph, new LinearLayout.LayoutParams(-1, dp(96)));
        col.addView(Ui.overline(this, "Steps"), Ui.lpm(this, -1, -2, 20));
        stepsBox = Ui.vbox(this);
        col.addView(stepsBox);
        notes = null;
        root.addView(scroll(col), new LinearLayout.LayoutParams(-1, 0, 1f));
        bottom(root, "Stop", Ui.Kind.OUTLINE, v -> {
            if (test != null) {
                test.stop();
                test = null;
                status("Test stopped", "");
                setTestButton();
            } else showTest();
        });
        setScreen("test", root);
        status("Camera test", "Point the phone at anything; the test cycles through all camera modes.");

        withCamera(() -> {
            preview.setCamera(cam);
            live.clear();
            test = new CameraTest(cam, live, testUi);
            renderSteps(test.snapshot());
            test.start();
            startTicker();
        });
    }

    private void setTestButton() {
        if (bottomButton == null) return;
        bottomButton.setText("Run again");
        bottomButton.setTextColor(Ui.ON_ACCENT);
        bottomButton.setBackground(Ui.ripple(Ui.round(Ui.ACCENT, dp(24)), Ui.alpha(0xFF000000, 0.18f), dp(24)));
    }

    private final CameraTest.Listener testUi = new CameraTest.Listener() {
        @Override public void steps(List<CameraTest.Step> steps) { if ("test".equals(screen)) renderSteps(steps); }
        @Override public void status(String h, String d) { if ("test".equals(screen)) MainActivity.this.status(h, d); }
        @Override public void done(boolean ok) {
            if (!"test".equals(screen)) return;
            test = null;
            MainActivity.this.status(ok ? "All checks passed" : "Some checks failed",
                ok ? "The camera layer works on this phone." : "See the failed steps below.");
            headline.setTextColor(ok ? Ui.GOOD : Ui.BAD);
            setTestButton();
        }
    };

    private void renderSteps(List<CameraTest.Step> steps) {
        if (stepsBox == null) return;
        stepsBox.removeAllViews();
        for (CameraTest.Step s : steps) {
            LinearLayout card = Ui.card(this);
            LinearLayout top = Ui.hbox(this);
            LinearLayout tc = Ui.vbox(this);
            tc.addView(Ui.text(this, s.title, 16, Ui.TEXT, Ui.MEDIUM));
            tc.addView(Ui.small(this, s.what));
            top.addView(tc, Ui.weight(1));
            int c;
            String label;
            switch (s.state) {
                case "running": c = Ui.ACCENT; label = "Running"; break;
                case "pass": c = Ui.GOOD; label = "Pass"; break;
                case "fail": c = Ui.BAD; label = "Fail"; break;
                default: c = Ui.TEXT3; label = "Pending";
            }
            top.addView(Ui.chip(this, label, c));
            card.addView(top);
            if (!s.rows.isEmpty()) {
                LinearLayout kv = Ui.vbox(this);
                kv.setPadding(0, dp(10), 0, 0);
                for (String[] r : s.rows) {
                    LinearLayout line = Ui.hbox(this);
                    line.setGravity(Gravity.TOP);
                    line.setPadding(0, dp(3), 0, dp(3));
                    TextView k = Ui.text(this, r[0], 13, Ui.TEXT3, Ui.REGULAR);
                    line.addView(k, new LinearLayout.LayoutParams(dp(118), -2));
                    TextView v = Ui.text(this, r[1], 13, r[0].equals("camera error") ? Ui.BAD : Ui.TEXT2, Ui.MONO);
                    line.addView(v, Ui.weight(1));
                    kv.addView(line);
                }
                card.addView(kv);
            }
            stepsBox.addView(card, Ui.lpm(this, -1, -2, 10));
        }
    }

    // ================= settings =================

    private void showSettings() {
        if (test != null) { test.stop(); test = null; }
        closeCamera();
        keepScreenOn(false);
        headline = detail = null;
        preview = null;
        LinearLayout root = Ui.vbox(this);
        root.addView(topBar("Settings", null));
        LinearLayout col = Ui.vbox(this);
        col.setPadding(dp(16), 0, dp(16), dp(24));

        LinearLayout roi = section(col, "Measuring area");
        final TextView rv = Ui.title(this, "");
        roi.addView(rv);
        TextView rd = Ui.body(this, "A square in the middle of the frame; its side as a share of the frame's short side. "
            + "Bigger averages more of the lit surface, smaller avoids its edges.");
        rd.setTextSize(14);
        roi.addView(rd, Ui.lpm(this, -1, -2, 4));
        SeekBar sb = new SeekBar(this);
        sb.setMax(14);           // 10 .. 80 % in steps of 5
        float cur = prefs.getFloat(PREF_ROI, 0.4f);
        sb.setProgress(Math.round((cur * 100 - 10) / 5));
        sb.setProgressTintList(android.content.res.ColorStateList.valueOf(Ui.ACCENT));
        sb.setThumbTintList(android.content.res.ColorStateList.valueOf(Ui.ACCENT));
        rv.setText(Math.round(cur * 100) + " % of the short side");
        sb.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean user) {
                float f = (10 + 5 * p) / 100f;
                rv.setText(Math.round(f * 100) + " % of the short side");
                prefs.edit().putFloat(PREF_ROI, f).apply();
            }
            @Override public void onStartTrackingTouch(SeekBar s) { }
            @Override public void onStopTrackingTouch(SeekBar s) { }
        });
        roi.addView(sb, Ui.lpm(this, -1, -2, 12));

        LinearLayout ci = section(col, "Camera");
        ci.addView(Ui.body(this, "What the phone's cameras offer: RAW formats and sizes, levels, high-speed modes."));
        ci.addView(Ui.button(this, "Camera info", Ui.Kind.TONAL, v -> showCameraInfo()), Ui.lpm(this, -1, -2, 12));

        LinearLayout rf = section(col, "Run files");
        TextView rft = Ui.body(this, "Bundled run files come with the app. Files in the app folder override a bundled "
            + "run of the same name:\n\nadb push <run>.json /sdcard/Android/data/" + getPackageName() + "/files/runs/\n\n"
            + "Results: Download/" + ResultStorage.DOWNLOAD_DIR + "/<folder>/, and a copy for adb:\n"
            + "adb pull /sdcard/Android/data/" + getPackageName() + "/files/results");
        rft.setTextSize(14);
        rft.setTextIsSelectable(true);
        rf.addView(rft);
        rf.addView(Ui.button(this, "Import run file", Ui.Kind.TONAL, v -> importRun()), Ui.lpm(this, -1, -2, 12));

        String ver = "?";
        try { ver = getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Exception ignored) { }
        col.addView(Ui.small(this, "anduril-cal " + ver + " · " + RunHost.device()), Ui.lpm(this, -1, -2, 24));
        root.addView(scroll(col), new LinearLayout.LayoutParams(-1, 0, 1f));
        setScreen("settings", root);
    }

    private void showCameraInfo() {
        TextView t = Ui.mono(this, CameraInfo.describe((CameraManager) getSystemService(Context.CAMERA_SERVICE)));
        t.setTextSize(11);
        t.setTextIsSelectable(true);
        t.setPadding(dp(20), dp(12), dp(20), dp(12));
        ScrollView sv = new ScrollView(this);
        sv.addView(t);
        new AlertDialog.Builder(this, DIALOG).setTitle("Camera info").setView(sv).setPositiveButton("Close", null).show();
    }
}
