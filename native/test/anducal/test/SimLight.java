// A simulated light playing a run file as the calibration firmware does (docs/RUNS.md):
// start wait, per section [WAIT blink until a click], header pulse code, setup window, timeline, trailer.
// Emission in "fraction of the sensor range per ms at ISO 100", per camera channel.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.test;

import anducal.core.Json;
import anducal.core.RunFile;

import java.util.ArrayList;
import java.util.List;
import java.util.Random;

public final class SimLight {
    public static final class Seg {
        public final double t0, t1, r, g, b;
        public final String what;
        Seg(double t0, double t1, double[] c, String what) {
            this.t0 = t0; this.t1 = t1; r = c[0]; g = c[1]; b = c[2]; this.what = what;
        }
    }

    /** ground truth per section */
    public static final class Truth {
        public int section;
        public double aimStart, headerStart, startRise, lastFall, headerEnd, setupStart;   // s
        public int[] bits;
    }

    public final RunFile run;
    public final double hz;
    final Random rnd;
    public final List<Seg> segs = new ArrayList<>();
    public final List<Truth> truth = new ArrayList<>();
    public double ambient = 2e-6;
    public double[] geometry;                    // per section: emission per expect unit (main / ref LED colour)
    public double colorR = 1.25, colorG = 1.0, colorB = 0.8;   // camera response per LED (on its main channel)
    public double stepDeviation = 0.06;          // model error per step setting
    public int hash8Override = -1;               // play headers with another hash8
    public double blinkLevel;                    // WAIT blink (red), relative to the ref
    public double preOnLevel = 0;                // light on (ref level of section 0 x this) before the run starts
    public boolean autoClick;                    // click by itself 2-5 s after a WAIT starts

    // program state
    private double genT = 0;
    private double startT = Double.NaN;
    private int sec = -1;                        // -1 before start, sections.size() = done
    private int part;                            // 0 start wait, 1 wait, 2 header+timeline+trailer
    private double clickPromptT = Double.NaN, clickDelay;
    private double waitStartT = Double.NaN;
    private double maxQueried = 0;
    private boolean aborted;
    public int clicks;

    public SimLight(RunFile run, long seed) {
        this.run = run;
        rnd = new Random(seed * 0x9E3779B97F4A7C15L + 0x1234567L);
        hz = 61 + 6 * rnd.nextDouble();
        geometry = new double[run.sections.size()];
        for (int k = 0; k < geometry.length; k++) {
            RunFile.Section s = run.sections.get(k);
            double lref = Math.exp(Math.log(0.03) + rnd.nextDouble() * Math.log(3 / 0.03));
            geometry[k] = lref / (s.ref.expect * colour(s.ref.led)[maxIdx(colour(s.ref.led))]);
        }
        blinkLevel = 0.05 + 0.4 * rnd.nextDouble();
    }

    public boolean aborted() { return aborted; }
    public double startTime() { return startT; }

    /** the user starts the run (button) at time t */
    public void startRun(double t) {
        if (!Double.isNaN(startT)) return;
        startT = Math.max(t, genT);
    }

    /** the user was asked at time t to click when the red aux LED blinks; clicks `delay` s after both */
    public void requestClick(double t, double delay) {
        clickPromptT = t;
        clickDelay = delay;
    }

    double[] colour(String led) {
        if (led == null || "main".equals(led)) return new double[]{0.72, 1.0, 0.62};
        switch (led) {
            case "r": return new double[]{colorR, 0.10 * colorR, 0.02 * colorR};
            case "g": return new double[]{0.12 * colorG, colorG, 0.22 * colorG};
            default: return new double[]{0.03 * colorB, 0.20 * colorB, colorB};
        }
    }

    static int maxIdx(double[] c) { return c[0] >= c[1] && c[0] >= c[2] ? 0 : c[1] >= c[2] ? 1 : 2; }

    private double deviation(RunFile.Step st) {
        long h = Double.doubleToLongBits(st.expect) * 31 + (st.led == null ? 0 : st.led.hashCode());
        h ^= (h >>> 29);
        h *= 0x9E3779B97F4A7C15L;
        double u = ((h >>> 11) & ((1L << 53) - 1)) / (double) (1L << 53);
        return 1 + stepDeviation * (2 * u - 1);
    }

