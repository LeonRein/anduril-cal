// PC tests of the run logic (anducal.core) with a simulated light and camera. No JUnit: a main
// method; exits non-zero when a check fails. Run with native/test/run-tests.sh.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.test;

import anducal.core.CameraPort;
import anducal.core.ExposurePlanner;
import anducal.core.HeaderDecoder;
import anducal.core.Json;
import anducal.core.RunFile;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Random;

import static anducal.test.Sim.check;
import static anducal.test.Sim.info;

public final class Tests {
    static File out;

    public static void main(String[] args) throws Exception {
        Locale.setDefault(Locale.ROOT);
        out = new File(System.getProperty("out", "build/test-out"));
        deleteTree(out);
        out.mkdirs();
        List<String> only = Arrays.asList(args);
        long t0 = System.currentTimeMillis();
        if (only.isEmpty() || only.contains("json")) testJson();
        if (only.isEmpty() || only.contains("runfile")) testRunFiles();
        if (only.isEmpty() || only.contains("header")) testHeaderDecoder();
        if (only.isEmpty() || only.contains("plan")) testPlanner();
        if (only.isEmpty() || only.contains("hs")) testHsSearch();
        if (only.isEmpty() || only.contains("run")) testFullRuns();
        if (only.isEmpty() || only.contains("special")) testSpecialRuns();
        if (only.isEmpty() || only.contains("phone")) testPhoneTraces();
        System.out.printf("%d checks, %d failures (%.1f s)%n", Sim.checks, Sim.failures, (System.currentTimeMillis() - t0) / 1000.0);
        System.exit(Sim.failures == 0 ? 0 : 1);
    }

    static void deleteTree(File f) {
        File[] l = f.listFiles();
        if (l != null) for (File c : l) deleteTree(c);
        f.delete();
    }

    // ---------------------------------------------------------------- JSON

    static void testJson() {
        System.out.println("== json");
        Map<String, Object> m = Json.parseObject("{\"a\": 1, \"b\": [1.5, -2e3, true, null, \"x\\\"y\\u00e9\"], \"c\": {}}");
        check(m.get("a") instanceof Long && (Long) m.get("a") == 1, "integer -> Long");
        List<Object> b = Json.arr(m.get("b"), "b");
        check(b.get(0) instanceof Double && (Double) b.get(0) == 1.5, "1.5 -> Double");
        check((Double) b.get(1) == -2000.0, "-2e3");
        check(Boolean.TRUE.equals(b.get(2)) && b.get(3) == null, "true, null");
        check("x\"yé".equals(b.get(4)), "string escapes");
        check(new ArrayList<>(m.keySet()).equals(Arrays.asList("a", "b", "c")), "key order kept");
        String w = Json.write(m, 1);
        check(Json.write(Json.parse(w)).equals(Json.write(m)), "write / parse round trip");
        double x = 0.000012345678;
        check(Math.abs(Double.parseDouble(Json.num(x, 6)) / x - 1) < 1e-5, "number formatting " + Json.num(x, 6));
        check(Json.num(2.0, 6).equals("2") && Json.fixed(1.5000, 3).equals("1.5") && Json.num(Double.NaN, 3).equals("null"), "number formatting");
        boolean threw = false;
        try { Json.parse("{\"a\": 1,}"); } catch (IllegalArgumentException e) { threw = true; }
        check(threw, "invalid JSON rejected");
    }

    // ---------------------------------------------------------------- run files

    static void testRunFiles() throws IOException {
        System.out.println("== run files");
        for (String name : new String[]{"aux", "white", "main", "selftest"}) {
            RunFile r = Sim.load(name);
            check(r.name.equals(name), name + ": name");
            int ticks = 0;     // start_tick and total_ticks do not count the start wait (128 ticks)
            for (RunFile.Section s : r.sections) {
                ticks += s.aimTicks + s.headerTicks;
                check(s.aimTicks == (s.index == 0 || s.waitBefore ? 320 : 0), name + "/" + s.name + ": aim ticks " + s.aimTicks);
                check(s.startTick == ticks, name + "/" + s.name + ": start_tick " + s.startTick + " vs " + ticks);
                ticks += s.totalTicks + s.trailerTicks;
                check(s.setupTicks == ("hs".equals(s.camera.mode) ? 384 : 256), name + "/" + s.name + ": setup ticks " + s.setupTicks);
                check(s.startSyncRises.length == 3 && s.endSyncRises.length == 2, name + "/" + s.name + ": sync flashes");
                check(s.groups.size() >= 1 && s.groups.get(s.groups.size() - 1).gapEnd == s.endSyncStartTick,
                        name + "/" + s.name + ": last gap ends at the end sync");
                info(String.format("%s/%s: %s %d fps, %d groups, %.0f s", name, s.name, s.camera.mode, s.camera.fps,
                        s.groups.size(), s.totalTicks / 64.0));
            }
            check(ticks == r.totalTicks, name + ": total ticks " + ticks + " vs " + r.totalTicks);
        }
        // CRC-4/ITU: known values (tools/sequences.py crc4)
        check(RunFile.crc4(0, 16) == 0, "crc4(0)");
        check(Arrays.equals(RunFile.headerBits(1, 0, 208), new int[]{0, 0, 1, 0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0}),
                "header bits run 1 section 0 hash8 208 (from an older calibration.json)");
        int[] f = RunFile.decodeHeader(RunFile.headerBits(5, 17, 99));
        check(f != null && f[0] == 5 && f[1] == 17 && f[2] == 99, "decode header");
        int bad = 0;
        for (int k = 0; k < 20; k++) {
            int[] bits = RunFile.headerBits(3, 1, 73);
            bits[k] ^= 1;
            if (RunFile.decodeHeader(bits) == null) bad++;
        }
        check(bad == 20, "every single bit error is caught by the CRC (" + bad + "/20)");
        // a corrupted run file is rejected
        String text = new String(Files.readAllBytes(new File(System.getProperty("runs", "runs"), "selftest.json").toPath()), StandardCharsets.UTF_8);
        Map<String, Object> m = Json.parseObject(text);
        Map<String, Object> s0 = Json.obj(Json.arr(m.get("sections"), "s").get(0), "s0");
        List<Object> bits = Json.arr(Json.obj(s0.get("header"), "h").get("bits"), "bits");
        bits.set(19, ((Long) bits.get(19)) ^ 1L);
        boolean threw = false;
        try { RunFile.parse(Json.write(m)); } catch (IllegalArgumentException e) { threw = true; info("rejected: " + e.getMessage()); }
        check(threw, "run file with a wrong header bit rejected");
    }

    // ---------------------------------------------------------------- header decoder

    interface LightSetup { void apply(SimLight l, SimCamera c); }