    /** aux steps: the light of each LED (tools/sequences.py aux_units), each in its own colour */
    double[] auxEmission(RunFile.Step st) {
        Object cur = st.raw.get("cur"), pwm = st.raw.get("pwm");
        if (!(cur instanceof List) || !(pwm instanceof List)) return null;
        double imax = Json.optNum(st.raw, "imax", 5);
        double range = imax == 5 ? 1.0 : imax == 10 ? 1.980 : imax == 15 ? 2.889 : 5.358;
        boolean linear = Boolean.TRUE.equals(st.raw.get("linear"));
        double[] out = new double[3];
        String[] leds = {"r", "g", "b"};
        for (int i = 0; i < 3; i++) {
            double c = ((Number) ((List<?>) cur).get(i)).doubleValue(), q = ((Number) ((List<?>) pwm).get(i)).doubleValue();
            if (c <= 0) continue;
            double f = linear ? q / 255 : q > 0 ? Math.pow(2, (q - 255) / 21.25) : 0;
            double u = range * c / 15 * f;
            double[] col = colour(leds[i]);
            for (int k = 0; k < 3; k++) out[k] += u * col[k];
        }
        return out;
    }

    static boolean multiLed(RunFile.Step st) {
        Object cur = st.raw.get("cur"), pwm = st.raw.get("pwm");
        if (!(cur instanceof List) || !(pwm instanceof List)) return false;
        int n = 0;
        for (int i = 0; i < 3; i++)
            if (((Number) ((List<?>) cur).get(i)).doubleValue() > 0 && ((Number) ((List<?>) pwm).get(i)).doubleValue() > 0) n++;
        return n > 1;
    }

    double[] emission(int k, RunFile.Step st) {
        if (!st.lit() && !(st.raw.get("cur") instanceof List)) return new double[3];
        // several aux LEDs at once: each in its own colour (single LEDs: expect x colour, the run file's model)
        if (st.kind == RunFile.KIND_AUX && st.led != null && st.led.length() > 1 || st == run.sections.get(k).ref && multiLed(st)) {
            double[] a = auxEmission(st);
            if (a != null) {
                double e = geometry[k] * deviation(st);
                return new double[]{a[0] * e, a[1] * e, a[2] * e};
            }
        }
        if (!st.lit()) return new double[3];
        double[] c = colour(st.led != null ? st.led : run.sections.get(k).ref.led);
        double e = st.expect * geometry[k] * deviation(st);
        return new double[]{c[0] * e, c[1] * e, c[2] * e};
    }

    private void add(double dur, double[] c, String what) {
        segs.add(new Seg(genT, genT + dur, c, what));
        genT += dur;
    }

    private void addTicks(int ticks, double[] c, String what) { add(ticks / hz, c, what); }

    /** generate the light program up to time t */
    void ensure(double t) {
        while (genT < t) {
            if (aborted || sec >= run.sections.size()) { add(Math.max(1.0, t - genT), new double[3], "dark"); continue; }
            if (sec < 0) {
                if (Double.isNaN(startT) || genT < startT) {
                    double end = Double.isNaN(startT) ? genT + 0.5 : Math.min(startT, genT + 0.5);
                    double[] c = new double[3];
                    if (preOnLevel > 0) c = scale(emission(0, run.sections.get(0).ref), preOnLevel);
                    add(Math.max(1e-6, end - genT), c, "pre");
                    continue;
                }
                addTicks(run.startWaitTicks, new double[3], "start-wait");
                sec = 0;
                part = 2;
                continue;
            }
            RunFile.Section s = run.sections.get(sec);
            if (part == 1) {
                // WAIT: red blink 16 ticks on / 48 off, until a click (the firmware reacts ~0.4 s after it)
                if (Double.isNaN(waitStartT)) waitStartT = genT;
                double click = Double.NaN;
                if (!Double.isNaN(clickPromptT)) click = Math.max(clickPromptT, waitStartT) + clickDelay;
                else if (autoClick) click = waitStartT + clickDelay;
                if (!Double.isNaN(click) && genT >= click + 0.4) {
                    clicks++;
                    clickPromptT = Double.NaN;
                    waitStartT = Double.NaN;
                    part = 2;
                    continue;
                }
                double[] red = scale(colour("r"), blinkLevel * geometry[sec] * s.ref.expect / colorR);
                double on = 16 / hz, off = 48 / hz;
                double end = Double.isNaN(click) ? Double.POSITIVE_INFINITY : click + 0.4;
                add(Math.max(1e-6, Math.min(on, end - genT)), red, "wait-on");
                if (genT < end) add(Math.max(1e-6, Math.min(off, end - genT)), new double[3], "wait-off");
                continue;
            }
            playSection(sec);
            sec++;
            if (sec < run.sections.size() && run.sections.get(sec).waitBefore) {
                part = 1;
            } else {
                part = 2;
            }
        }
    }

    static double[] scale(double[] c, double k) { return new double[]{c[0] * k, c[1] * k, c[2] * k}; }

    private void playSection(int k) {
        RunFile.Section s = run.sections.get(k);
        RunFile.Protocol p = run.protocol;
        Truth tr = new Truth();
        tr.section = k;
        double[] ref = emission(k, s.ref);
        tr.aimStart = genT;
        if (s.aimTicks > 0) addTicks(s.aimTicks, ref, "aim");
        tr.headerStart = genT;
        int[] bits = hash8Override >= 0 ? RunFile.headerBits(run.run, k, hash8Override) : s.headerBits;
        tr.bits = bits;
        addTicks(p.leadDark, new double[3], "header");
        tr.startRise = genT;
        addTicks(p.startOn, ref, "header-start");
        addTicks(p.startDark, new double[3], "header");
        for (int b : bits) {
            addTicks(b != 0 ? p.bit1On : p.bit0On, ref, "header-bit");
            tr.lastFall = genT;
            addTicks(p.bitDark, new double[3], "header");
        }
        tr.headerEnd = genT;
        addTicks(p.tailDark, new double[3], "header");
        tr.setupStart = genT;
        truth.add(tr);
        for (RunFile.Step st : s.steps) addTicks(st.ticks, emission(k, st), "step");
        addTicks(s.trailerTicks, new double[3], "trailer");
    }

    /** integral of the emission of channel ch (0 r, 1 g, 2 b) over [a, b] s, in fraction x ms at ISO 100 */
    public double[] integral(double a, double b) {
        ensure(b + 0.01);
        if (b > maxQueried) maxQueried = b;
        double[] out = new double[3];
        int lo = 0, hi = segs.size() - 1;
        while (lo < hi) {
            int mid = (lo + hi + 1) >>> 1;
            if (segs.get(mid).t0 <= a) lo = mid; else hi = mid - 1;
        }
        for (int i = lo; i < segs.size(); i++) {
            Seg s = segs.get(i);
            if (s.t0 >= b) break;
            double d = Math.min(b, s.t1) - Math.max(a, s.t0);
            if (d <= 0) continue;
            out[0] += s.r * d * 1000; out[1] += s.g * d * 1000; out[2] += s.b * d * 1000;
        }
        double amb = ambient * (b - a) * 1000;
        out[0] += amb; out[1] += amb; out[2] += amb;
        return out;
    }

    /** brightness (max channel emission) at time t */
    public double at(double t) {
        ensure(t + 0.01);
        int lo = 0, hi = segs.size() - 1;
        while (lo < hi) {
            int mid = (lo + hi + 1) >>> 1;
            if (segs.get(mid).t0 <= t) lo = mid; else hi = mid - 1;
        }
        Seg s = segs.get(lo);
        return Math.max(s.r, Math.max(s.g, s.b));
    }

    public Truth truthOf(int section) {
        for (Truth t : truth) if (t.section == section) return t;
        return null;
    }

    public boolean done() { return sec >= run.sections.size() || aborted; }
    public double generatedUntil() { return genT; }
}