    static final class Listener implements CameraPort.Events {
        final HeaderDecoder dec;
        final List<HeaderDecoder.Result> results = new ArrayList<>();
        final List<Map<String, Object>> events = new ArrayList<>();
        final List<String> trace = new ArrayList<>();
        final List<Double> traceT = new ArrayList<>();
        SimLight light;
        double from;
        Listener(RunFile run) { dec = new HeaderDecoder(run.protocol, run.tickHzNominal); }
        @Override public void onModeReady(CameraPort.Mode mode, String info) {}
        @Override public void onFrame(CameraPort.Frame f) {
            if (f.tNs / 1e9 < from) return;
            HeaderDecoder.Result r = dec.feed(f);
            events.addAll(dec.drainEvents());
            if (r != null) results.add(r);
            if (light != null && Boolean.getBoolean("trace")) {
                double t = f.tNs / 1e9;
                traceT.add(t);
                trace.add(String.format("%.3f light %.4f peak %.3f sat %.3f exp %.2f iso %d | lvl %.3f lo %.3f hi %.3f st %d %s",
                        t, light.at(t), f.peak, f.sat, f.exposureNs / 1e6, f.iso, dec.level(), dec.low(), dec.high(), dec.state(),
                        dec.darkRoom() ? "D" : "N"));
            }
        }
        @Override public void onVideoFrames(List<CameraPort.Frame> frames, boolean done, String videoFile) {}
        @Override public void onCameraError(String message) {}
    }

    /** listen through a whole run; returns the number of failures of this case */
    static void headerCase(String label, RunFile run, long seed, int fps, double listenFrom, LightSetup setup,
                           int expectHash8, boolean expectAll) {
        int before = Sim.failures;
        SimLight light = new SimLight(run, seed);
        light.autoClick = true;
        SimCamera cam = new SimCamera(light, seed + 7);
        cam.listenFps = fps;
        cam.dropProb = 0.0005;       // (the Pixel: no drops in listen mode; a lost frame can hide a 6-tick dark at 24 fps)
        Listener l = new Listener(run);
        l.from = listenFrom;
        l.light = light;
        cam.setEvents(l);
        light.startRun(1.0 + new Random(seed).nextDouble() * 2);
        light.requestClick(0, 2 + new Random(seed + 3).nextDouble() * 3);
        if (setup != null) setup.apply(light, cam);
        cam.configure(new CameraPort.Mode(CameraPort.Mode.LISTEN, fps, 0));
        while (!light.done() || cam.now < light.generatedUntil() + 1) {
            if (!cam.step()) break;
            if (cam.now > 3000) break;
        }
        int matched = 0;
        double maxErr = 0;
        for (HeaderDecoder.Result r : l.results) {
            SimLight.Truth t = light.truthOf(r.section);
            boolean ok = t != null && r.run == run.run && r.hash8 == expectHash8;
            check(ok, label + ": decoded " + r + " is a header the light played");
            if (!ok) continue;
            double err = Math.abs(r.endNs / 1e9 - t.headerEnd);
            maxErr = Math.max(maxErr, err);
            check(err <= 1.5 / fps + 0.012, String.format("%s: section %d header end off by %.1f ms", label, r.section, err * 1000));
            check(Math.abs(r.tickHz / light.hz - 1) < 0.015, String.format("%s: tick rate %.2f vs %.2f", label, r.tickHz, light.hz));
            matched++;
        }
        int played = 0;
        for (SimLight.Truth t : light.truth) if (t.headerStart >= listenFrom) played++;
        if (expectAll) check(matched == played, label + ": " + matched + " of " + played + " headers decoded (" + l.dec.lastProblem() + ")");
        if (expectAll && matched != played) {
            for (SimLight.Truth t : light.truth) {
                boolean got = false;
                for (HeaderDecoder.Result r : l.results) if (r.section == t.section) got = true;
                if (got) continue;
                info(String.format("    missed section %d: start mark at %.3f s, header end %.3f s; decoder events:", t.section, t.startRise, t.headerEnd));
                for (Map<String, Object> e : l.events) {
                    double et = ((Number) e.get("tNs")).doubleValue() / 1e9;
                    if (et > t.startRise - 6 && et < t.headerEnd + 0.5) info(String.format("      %.3f %s", et, e));
                }
                for (int i = 0; i < l.trace.size(); i++)
                    if (l.traceT.get(i) > t.startRise - 0.5 && l.traceT.get(i) < t.headerEnd + 0.3) System.out.println("        " + l.trace.get(i));
            }
        }
        info(String.format("%-44s %2d fps %.1f Hz: %d/%d headers, max end error %.1f ms, CRC errors %d%s", label, fps, light.hz, matched,
                played, maxErr * 1000, l.dec.crcErrors(), Sim.failures > before ? "  <-- FAILED" : ""));
    }

    /** ambient light (white) so that the dimmest section reference's spot is lit `a` by ambient, 1 - a by the light */
    static void ambientFraction(SimLight l, double a) {
        double ref = Double.MAX_VALUE;
        for (int s = 0; s < l.geometry.length; s++) ref = Math.min(ref, l.geometry[s] * l.run.sections.get(s).ref.expect);
        l.ambient = a / (1 - a) * ref;
    }

    static void testHeaderDecoder() throws IOException {
        System.out.println("== header decoder");
        RunFile self = Sim.load("selftest"), cal = Sim.load("aux"), sw = Sim.load("main");   // (aux: three sections without WAIT; main: a WAIT)
        long seed = 100;
        for (int fps : new int[]{24, 30, 60}) {
            for (int k = 0; k < 3; k++) {
                headerCase("selftest", self, seed++, fps, 0, null, self.hash8, true);
                headerCase("main", sw, seed++, fps, 0, null, sw.hash8, true);
            }
            headerCase("light already on when listening starts", self, seed++, fps, 0,
                    (l, c) -> l.preOnLevel = 0.5 + Math.random(), self.hash8, true);
            headerCase("listening starts in a setup window", self, seed++, fps, 16.5, null, self.hash8, false);
            headerCase("listening starts during the aim (light steadily on)", self, seed++, fps, 4.5, null, self.hash8, true);
            headerCase("WAIT blink bright", sw, seed++, fps, 0, (l, c) -> l.blinkLevel = 2.0, sw.hash8, true);
            headerCase("wrong hash", self, seed++, fps, 0, (l, c) -> l.hash8Override = (self.hash8 + 77) & 255, (self.hash8 + 77) & 255, true);
            headerCase("flicker in the dark", self, seed++, fps, 0, (l, c) -> { c.flickerProb = 0.02; c.flickerOnlyInDark = true; },
                    self.hash8, true);
            headerCase("flicker everywhere (no false headers)", sw, seed++, fps, 0, (l, c) -> c.flickerProb = 0.01, sw.hash8, false);
            headerCase("noisy, dim reference", self, seed++, fps, 0, (l, c) -> {
                for (int s = 0; s < l.geometry.length; s++) l.geometry[s] *= 0.02;
                l.ambient *= 30;
            }, self.hash8, true);
        }
        // real-world conditions: dark room with fast auto exposure and a mismatched exposure report,
        // lit rooms with mains flicker, a light spot covering only part of the ROI
        for (int fps : new int[]{24, 30, 60}) {
            for (int lagv : new int[]{1, -1, 0}) {
                final int lg = lagv;
                headerCase("dark room, bright, AE 5-15 frames, report lag " + lg, self, seed++, fps, 0, (l, c) -> {
                    for (int s = 0; s < l.geometry.length; s++) l.geometry[s] *= 5;
                    c.aeTau = 0.15; c.aeMaxStep = 1.6; c.reportLag = lg;
                }, self.hash8, true);
            }
            headerCase("dark room, dim, AE 5-15 frames, report lag 1", sw, seed++, fps, 0, (l, c) -> {
                for (int s = 0; s < l.geometry.length; s++) l.geometry[s] *= 0.1;
                c.aeTau = 0.1; c.aeMaxStep = 1.8; c.reportLag = 1;
            }, sw.hash8, true);
            double[][] lit = {{0.3, 0.2}, {0.5, 0.15}, {0.7, 0.1}};
            for (double[] a : lit)
                headerCase(String.format("lit room %.0f %%, 100 Hz flicker %.0f %%", a[0] * 100, a[1] * 100), self, seed++, fps, 0,
                        (l, c) -> { ambientFraction(l, a[0]); c.mainsFlicker = a[1]; }, self.hash8, true);
            headerCase("lit room 50 %, fast AE, report lag 1", sw, seed++, fps, 0, (l, c) -> {
                ambientFraction(l, 0.5); c.mainsFlicker = 0.1; c.aeTau = 0.1; c.aeMaxStep = 1.8; c.reportLag = 1;
            }, sw.hash8, true);
            headerCase("partial spot 30 %, lit room 30 %", self, seed++, fps, 0, (l, c) -> {
                ambientFraction(l, 0.3); c.spot = 0.3; c.mainsFlicker = 0.1;
            }, self.hash8, true);
            headerCase("partial spot 50 %, dark room, fast AE", self, seed++, fps, 0, (l, c) -> {
                c.spot = 0.5; c.aeTau = 0.12; c.aeMaxStep = 1.6; c.reportLag = 1;
            }, self.hash8, true);
            headerCase("lit 50 %, flicker 10 %, fast AE, lag -1, spot 50 %", sw, seed++, fps, 0, (l, c) -> {
                ambientFraction(l, 0.5); c.mainsFlicker = 0.1; c.aeTau = 0.1; c.aeMaxStep = 1.8; c.reportLag = -1; c.spot = 0.5;
            }, sw.hash8, true);
        }
        headerCase("aux (whole run, listening only, 3 sections back to back)", cal, seed++, 30, 0, null, cal.hash8, true);
    }

    // ---------------------------------------------------------------- exposure plans

    static void testPlanner() throws IOException {
        System.out.println("== exposure plans");
        SimCamera cam = new SimCamera(null, 1);
        Random rnd = new Random(5);
        for (String name : new String[]{"aux", "white", "main", "selftest"}) {
            RunFile run = Sim.load(name);
            for (RunFile.Section s : run.sections) {
                if (s.camera.isHs()) continue;
                ExposurePlanner.Limits lim = ExposurePlanner.Limits.of(cam, s.camera.fps);
                int limitedMax = 0, cases = 0;
                StringBuilder lim1 = new StringBuilder();
                for (int k = 0; k < 40; k++) {
                    double lref = Math.exp(Math.log(0.01) + rnd.nextDouble() * Math.log(10 / 0.01));
                    ExposurePlanner p = new ExposurePlanner(s, lim);
                    p.planFrom(lref / s.ref.expect, "test");
                    int limited = 0;
                    for (int g = 0; g < s.groups.size(); g++) {
                        ExposurePlanner.Setting st = p.setting(g);
                        ExposurePlanner.GroupPlan gp = p.plan(g);
                        check(st.exposureNs >= cam.minExposureNs() && st.exposureNs <= cam.maxExposureNs(s.camera.fps)
                                && st.iso >= cam.minIso() && st.iso <= cam.maxIso(), name + "/" + s.name + ": within the camera limits");
                        if (s.camera.pwmMs > 0)
                            check(st.exposureNs % (s.camera.pwmMs * 1000000L) == 0, name + "/" + s.name + ": exposure a PWM multiple");
                        double peak = gp.predictedPeak;
                        if (gp.limited == null) {
                            check(peak >= (gp.headroom ? 0.3 / ExposurePlanner.UNSEEN : 0.3) && peak <= 0.7, String.format("%s/%s L=%.3g group %d: predicted peak %.2f", name, s.name, lref, g, peak));
                        } else {
                            limited++;
                            boolean ok = peak <= 0.7 || "min-exposure".equals(gp.limited) && gp.iso == cam.minIso();
                            check(ok, String.format("%s/%s group %d limited (%s) with predicted peak %.2f", name, s.name, g, gp.limited, peak));
                            if (k == 0) lim1.append(String.format(" g%d %.3f", g, peak));
                        }
                    }
                    limitedMax = Math.max(limitedMax, limited);
                    cases++;
                }
                info(String.format("%s/%s: %d plans, at most %d of %d groups limited by the camera%s", name, s.name, cases, limitedMax,
                        s.groups.size(), lim1.length() > 0 ? " (e.g." + lim1 + ")" : ""));
            }
        }
        // the setup search: a toy camera (applies settings at once) finds S
        List<RunFile.Section> setupSections = new ArrayList<>(Sim.load("aux").sections);
        setupSections.addAll(Sim.load("main").sections);
        for (RunFile.Section s : setupSections) {
            ExposurePlanner p = new ExposurePlanner(s, ExposurePlanner.Limits.of(cam, s.camera.fps));
            double lref = 0.1;
            ExposurePlanner.Setting st = p.startSetup(-1);
            int n = 0;
            while (!p.planned() && n++ < 100) {
                CameraPort.Frame f = new CameraPort.Frame();
                f.exposureNs = st.exposureNs;
                f.iso = st.iso;
                double v = lref * st.x();
                f.peak = Math.min(1, v);
                f.sat = v > 1 ? 1 : 0;
                ExposurePlanner.Setting nx = p.onSetupFrame(f);
                if (nx != null) st = nx;
            }
            check(p.planned() && Math.abs(p.refL() / lref - 1) < 0.01, "setup search finds the reference: " + s.name + " " + p.refL());
            info(String.format("setup search %s: %d frames", s.name, n));
        }
    }

    // ---------------------------------------------------------------- hs AE search

    static void testHsSearch() {
        System.out.println("== hs auto exposure search");
        for (double base : new double[]{0.05, 0.18, 0.4, 0.9, 3.0, 20.0}) {
            for (double step : new double[]{1.0 / 3, 1.0 / 6, 0.5}) {
                ExposurePlanner.Hs h = new ExposurePlanner.Hs(step);
                h.start(0);
                int comp = 0;
                boolean lock = false;
                long t = 0;
                int frames = 0;
                double m = 0;
                double ae = 0.36;   // the camera's own AE target for the ROI (linear)
                while (!lock && frames < 3000) {
                    t += 4166667;
                    frames++;
                    double lim = 2 / step;
                    double c = Math.max(-lim, Math.min(lim, comp));
                    double v = ae * Math.pow(2, c * step) * (base > 1 ? Math.min(base, 2.5) : 1);   // bright: AE limited
                    CameraPort.Frame f = new CameraPort.Frame();
                    f.tNs = t;
                    f.peak = Math.min(1, v);
                    f.sat = v > 0.98 * 0.8 ? Math.min(1, (v * 1.2 - 0.98) / (0.4 * v)) : 0;
                    m = f.peak * 255;
                    ExposurePlanner.Hs.Command cmd = h.onFrame(f);
                    if (cmd != null) { comp = cmd.comp; lock = cmd.lock; }
                }
                // in the band, or (coarse steps / compensation limit) explained in a note and not clipped
                boolean ok = lock && (m >= 178 && m <= 222 || (!h.notes().isEmpty() || Math.abs(comp) >= Math.round(2 / step)) && m < 250);
                check(ok, String.format("hs search base %.2f step %.2f: locked %s at %.0f comp %d", base, step, lock, m, comp));
            }
        }
        info("hs search: all cases locked");
        // the camera's own compensation range: a very bright reference needs more than -2 EV
        for (double step : new double[]{1.0 / 3, 1.0 / 6}) {
            for (int range : new int[]{2, 4}) {
                int lim = (int) Math.round(range / step);
                ExposurePlanner.Hs h = new ExposurePlanner.Hs(step, -lim, lim);
                h.start(0);
                int comp = 0;
                boolean lock = false;
                double m = 0;
                long t = 0;
                for (int fr = 0; fr < 3000 && !lock; fr++) {
                    t += 4166667;
                    double v = 0.36 * 20 * Math.pow(2, Math.max(-lim, Math.min(lim, comp)) * step);   // ~3 EV too bright
                    CameraPort.Frame f = new CameraPort.Frame();
                    f.tNs = t;
                    f.peak = Math.min(1, v);
                    f.sat = v > 0.98 * 0.8 ? Math.min(1, (v * 1.2 - 0.98) / (0.4 * v)) : 0;
                    m = f.peak * 255;
                    ExposurePlanner.Hs.Command cmd = h.onFrame(f);
                    if (cmd != null) { comp = cmd.comp; lock = cmd.lock; }
                }
                if (range == 4) check(lock && m >= 178 && m <= 222 && !h.clipsAtMinimum(),
                        String.format("hs with a +-4 EV camera range (step %.2f): locked at %.0f, comp %d", step, m, comp));
                else check(lock && h.clipsAtMinimum(), String.format("hs with +-2 EV: clipping at the minimum reported (step %.2f)", step));
            }
        }
    }

    // ---------------------------------------------------------------- full runs

    static void testFullRuns() throws IOException {
        System.out.println("== full runs");
        long seed = 1000;
        // -Dstress=<run name>: that run with 20 more seeds (the light's brightness differs per seed; a light too
        // bright for the shortest exposure at the lowest ISO clips, and the planner does not mark the later
        // groups as limited: aux and white fail that way on about a third of the seeds)
        if (System.getProperty("stress") != null) {
            for (int k = 0; k < 20; k++) fullRun(Sim.load(System.getProperty("stress")), 5000 + k, null);
            return;
        }
        for (String name : new String[]{"selftest", "main", "aux"}) {
            int n = "selftest".equals(name) ? 4 : 1;
            for (int k = 0; k < n; k++) fullRun(Sim.load(name), seed++, null);
        }
        fullRun(Sim.load("aux"), seed++, r -> {
            r.light.colorR = 2.6;             // red much brighter than the model: clipping, halving, S correction
            r.light.colorB = 0.55;
            r.cam.listenFps = 24;
        });
        fullRun(Sim.load("selftest"), seed++, r -> r.cam.listenFps = 60);
        // a light spot with a hot centre (5 % of the ROI pixels at 2.5x the mean: they clip at a mean of 0.39):
        // the planner lowers its target, no clipping in the groups
        for (int k = 0; k < 2; k++)
            fullRun(Sim.load("selftest"), seed++, r -> { r.cam.hotFrac = 0.05; r.cam.hotGain = 2.5; r.minPeak = 0.2; r.maxPeak = 0.39;
                r.hsMinLevel = 80; });   // (hs: no clipped pixels allowed, so the hot centre keeps the mean low)
        // as measured on a Pixel: manual exposure 5 frames late, ISO rounded by the sensor
        for (String name : new String[]{"selftest", "main", "aux"})
            fullRun(Sim.load(name), seed++, r -> { r.cam.manualDelay = 5; r.cam.roundIso = true; r.cam.dropProb = 0.0005; });
        // the white run (3C): own seeds, so the runs above keep theirs
        seed = 2000;
        fullRun(Sim.load("white"), seed++, null);
        fullRun(Sim.load("white"), seed++, r -> { r.cam.manualDelay = 5; r.cam.roundIso = true; r.cam.dropProb = 0.0005; });
    }

    interface RunSetup { void apply(Sim.Run r); }

    static Sim.Run fullRun(RunFile run, long seed, RunSetup setup) throws IOException {
        int before = Sim.failures;
        File base = new File(out, run.name + "-" + seed);
        Sim.Run r = new Sim.Run(run, seed, base);
        if (setup != null) setup.apply(r);
        long wall = System.currentTimeMillis();
        r.go(4000);
        String label = run.name + " seed " + seed;
        check(r.user.finished, label + ": finished");
        check(r.user.ok, label + ": ok (" + r.user.summary + ")");
        boolean aim = false;
        for (String l : r.user.log) if (l.contains("status Aim: put the light spot into the square")) aim = true;
        check(aim, label + ": the aim status was shown while the light was steadily on");
        File dir = r.store.dir;
        Map<String, Object> rj = Json.parseObject(read(new File(dir, "run.json")));
        check("anduril-cal-run-result".equals(rj.get("format")), label + ": run.json format");
        check(rj.get("cameraFacts") instanceof Map && "simulated".equals(Json.obj(rj.get("cameraFacts"), "cf").get("sensor")),
                label + ": run.json cameraFacts");
        List<Object> secs = Json.arr(rj.get("sections"), "sections");
        check(secs.size() == run.sections.size(), label + ": run.json sections");
        for (int i = 0; i < run.sections.size(); i++) {
            RunFile.Section s = run.sections.get(i);
            Map<String, Object> e = Json.obj(secs.get(i), "s");
            check("ok".equals(e.get("status")), label + "/" + s.name + ": status " + e.get("status") + " " + e.get("notes"));
            File f = new File(dir, i + "-" + s.name + ".json");
            check(f.isFile(), label + ": " + f.getName() + " written");
            if (!f.isFile()) continue;
            Map<String, Object> rec = Json.parseObject(read(f));
            checkSection(label, r, s, rec);
            if (s.camera.isHs()) check(new File(dir, i + "-" + s.name + ".mp4").isFile(), label + ": video kept");
        }
        info(String.format("%s: %s, light %.2f Hz, %.0f s simulated in %.1f s%s", label, r.user.ok ? "ok" : "FAILED", r.light.hz,
                r.cam.now, (System.currentTimeMillis() - wall) / 1000.0, Sim.failures > before ? "  <-- FAILED" : ""));
        if (Sim.failures > before) {
            int from = Math.max(0, r.user.log.size() - 60);
            for (String l : r.user.log.subList(from, r.user.log.size())) System.out.println("    | " + l);
        }
        return r;
    }

    static String read(File f) throws IOException {
        return new String(Files.readAllBytes(f.toPath()), StandardCharsets.UTF_8);
    }

    static double[] col(Map<String, Object> samples, String k) {
        List<Object> l = Json.arr(samples.get(k), k);
        double[] a = new double[l.size()];
        for (int i = 0; i < a.length; i++) a[i] = l.get(i) == null ? Double.NaN : ((Number) l.get(i)).doubleValue();
        return a;
    }

    static void checkSection(String label, Sim.Run r, RunFile.Section s, Map<String, Object> rec) {
        String lb = label + "/" + s.name;
        SimLight.Truth tr = r.light.truthOf(s.index);
        double hz = r.light.hz;
        check("anduril-cal-recording".equals(rec.get("format")) && Json.optNum(rec, "version", 0) == 1, lb + ": format");
        check(s.name.equals(rec.get("sequence")) && Json.optNum(rec, "section", -1) == s.index, lb + ": sequence / section");
        check(rec.get("cameraFacts") instanceof Map, lb + ": cameraFacts");
        check("complete".equals(rec.get("stopReason")), lb + ": stopReason " + rec.get("stopReason") + " " + rec.get("notes"));
        Map<String, Object> smp = Json.obj(rec.get("samples"), "samples");
        double[] t = col(smp, "t"), r_ = col(smp, "r"), g = col(smp, "g"), b = col(smp, "b"), sat = col(smp, "sat"),
                exp = col(smp, "exposureMs"), iso = col(smp, "iso");
        int n = t.length;
        for (String k : new String[]{"frame", "r", "g", "b", "sat", "exposureMs", "iso"})
            check(Json.arr(smp.get(k), k).size() == n, lb + ": column " + k + " length");
        boolean mono = true;
        for (int i = 1; i < n; i++) if (!(t[i] > t[i - 1])) mono = false;
        check(mono, lb + ": t increasing");
        double base = ((Number) rec.get("t0Ns")).doubleValue() / 1e9;
        double hEnd = base + Json.num(rec.get("headerEndT"), "headerEndT") / 1000;
        check(Math.abs(hEnd - tr.headerEnd) <= 1.0 / r.cam.listenFps + 0.012,
                String.format("%s: headerEndT off by %.1f ms", lb, (hEnd - tr.headerEnd) * 1000));
        double tickHz = Json.num(rec.get("tickHz"), "tickHz");
        check(Math.abs(tickHz / hz - 1) < 0.004, String.format("%s: tick rate %.3f vs %.3f", lb, tickHz, hz));
        double endT = base + Json.optNum(rec, "endSyncT", Double.NaN) / 1000;
        double trueEnd = tr.setupStart + (s.endSyncRises[s.endSyncRises.length - 1] + 16) / hz;
        check(Math.abs(endT - trueEnd) < 2.0 / Math.min(s.camera.fps, 60) + 0.02,
                String.format("%s: end sync at %.3f, true %.3f", lb, endT, trueEnd));
        double first = base + t[0] / 1000, last = base + t[n - 1] / 1000;
        double tick0 = (first - tr.setupStart) * hz, tick1 = (last - tr.setupStart) * hz;
        check(tick0 < s.setupTicks - 64, String.format("%s: first sample at tick %.0f (setup window %d)", lb, tick0, s.setupTicks));
        check(tick1 > s.endSyncRises[s.endSyncRises.length - 1] + 16, String.format("%s: last sample at tick %.0f", lb, tick1));
        int fps = s.camera.fps;
        double expected = (last - first) * fps * (s.camera.isHs() ? 1 : 1 - r.cam.dropProb);
        check(Math.abs(n / expected - 1) < 0.03, String.format("%s: %d samples, expected %.0f", lb, n, expected));
        if (s.camera.isHs()) {
            Map<String, Object> cm = Json.obj(rec.get("camera"), "camera");
            check("video".equals(cm.get("samplesFrom")), lb + ": samples from the video");
            boolean constant = true;
            for (int i = 1; i < n; i++) if (exp[i] != exp[0] || iso[i] != iso[0]) constant = false;
            check(constant, lb + ": hs exposure constant (AE locked)");
            double lockLevel = -1;
            for (Object o : Json.arr(rec.get("aeLog"), "aeLog")) {
                Map<String, Object> e = Json.obj(o, "e");
                if ("lock".equals(e.get("phase"))) lockLevel = Json.optNum(e, "level", -1);
            }
            check(lockLevel >= r.hsMinLevel && lockLevel <= 222, lb + ": AE locked with the reference at " + lockLevel);
            check(rec.get("exposureLockedT") != null, lb + ": exposureLockedT");
            return;
        }
        check(Boolean.TRUE.equals(rec.get("linear")), lb + ": linear");
        Map<String, Object> plan = Json.obj(rec.get("exposurePlan"), "exposurePlan");
        List<Object> gplans = Json.arr(plan.get("groups"), "groups");
        double lockedT = Json.num(rec.get("exposureLockedT"), "exposureLockedT");
        double bodyT = tr.setupStart + s.bodyStartTick / hz;
        check(base + lockedT / 1000 < bodyT, lb + ": exposure locked before the body");
        // ---- exposure changes only in gaps or after clipping ----
        double[] peak = new double[n];
        double[] tick = new double[n];
        for (int i = 0; i < n; i++) {
            double x = exp[i] * iso[i] / 100;
            peak[i] = Math.max(r_[i], Math.max(g[i], b[i])) * x / SimCamera.WHITE;
            tick[i] = (base + t[i] / 1000 - tr.setupStart) * hz;
        }
        int badChanges = 0, gapChanges = 0, clipChanges = 0, badClips = 0;
        for (int i = 1; i < n; i++) {
            if (tick[i] < s.bodyStartTick || tick[i] > s.endSyncStartTick) continue;
            boolean clippedNow = sat[i] > 0.005 || peak[i] > 0.9;
            if (clippedNow && inLitGroup(s, tick[i])) {
                boolean reacted = false;
                for (int j = i + 1; j < Math.min(n, i + 8); j++) if (exp[j] * iso[j] < exp[i] * iso[i] * 0.99) reacted = true;
                int gi = groupAt(s, tick[i]);
                boolean atMin = gi >= 0 && "min-exposure".equals(Json.obj(gplans.get(gi), "g").get("limited"));
                boolean minExp = exp[i] <= Json.num(plan.get("minExposureMs"), "min") * 1.001;
                if (!reacted && !atMin && !minExp) {
                    if (badClips++ < 3) info(String.format("%s: clipped frame at tick %.1f (group %d, %.3f ms ISO %.0f, sat %.3f)", lb, tick[i], gi, exp[i], iso[i], sat[i]));
                }
            }
            if (Math.abs(exp[i] - exp[i - 1]) <= 0.005 * exp[i - 1] && iso[i] == iso[i - 1]) continue;
            if (inGapDark(s, tick[i - 1]) && inGapDark(s, tick[i])) { gapChanges++; continue; }
            boolean clipBefore = false;
            for (int j = Math.max(0, i - 8); j < i; j++) if (sat[j] > 0.005 || peak[j] > 0.9) clipBefore = true;
            if (clipBefore && exp[i] * iso[i] < exp[i - 1] * iso[i - 1] * 0.99) { clipChanges++; continue; }
            badChanges++;
            check(false, String.format("%s: exposure change %.3f -> %.3f ms at tick %.0f outside a gap", lb, exp[i - 1], exp[i], tick[i]));
        }
        check(badClips == 0, lb + ": " + badClips + " clipped body frames without a reaction");
        // ---- every group's brightest step at 30-70 % (unless the camera limits it) ----
        StringBuilder tab = new StringBuilder();
        java.util.Set<String> seenLeds = new java.util.HashSet<>();
        for (int gi = 0; gi < s.groups.size(); gi++) {
            RunFile.Group gr = s.groups.get(gi);
            Map<String, Object> gp = Json.obj(gplans.get(gi), "g");
            Object limited = gp.get("limited");
            List<Double> pk = new ArrayList<>();
            for (int i = 0; i < n; i++) {
                double a = tick[i], e = a + exp[i] / 1000 * hz;
                RunFile.Step st0 = s.stepAt(a), st1 = s.stepAt(e);
                if (st0 == null || st1 == null || st0.group != gi || st0.index != st1.index) continue;
                if (st0.expect < 0.98 * gr.maxExpect) continue;
                pk.add(peak[i]);
            }
            // after a clipping halving only the frames after it count
            double med = Double.NaN;
            if (!pk.isEmpty()) {
                List<Double> tail = pk.subList(pk.size() / 2, pk.size());
                List<Double> sorted = new ArrayList<>(tail);
                java.util.Collections.sort(sorted);
                med = sorted.get(sorted.size() / 2);
            }
            int clips = (int) Json.optNum(gp, "clips", 0);
            tab.append(String.format(" g%d:%.2f@%sms/%d%s%s%s", gi, med, Json.num(Json.optNum(gp, "exposureMs", 0), 3), (int) Json.optNum(gp, "iso", 0),
                    limited != null ? "(" + limited + ")" : "", clips > 0 ? "(clip)" : "", Boolean.TRUE.equals(gp.get("headroom")) ? "(headroom)" : ""));
            check(!pk.isEmpty(), lb + ": group " + gi + " has frames on its brightest step");
            if (pk.isEmpty()) continue;
            boolean head = Boolean.TRUE.equals(gp.get("headroom"));
            // the first group of an LED other than the reference's is planned from the model (its S is not
            // measured yet): it may be off by the LED's model error, the next groups are corrected
            String led = gr.led();
            boolean firstOfLed = led != null && !led.equals(s.ref.led) && seenLeds.add(led);
            if (led != null) seenLeds.add(led);
            double lower = firstOfLed ? 0.1 : head ? r.minPeak / ExposurePlanner.UNSEEN : r.minPeak;
            if (limited == null) check(med >= lower && med <= r.maxPeak,
                    String.format("%s: group %d brightest step at %.2f peak", lb, gi, med));
            else if ("max-exposure".equals(limited)) check(med <= 0.9, String.format("%s: limited group %d at %.2f peak", lb, gi, med));
        }
        info(String.format("%s: peaks%s; changes: %d in gaps, %d on clipping", lb, tab, gapChanges, clipChanges));
    }

    static int groupAt(RunFile.Section s, double tick) {
        RunFile.Step st = s.stepAt(tick);
        return st == null ? -1 : st.group;
    }

    static boolean inLitGroup(RunFile.Section s, double tick) {
        RunFile.Step st = s.stepAt(tick);
        return st != null && st.group >= 0 && !"gap".equals(st.tag) && st.lit();
    }

    /** inside the dark stretch around a gap (from the last lit step before it to the first lit step after it) */
    static boolean inGapDark(RunFile.Section s, double tick) {
        for (RunFile.Group gr : s.groups) {
            int a = gr.gapStart, b = gr.gapEnd;
            for (int k = s.stepAt(a).index - 1; k >= 0 && !s.steps.get(k).lit(); k--) a = s.steps.get(k).startTick;
            for (int k = s.stepAt(b - 1).index + 1; k < s.steps.size() && !s.steps.get(k).lit(); k++) b = s.steps.get(k).endTick();
            if (tick >= a && tick <= b) return true;
        }
        return false;
    }

    // ---------------------------------------------------------------- real phone traces

    /** listen-mode frames of an anduril-cal-trace file (frames.rows = [tNs, mode, r, g, b, peak, sat, exposureNs, iso]) */
    static List<CameraPort.Frame> traceFrames(File f) throws IOException {
        Map<String, Object> d = Json.parseObject(read(f));
        List<CameraPort.Frame> out = new ArrayList<>();
        long n = 0;
        for (Object o : Json.arr(Json.obj(d.get("frames"), "frames").get("rows"), "rows")) {
            List<Object> r = Json.arr(o, "row");
            if (!"l".equals(r.get(1))) continue;
            CameraPort.Frame fr = new CameraPort.Frame();
            fr.tNs = ((Number) r.get(0)).longValue();
            fr.frame = n++;
            fr.r = ((Number) r.get(2)).doubleValue(); fr.g = ((Number) r.get(3)).doubleValue(); fr.b = ((Number) r.get(4)).doubleValue();
            fr.peak = ((Number) r.get(5)).doubleValue(); fr.sat = ((Number) r.get(6)).doubleValue();
            fr.exposureNs = ((Number) r.get(7)).longValue(); fr.iso = ((Number) r.get(8)).intValue();
            out.add(fr);
        }
        return out;
    }

    /** frames of a listen-<n>.json file (RunController's diagnostics) */
    static List<CameraPort.Frame> listenFrames(File f) throws IOException {
        Map<String, Object> d = Json.parseObject(read(f));
        Map<String, Object> fr = Json.obj(d.get("frames"), "frames");
        long t0 = ((Number) d.get("t0Ns")).longValue();
        List<Object> t = Json.arr(fr.get("t"), "t");
        List<CameraPort.Frame> out = new ArrayList<>();
        String[] k = {"r", "g", "b", "peak", "sat", "exposureMs", "iso"};
        List<List<Object>> cols = new ArrayList<>();
        for (String c : k) cols.add(Json.arr(fr.get(c), c));
        for (int i = 0; i < t.size(); i++) {
            CameraPort.Frame x = new CameraPort.Frame();
            x.tNs = t0 + Math.round(((Number) t.get(i)).doubleValue() * 1e6);
            x.frame = i;
            x.r = num(cols.get(0).get(i)); x.g = num(cols.get(1).get(i)); x.b = num(cols.get(2).get(i));
            x.peak = num(cols.get(3).get(i)); x.sat = num(cols.get(4).get(i));
            x.exposureNs = Math.round(num(cols.get(5).get(i)) * 1e6);
            x.iso = (int) num(cols.get(6).get(i));
            out.add(x);
        }
        return out;
    }

    static double num(Object o) { return ((Number) o).doubleValue(); }

    /** a camera that only records what the controller asks for (frames are fed by the test) */
    static final class StubCamera implements CameraPort {
        final List<String> calls = new ArrayList<>();
        @Override public void setEvents(Events e) {}
        @Override public void configure(Mode mode) { calls.add("configure " + mode.kind); }
        @Override public void setManualExposure(long exposureNs, int iso) { calls.add("manual"); }
        @Override public void setAutoExposure(int compensationSteps, boolean lock) { calls.add("ae"); }
        @Override public long minExposureNs() { return 20000; }
        @Override public long maxExposureNs(int fps) { return (long) (1e9 / fps * 0.97); }
        @Override public int minIso() { return 50; }
        @Override public int maxIso() { return 3200; }
        @Override public double aeStepEv() { return 1.0 / 3; }
        @Override public void startVideo(String name) {}
        @Override public void stopVideo() {}
        @Override public void close() {}
    }

    static void testPhoneTraces() throws IOException {
        System.out.println("== real phone traces");
        File fx = new File(System.getProperty("fixtures", "native/test/fixtures"), "phone-dark-room-selftest-trace.json");
        // the run file of the time (selftest was run 3, 3C, hash8 73), frozen with the traces
        RunFile self = RunFile.parse(read(new File(fx.getParentFile(), "selftest-497da07a.json")));
        List<CameraPort.Frame> frames = traceFrames(fx);
        HeaderDecoder dec = new HeaderDecoder(self.protocol, self.tickHzNominal);
        HeaderDecoder.Result got = null;
        long t0 = frames.get(0).tNs;
        for (CameraPort.Frame f : frames) {
            HeaderDecoder.Result r = dec.feed(f);
            if (r != null && got == null) got = r;
        }
        check(got != null && got.run == 3 && got.section == 0 && got.hash8 == 73,
                "phone trace (dark room, free AE): selftest section 0 header decoded: " + got);
        if (got != null) {
            double end = (got.endNs - t0) / 1e9;
            info(String.format("phone trace: %s, code end at %.3f s (setup window from 12.505 s)", got, end));
            check(Math.abs(end + 24 / got.tickHz - 12.505) < 0.06, "phone trace: setup window start predicted within 60 ms");
        }
        // the run that worked on the phone: both headers
        List<HeaderDecoder.Result> all = new ArrayList<>();
        HeaderDecoder d2 = new HeaderDecoder(self.protocol, self.tickHzNominal);
        for (CameraPort.Frame f : traceFrames(new File(fx.getParentFile(), "phone-dark-room-selftest-ok-trace.json"))) {
            HeaderDecoder.Result r = d2.feed(f);
            if (r != null) all.add(r);
        }
        check(all.size() == 2 && all.get(0).section == 0 && all.get(1).section == 1 && all.get(1).hash8 == 73,
                "phone trace of a complete selftest: both headers decoded " + all);
        // listen-<n>.json from the phone (paper on the light head, after the WAIT and the aim, AE swinging):
        // the file ends at the periodic 60 s write in the middle of the code: the start mark and the first
        // 8 bits must decode and match run 4, section 1 (kick-tune), hash8 of high.json; no break
        {
            File fdir = fx.getParentFile();
            RunFile high = RunFile.parse(read(new File(fdir, "high.json")));
            HeaderDecoder d3 = new HeaderDecoder(high.protocol, high.tickHzNominal);
            List<Map<String, Object>> ev = new ArrayList<>();
            for (CameraPort.Frame f : listenFrames(new File(fdir, "phone-high-kick-tune-listen.json"))) {
                d3.feed(f);
                ev.addAll(d3.drainEvents());
            }
            int[] want = RunFile.headerBits(high.run, 1, high.hash8);
            boolean mark = false, broken = false;
            List<Integer> bits = new ArrayList<>();
            for (Map<String, Object> e : ev) {          // (the last start mark's code)
                if ("start mark".equals(e.get("event"))) { mark = true; broken = false; bits.clear(); }
                else if (mark && "code broken".equals(e.get("event"))) broken = true;
                else if (mark && !broken && "bit".equals(e.get("event"))) bits.add(((Number) e.get("value")).intValue());
            }
            boolean match = bits.size() >= 8;
            for (int k = 0; k < bits.size() && k < want.length; k++) if (bits.get(k) != want[k]) match = false;
            check(mark && !broken && match, "phone listen file (high, kick-tune): start mark and bits " + bits + " match run "
                    + high.run + " section 1 hash8 " + high.hash8);
            info("phone listen file (high): bits so far " + bits + " (the file ends in the code)");
            // the earlier attempt with the AE locked from the hs section: not decodable, and no false header
            HeaderDecoder d4 = new HeaderDecoder(high.protocol, high.tickHzNominal);
            int wrong = 0;
            for (CameraPort.Frame f : listenFrames(new File(fdir, "phone-high-ae-locked-listen.json"))) {
                HeaderDecoder.Result r = d4.feed(f);
                if (r != null && !(r.run == high.run && r.hash8 == high.hash8 && r.section < high.sections.size())) wrong++;
            }
            check(wrong == 0, "phone listen file with a locked AE: no false header");
        }
        // through the controller: it must accept the header and switch to the section's camera mode
        StubCamera cam = new StubCamera();
        Sim.DirStorage store = new Sim.DirStorage(new File(out, "phone-trace"));
        anducal.core.RunUi ui = new anducal.core.RunUi() {
            @Override public void status(String h, String d) {}
            @Override public void progress(int section, String name, String phase, double fraction) {}
            @Override public void note(String text) {}
            @Override public void finished(boolean ok, String summary) {}
        };
        anducal.core.RunController ctl = new anducal.core.RunController(self, cam, ui, store, "test", "phone trace");
        ctl.start();
        ctl.onModeReady(new CameraPort.Mode(CameraPort.Mode.LISTEN, 30, 0), "trace");
        for (CameraPort.Frame f : frames) {
            ctl.onFrame(f);
            if (cam.calls.contains("configure raw")) break;
        }
        check(cam.calls.contains("configure raw"), "phone trace through RunController: header accepted, RAW configured " + cam.calls);
        ctl.stop();
    }

    // ---------------------------------------------------------------- stop, wrong run, missed section

    static void testSpecialRuns() throws IOException {
        System.out.println("== stop, wrong hash, missed section");
        // stop in the middle of the raw section
        {
            RunFile run = Sim.load("selftest");
            Sim.Run r = new Sim.Run(run, 501, new File(out, "stop-raw"));
            r.ctl.start();
            while (!r.user.finished && r.cam.now < 4000) {
                r.cam.step();
                SimLight.Truth t = r.light.truthOf(0);
                if (t != null && r.cam.now > t.setupStart + 10) { r.ctl.stop(); break; }
            }
            check(r.user.finished && !r.user.ok, "stop: finished, not ok");
            Map<String, Object> rec = Json.parseObject(read(new File(r.store.dir, "0-selftest-raw.json")));
            check("stopped".equals(rec.get("stopReason")), "stop: section saved as stopped");
            check(Json.arr(Json.obj(rec.get("samples"), "s").get("t"), "t").size() > 300, "stop: samples saved");
            check(new File(r.store.dir, "run.json").isFile(), "stop: run.json written");
        }
        // stop during the hs section
        {
            RunFile run = Sim.load("selftest");
            Sim.Run r = new Sim.Run(run, 502, new File(out, "stop-hs"));
            r.ctl.start();
            while (!r.user.finished && r.cam.now < 4000) {
                r.cam.step();
                SimLight.Truth t = r.light.truthOf(1);
                if (t != null && r.cam.now > t.setupStart + 9) { r.ctl.stop(); break; }
            }
            check(r.user.finished && !r.user.ok, "stop hs: finished, not ok");
            Map<String, Object> rec = Json.parseObject(read(new File(r.store.dir, "1-selftest-hs.json")));
            check("stopped".equals(rec.get("stopReason")), "stop hs: saved as stopped");
            check("live".equals(Json.obj(rec.get("camera"), "c").get("samplesFrom")), "stop hs: live samples");
            check(r.cam.calls.get(r.cam.calls.size() - 1).endsWith("stopVideo"), "stop hs: video stopped");
            Map<String, Object> rj = Json.parseObject(read(new File(r.store.dir, "run.json")));
            List<Object> secs = Json.arr(rj.get("sections"), "s");
            check("ok".equals(Json.obj(secs.get(0), "0").get("status")), "stop hs: section 0 ok");
        }
        // the light plays another version of the run: warned, never started
        {
            RunFile run = Sim.load("selftest");
            Sim.Run r = new Sim.Run(run, 503, new File(out, "wrong-hash"));
            r.light.hash8Override = (run.hash8 + 1) & 255;
            r.ctl.start();
            while (!r.user.finished && r.cam.now < 60) r.cam.step();
            boolean warned = false;
            for (String l : r.user.log) if (l.contains("different version")) warned = true;
            check(warned, "wrong hash: the user is told");
            check(!r.user.finished, "wrong hash: the run did not start a section");
            r.ctl.stop();
            check(r.user.finished && !r.user.ok, "wrong hash: stop ends it");
            Map<String, Object> lj = Json.parseObject(read(new File(r.store.dir, "listen-1.json")));
            check("anduril-cal-listen".equals(lj.get("format")), "wrong hash: listen-1.json written");
            boolean rejected = false;
            for (Object o : Json.arr(lj.get("listenLog"), "log")) if ("header rejected".equals(Json.obj(o, "e").get("event"))) rejected = true;
            check(rejected, "wrong hash: the rejected header is in the listen log");
            check(Json.arr(Json.obj(lj.get("frames"), "f").get("t"), "t").size() > 100, "wrong hash: listen frames written");
        }
        // the light is never started: listen-1.json every 60 s and at the stop, with at most the last 90 s
        {
            RunFile run = Sim.load("selftest");
            Sim.Run r = new Sim.Run(run, 505, new File(out, "never-started"));
            r.light.startRun(1e9);
            r.ctl.start();
            String diag = "";
            while (!r.user.finished && r.cam.now < 70) {
                r.cam.step();
                if (r.cam.now > 10 && diag.isEmpty()) diag = r.ctl.listenDiagnostic();
            }
            info("listenDiagnostic: " + diag);
            check(diag.startsWith("light "), "listenDiagnostic while listening");
            File lf = new File(r.store.dir, "listen-1.json");
            check(lf.isFile(), "never started: listen-1.json after 60 s");
            while (!r.user.finished && r.cam.now < 130) r.cam.step();
            r.ctl.stop();
            Map<String, Object> lj = Json.parseObject(read(lf));
            List<Object> t = Json.arr(Json.obj(lj.get("frames"), "f").get("t"), "t");
            double span = ((Number) t.get(t.size() - 1)).doubleValue() - ((Number) t.get(0)).doubleValue();
            check(span <= 90000 && span > 80000, "never started: the last 90 s of frames (" + span + " ms)");
            check(String.valueOf(lj.get("reason")).contains("stopped"), "never started: rewritten at the stop: " + lj.get("reason"));
            Map<String, Object> rj = Json.parseObject(read(new File(r.store.dir, "run.json")));
            check(Json.arr(rj.get("listenFiles"), "lf").contains("listen-1.json"), "run.json lists listen-1.json");
        }
        // a dark scene, light off: auto exposure at its maximum brightens the noise to a peak of ~0.2;
        // the light must never be called ON and no "Aim" shown
        {
            RunFile run = Sim.load("selftest");
            Sim.Run r = new Sim.Run(run, 507, new File(out, "dark-noise"));
            r.light.startRun(1e9);
            r.light.ambient = Math.pow(0.2, 2.2) / (r.cam.maxExposureNs(30) / 1e6 * r.cam.maxIso / 100.0);
            r.cam.listenExtraNoise = 6;
            r.ctl.start();
            int on = 0, n = 0;
            double maxPeak = 0;
            String sample = "";
            while (r.cam.now < 60) {
                r.cam.step();
                String d = r.ctl.listenDiagnostic();
                if (d.startsWith("light ")) {
                    n++;
                    if (d.startsWith("light ON")) { on++; sample = d; }
                    int i = d.indexOf("peak ");
                    if (i >= 0) maxPeak = Math.max(maxPeak, Double.parseDouble(d.substring(i + 5, d.indexOf(',', i))));
                }
            }
            boolean aim = false;
            for (String l : r.user.log) if (l.contains("status Aim")) aim = true;
            info(String.format("dark noise: peak up to %.2f, %d of %d diagnostics say ON %s", maxPeak, on, n, sample));
            check(maxPeak > 0.15, "dark noise: the noise reaches a peak of ~0.2 (" + maxPeak + ")");
            check(on == 0, "dark noise: the light is never called ON");
            check(!aim, "dark noise: no Aim status");
            r.ctl.stop();
        }
        // the camera layer never calls onModeReady for LISTEN: frames are used after 3 s anyway
        {
            RunFile run = Sim.load("selftest");
            Sim.Run r = new Sim.Run(run, 506, new File(out, "no-mode-ready"));
            r.cam.skipListenModeReady = true;
            r.go(4000);
            check(r.user.finished && r.user.ok, "no onModeReady for LISTEN: the run still works (" + r.user.summary + ")");
        }
        // a missed header: the next section's header is accepted
        {
            String text = read(new File(System.getProperty("runs", "runs"), "selftest.json"));
            Map<String, Object> m = Json.parseObject(text);
            Json.obj(Json.arr(m.get("sections"), "s").get(1), "s1").put("wait_before", false);
            RunFile run = RunFile.parse(Json.write(m));
            Sim.Run r = new Sim.Run(run, 504, new File(out, "missed"));
            r.light.startRun(0.5);
            r.cam.now = 9.0;     // the app starts listening in the middle of section 0's header (after 2 s + 5 s aim)
            r.go(4000);
            check(r.user.finished && !r.user.ok, "missed: finished, not ok");
            Map<String, Object> rj = Json.parseObject(read(new File(r.store.dir, "run.json")));
            List<Object> secs = Json.arr(rj.get("sections"), "s");
            check("missed".equals(Json.obj(secs.get(0), "0").get("status")), "missed: section 0 missed");
            check("ok".equals(Json.obj(secs.get(1), "1").get("status")), "missed: section 1 recorded: " + Json.obj(secs.get(1), "1"));
            info("missed section: " + r.user.summary);
        }
    }
}
