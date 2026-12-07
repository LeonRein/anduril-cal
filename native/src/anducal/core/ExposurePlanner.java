// Exposure planning for one section.
//
// Exposure policy (raw / yuv sections):
//  1. the setup window meters the section's reference light (ref) and sets the setting of group 0;
//  2. planned changes happen only in the 1 s dark gaps between exposure groups: each group's setting
//     comes from its brightest step (max_expect) and the signal per expect unit S of its LED, corrected
//     with what the earlier groups of that LED measured;
//  3. clipping frames inside a group reduce the setting at once (the only change outside the gaps);
//  4. the run files put overlap / anchor steps at the group boundaries, so the analysis can check the
//     levels across exposure changes (the samples are normalized by exposure x ISO / 100).
// The planned channel is the section's camera.channel (r, g, b; "max": the brightest).
//
// raw / yuv (manual exposure): during the setup window the reference light (section.ref, steady)
// is measured: L = peak / (exposure ms x ISO / 100) is the linear signal (fraction of the sensor
// range per ms at ISO 100), S = L / ref.expect the signal per expect unit. Each exposure group gets
// its own setting so that its brightest step (max_expect) lands at TARGET (~45 % of the sensor
// range): the lowest ISO at which an allowed exposure (a multiple of pwm_ms when that is > 0, within
// the camera's range) reaches it, i.e. exposure time is preferred over ISO. Groups the camera cannot
// bring into 30-70 % are marked "limited". S is kept per LED (main, r, g, b): an LED not seen yet
// starts with the reference's S, with UNSEEN x headroom for that group only when the camera could
// not halve its setting; after each group its LED's S is corrected with the brightest signal
// measured in it. Settings change only in the gaps, except that clipping frames inside a group
// halve exposure x ISO at once (exposure first; when only the hot centre of the spot clips, down to
// the target lowered to below that level).
//
// hs (auto exposure): converge, then search the AE compensation so the reference's brightest
// channel is ~200 of 255 without clipping (sat < 0.1 %), then lock.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public final class ExposurePlanner {
    public static final double TARGET = 0.45;        // brightest step of a group, fraction of the sensor range
    public static final double PLAN_MAX = 0.70;      // never plan above this
    public static final double CLIP_SAT = 0.005, CLIP_PEAK = 0.90;

    /** camera limits for one frame rate */
    public static final class Limits {
        public final long minExposureNs, maxExposureNs;
        public final int minIso, maxIso;
        public final double aeStepEv;

        public Limits(long minExposureNs, long maxExposureNs, int minIso, int maxIso, double aeStepEv) {
            this.minExposureNs = minExposureNs; this.maxExposureNs = maxExposureNs;
            this.minIso = minIso; this.maxIso = maxIso; this.aeStepEv = aeStepEv;
        }

        public static Limits of(CameraPort cam, int fps) {
            return new Limits(cam.minExposureNs(), cam.maxExposureNs(fps), cam.minIso(), cam.maxIso(), cam.aeStepEv());
        }
    }

    /** a manual exposure setting */
    public static final class Setting {
        public final long exposureNs;
        public final int iso;

        public Setting(long exposureNs, int iso) { this.exposureNs = exposureNs; this.iso = iso; }

        public double x() { return exposureNs / 1e6 * iso / 100.0; }

        @Override public String toString() {
            return String.format(Locale.ROOT, "%.3f ms ISO %d", exposureNs / 1e6, iso);
        }
    }

    public static final class GroupPlan {
        public int group;
        public String led;
        public double maxExpect;
        public long exposureNs;
        public int iso;
        public double predictedPeak;
        public boolean headroom;      // an LED not measured yet, started UNSEEN x lower (the camera could not halve)
        public String limited;        // null, "max-exposure" (too dim), "min-exposure" (too bright)
    }

    private final RunFile.Section sec;
    private final Limits lim;
    private final int pwmNs;
    private final long eMin, eMax;          // usable exposure range (pwm multiples when pwm_ms > 0)
    private final String refLed;
    private final double refExpect;         // the reference as the body step with the same settings sees it
    // per group: the brightest expected step of each LED key ("main", "r", "g", "b", "rgb", ...)
    private final List<Map<String, Double>> ledMax = new ArrayList<>();
    // per group and LED key: linear signals of frames inside that LED's brightest steps
    private final List<Map<String, List<Double>>> ledL = new ArrayList<>();
    private final int chan;                 // 0 r, 1 g, 2 b, -1 brightest (camera.channel)
    private final List<String> notes = new ArrayList<>();
    private final List<Map<String, Object>> log = new ArrayList<>();

    private final Map<String, Double> s = new LinkedHashMap<>();   // signal per expect unit, per LED
    private final Map<String, String> sSource = new LinkedHashMap<>();
    private int iso;
    private boolean planned;
    private GroupPlan[] plans;

    // setup measurement state
    private Setting req;
    private int framesSinceReq;
    private double sumL;
    private int nL;
    private double lastPeak;
    private double sLow = 0, sHigh = Double.POSITIVE_INFINITY;   // bounds from clipped / dark frames
    private int setupSteps;
    private int stuck;

    // per group measurement
    private final double[] groupMaxL;
    private final double[] groupMaxClippedL;
    private final int[] groupClips;
    private Setting current;                 // the group setting in use
    private boolean clipPending;             // a halving was requested, wait for frames with it

    public ExposurePlanner(RunFile.Section sec, Limits lim) {
        this.sec = sec;
        this.lim = lim;
        this.pwmNs = sec.camera.pwmMs * 1000000;
        long lo = Math.max(lim.minExposureNs, 1000);
        long hi = Math.max(lo, lim.maxExposureNs);
        if (pwmNs > 0) {
            long a = ((lo + pwmNs - 1) / pwmNs) * pwmNs;
            long b = (hi / pwmNs) * pwmNs;
            if (b < pwmNs) {
                notes.add("the longest exposure " + fmt(hi / 1e6) + " ms is shorter than the aux PWM period "
                        + sec.camera.pwmMs + " ms: PWM flicker is not averaged out");
                a = b = hi;
            }
            lo = a;
            hi = Math.max(a, b);
        }
        eMin = lo;
        eMax = hi;
        // the reference often is a body step too (same settings): its LED key and expect come from there,
        // so S is consistent with the steps (e.g. a white aux reference: led "rgb", expect = the sum)
        RunFile.Step eq = equivalentStep(sec);
        refLed = eq != null && eq.led != null ? key(eq, "main") : sec.ref.led != null ? sec.ref.led : "main";
        refExpect = eq != null && eq.expect > 0 ? eq.expect : sec.ref.expect;
        for (int g = 0; g < sec.groups.size(); g++) {
            ledMax.add(new LinkedHashMap<String, Double>());
            ledL.add(new LinkedHashMap<String, List<Double>>());
        }
        for (RunFile.Step st : sec.steps) {
            if (st.group < 0 || st.group >= ledMax.size() || !st.lit() || "gap".equals(st.tag)) continue;
            String k = key(st, refLed);
            Double m = ledMax.get(st.group).get(k);
            if (m == null || st.expect > m) ledMax.get(st.group).put(k, st.expect);
        }
        String ch = sec.camera.channel;
        chan = "r".equals(ch) ? 0 : "g".equals(ch) ? 1 : "b".equals(ch) ? 2 : -1;
        int n = sec.groups.size();
        groupMaxL = new double[n];
        groupMaxClippedL = new double[n];
        groupClips = new int[n];
    }

    /** the LED key of a step: its led; aux steps with several LEDs also by their mix (cur, pwm, imax), because
     *  "expect = the sum of the LEDs" does not scale the same way for different mixes in one camera channel */
    static String key(RunFile.Step st, String def) {
        String led = st.led != null ? st.led : def;
        if (st.kind == RunFile.KIND_AUX && led.length() > 1 && st.raw.containsKey("cur"))
            return led + "@" + Json.write(st.raw.get("cur")) + Json.write(st.raw.get("pwm")) + Json.write(st.raw.get("imax"));
        return led;
    }

    private static boolean single(String k) { return k.length() == 1 || "main".equals(k); }

    private static final String[] REF_KEYS = {"kind", "path", "vref", "dac", "level", "linear", "imax", "cur", "pwm"};

    /** the first body step with the same light settings as the reference, or null */
    static RunFile.Step equivalentStep(RunFile.Section sec) {
        for (RunFile.Step st : sec.steps) {
            if (st.group < 0 || !st.lit()) continue;
            boolean same = true;
            for (String k : REF_KEYS) {
                if (!sec.ref.raw.containsKey(k)) continue;
                if (!Json.write(sec.ref.raw.get(k)).equals(Json.write(st.raw.get(k)))) { same = false; break; }
            }
            if (same) return st;
        }
        return null;
    }

    public List<String> notes() { return notes; }
    public List<Map<String, Object>> setupLog() { return log; }
    public boolean planned() { return planned; }
    /** ISO of the current setting (each exposure group has its own) */
    public int iso() { return current != null ? current.iso : iso; }
    public long minExposureNs() { return eMin; }
    public long maxExposureNs() { return eMax; }
    public GroupPlan plan(int g) { return plans == null ? null : plans[g]; }

    /** signal (peak per ms at ISO 100) per expect unit for an LED */
    public double s(String led) {
        Double v = s.get(led == null ? refLed : led);
        if (v != null) return v;
        Double r = s.get(refLed);
        return r == null ? Double.NaN : r;
    }

    /** expected linear signal L (peak / (ms x ISO / 100)) of the reference */
    public double refL() { return s(refLed) * refExpect; }

    /** expected linear signal of a group's brightest step (over all its LED keys: S(led) x that LED's max expect) */
    public double groupMaxL(int g) {
        RunFile.Group gr = sec.groups.get(g);
        Map<String, Double> m = ledMax.get(g);
        if (m.isEmpty()) { brightestKey = refLed; return s(refLed) * gr.maxExpect; }
        double best = 0, bestSingle = 0;
        boolean singlesKnown = true;
        for (Map.Entry<String, Double> e : m.entrySet()) {
            if (!single(e.getKey())) continue;
            bestSingle = Math.max(bestSingle, s(e.getKey()) * e.getValue());
            if (!s.containsKey(e.getKey())) singlesKnown = false;
        }
        brightestKey = null;
        for (Map.Entry<String, Double> e : m.entrySet()) {
            String k = e.getKey();
            double l = s(k) * e.getValue();
            // a mix not measured yet: in one camera channel it is about its brightest single LED (plus a little)
            if (!single(k) && !s.containsKey(k) && singlesKnown && bestSingle > 0) l = 1.15 * bestSingle;
            if (l > best) { best = l; brightestKey = k; }
        }
        return best;
    }

    /** headroom for LEDs whose S is not measured yet (the setup window measures only the reference's) */
    public static final double UNSEEN = 2.0;

    /** the group's brightest expected step has a measured S (an unmeasured dimmer LED cannot clip it) */
    private boolean measured(RunFile.Group gr) {
        groupMaxL(gr.group);
        return brightestKey == null || s.containsKey(brightestKey);
    }

    private String brightestKey;

    // ---------------- setup: measuring the reference ----------------

    /** the first setting for the reference; hintL: a rough guess of the reference's L, <= 0 if none */
    public Setting startSetup(double hintL) {
        double x = hintL > 0 ? TARGET / hintL : 2.0;
        req = settingForX(x, Math.max(lim.minIso, Math.min(lim.maxIso, 100)));
        framesSinceReq = 0;
        sumL = 0;
        nL = 0;
        logSetup("start", req, Double.NaN, Double.NaN);
        return req;
    }

    /** a setting with exposure x iso / 100 == x (ms), preferring the given ISO */
    private Setting settingForX(double x, int isoPref) {
        int i = isoPref;
        long e = Math.round(x * 100 / i * 1e6);
        if (e > eMax) {
            e = eMax;
            i = (int) Math.round(Math.min(lim.maxIso, Math.max(lim.minIso, x * 100 / (eMax / 1e6))));
        } else if (e < eMin) {
            e = eMin;
            i = (int) Math.round(Math.max(lim.minIso, Math.min(lim.maxIso, x * 100 / (eMin / 1e6))));
        }
        e = quantize(e, x * 100 / i * 1e6);
        return new Setting(e, i);
    }

    /** a pwm multiple near `want` ns (within the usable range) */
    private long quantize(long e, double want) {
        e = Math.max(eMin, Math.min(eMax, e));
        if (pwmNs <= 0) return e;
        long a = Math.max(eMin, (long) Math.floor(want / pwmNs) * pwmNs);
        long b = Math.min(eMax, a + pwmNs);
        if (a > eMax) return eMax;
        return (want - a <= b - want) ? a : b;
    }

    private static boolean matches(CameraPort.Frame f, Setting s) {
        if (f.exposureNs <= 0) return false;
        if (Math.abs(f.exposureNs - s.exposureNs) > 0.02 * s.exposureNs + 2000) return false;
        return f.iso <= 0 || Math.abs(f.iso - s.iso) <= Math.max(1, 0.02 * s.iso);
    }

    public static double linear(CameraPort.Frame f) {
        if (f.exposureNs <= 0) return Double.NaN;
        int i = f.iso > 0 ? f.iso : 100;
        return f.peak / (f.exposureNs / 1e6 * i / 100.0);
    }

    /** the section's camera channel ("r", "g", "b"; "max" or other: the brightest) as a fraction of the
     *  sensor range: Frame.peak scaled by that channel's share of the brightest one */
    public double channelPeak(CameraPort.Frame f) {
        if (chan < 0) return f.peak;
        double m = Math.max(f.r, Math.max(f.g, f.b));
        if (!(m > 0)) return f.peak;
        double c = chan == 0 ? f.r : chan == 1 ? f.g : f.b;
        return f.peak * Math.max(0, c) / m;
    }

    /** linear signal of the section's channel: peak per ms at ISO 100 */
    public double channelLinear(CameraPort.Frame f) {
        if (f.exposureNs <= 0) return Double.NaN;
        int i = f.iso > 0 ? f.iso : 100;
        return channelPeak(f) / (f.exposureNs / 1e6 * i / 100.0);
    }

    public static boolean clipped(CameraPort.Frame f) {
        return f.sat > CLIP_SAT || f.peak > CLIP_PEAK;
    }

    /**
     * a frame of the setup window (the reference is on).
     * @return a new setting to request, or null (keep). After the reference is measured, planned() is
     * true and the setting returned is the one for the first exposure group.
     */
    public Setting onSetupFrame(CameraPort.Frame f) {
        if (planned) return null;
        framesSinceReq++;
        boolean ok = matches(f, req) || framesSinceReq > 8 && f.exposureNs > 0;
        if (!ok) return null;
        double x = f.exposureNs / 1e6 * (f.iso > 0 ? f.iso : 100) / 100.0;
        double e = refExpect;
        double pc = channelPeak(f);           // the planned channel (clipping: any channel)
        lastPeak = pc;
        noteSaturation(f);
        // a hot spot: some pixels clip while the mean is moderate; the mean is still a measurement
        boolean hotSpot = f.sat > CLIP_SAT && f.peak >= 0.05 && f.peak < 0.6 && pc >= 0.05;
        if (clipped(f) && !hotSpot) {
            sLow = Math.max(sLow, CLIP_PEAK * 0.8 / x / e);
            xClip = Math.min(xClip, x);
            if (x <= minX() * 1.001) {
                // already at the shortest exposure and lowest ISO
                if (++stuck > 4) return finishSetup(sLow * 2, "the reference clips at the shortest exposure and lowest ISO");
                return null;
            }
            double nx = x / 8;
            if (xDark > 0) nx = Math.max(nx, Math.sqrt(x * xDark));      // between the known bounds
            return next(nx, f, "clipped");
        }
        if (pc < 0.03) {
            if (pc > 0.002) sHigh = Math.min(sHigh, 0.03 / x / e);
            xDark = Math.max(xDark, x);
            double k = pc > 0.002 ? Math.min(30, TARGET / pc) : 30;
            if (x >= maxX() * 0.999) {
                // already at the longest exposure and highest ISO: measure what there is
                if (pc <= 0.0005) {
                    if (++stuck > 6) return finishSetup(0.0005 / x / e, "the reference is too dim to measure");
                    return null;
                }
            } else {
                double nx = x * k;
                if (xClip < Double.POSITIVE_INFINITY) nx = Math.min(nx, Math.sqrt(x * xClip));
                return next(nx, f, "dark");
            }
        }
        sumL += pc / x;
        nL++;
        if (nL < 3) return null;
        double sm = sumL / nL / e;
        // finish near the target (so a hot spot shows up as saturated pixels), or when out of steps / range
        double want = target();
        if (pc >= 0.6 * want && pc <= 1.4 * want || setupSteps >= 8 || x >= maxX() * 0.999 || x <= minX() * 1.001)
            return finishSetup(sm, null);
        return next(want / (sm * e), f, "adjust");
    }

    private double xClip = Double.POSITIVE_INFINITY, xDark = 0;
    // where pixels of the ROI start to clip, as a mean level (peak): a non-uniform spot clips early
    private double satOnset = Double.POSITIVE_INFINITY, satFree = 0;

    private double prevSatPeak = -1;

    private void noteSaturation(CameraPort.Frame f) {
        if (f.exposureNs <= 0) return;
        // only steady frames (a frame across a step change mixes a brighter and a dimmer level)
        boolean steady = prevSatPeak > 0 && Math.abs(f.peak - prevSatPeak) < 0.03 * f.peak;
        prevSatPeak = f.peak;
        if (!steady) return;
        if (f.sat > 0.002 && f.peak > 0.02) {
            if (f.peak < satOnset) {
                satOnset = f.peak;
                if (satOnset < TARGET / 0.8)
                    notes.add(String.format(Locale.ROOT, "pixels of the ROI clip at a mean level of %.2f (sat %.2f %%): the light spot is "
                            + "not uniform, the target is lowered to %.2f", f.peak, f.sat * 100, target()));
            }
        } else if (f.sat < 0.0005) {
            satFree = Math.max(satFree, f.peak);
        }
    }

    /** the level for the brightest step of a group: TARGET, lower when the ROI's hot spot clips earlier */
    public double target() {
        return Math.max(0.12, Math.min(TARGET, 0.8 * satOnset));
    }

    private Setting next(double x, CameraPort.Frame f, String why) {
        setupSteps++;
        x = Math.max(minX(), Math.min(maxX(), x));
        req = settingForX(x, req.iso);
        framesSinceReq = 0;
        sumL = 0;
        nL = 0;
        stuck = 0;
        logSetup(why, req, f.peak, f.sat);
        return req;
    }

    private void logSetup(String why, Setting st, double peak, double sat) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("phase", "setup");
        m.put("step", why);
        m.put("exposureMs", st.exposureNs / 1e6);
        m.put("iso", st.iso);
        if (!Double.isNaN(peak)) m.put("peak", peak);
        if (!Double.isNaN(sat)) m.put("sat", sat);
        log.add(m);
    }

    private Setting finishSetup(double sRef, String problem) {
        if (problem != null) notes.add(problem);
        planFrom(sRef, "measured");
        current = setting(0);
        return current;
    }

    /** the setup window is ending: plan with the best estimate so far (null if already planned) */
    public Setting forcePlan() {
        if (planned) return null;
        double est;
        String how;
        if (nL > 0) { est = sumL / nL / refExpect; how = "few frames"; }
        else if (sLow > 0 && sHigh < Double.POSITIVE_INFINITY) { est = Math.sqrt(sLow * sHigh); how = "between bounds"; }
        else if (sLow > 0) { est = sLow * 2; how = "only clipped frames"; }
        else if (sHigh < Double.POSITIVE_INFINITY) { est = sHigh / 2; how = "only dark frames"; }
        else { est = TARGET / 2.0 / refExpect; how = "no frames"; }
        notes.add("the reference was not measured in the setup window (" + how + "): the exposure plan is a guess");
        planFrom(est, "guess");
        current = setting(0);
        return current;
    }

    /** plan the section from the reference's S (also used by tests) */
    public void planFrom(double sRef, String source) {
        s.put(refLed, sRef);
        sSource.put(refLed, source);
        planned = true;
        plans = new GroupPlan[sec.groups.size()];
        for (int g = 0; g < plans.length; g++) plans[g] = computePlan(g);
        iso = plans.length > 0 ? plans[0].iso : lim.minIso;
    }

    /**
     * the setting for exposure x ISO / 100 == x (ms) in a group: the lowest ISO at which an allowed
     * exposure (a pwm_ms multiple when > 0) reaches x, i.e. the longest exposure up to x at the lowest
     * ISO, then the ISO makes up the rest (exposure time is preferred over ISO).
     */
    private Setting groupSetting(double x) {
        double eWant = x * 100 / lim.minIso * 1e6;     // ns at the lowest ISO
        long e;
        if (eWant >= eMax) e = eMax;
        else if (pwmNs > 0) e = Math.max(eMin, (long) Math.floor(eWant / pwmNs) * pwmNs);
        else e = Math.max(eMin, Math.round(eWant));
        int i = (int) Math.round(x * 100 / (e / 1e6));
        i = Math.max(lim.minIso, Math.min(lim.maxIso, i));
        return new Setting(e, i);
    }

    private double minX() { return eMin / 1e6 * lim.minIso / 100.0; }
    private double maxX() { return eMax / 1e6 * lim.maxIso / 100.0; }

    private GroupPlan computePlan(int g) {
        RunFile.Group gr = sec.groups.get(g);
        GroupPlan p = new GroupPlan();
        p.group = g;
        p.led = gr.led();
        p.maxExpect = gr.maxExpect;
        double l = groupMaxL(g);
        if (!(l > 0)) {
            p.exposureNs = eMax;
            p.iso = lim.minIso;
            p.predictedPeak = 0;
            return p;
        }
        double x = target() / l;
        // an LED not measured yet may be brighter than the model says: keep room to halve the
        // exposure UNSEEN times; when the camera cannot, start this group UNSEEN x lower
        if (!measured(gr) && x < UNSEEN * minX()) {
            x = Math.max(minX(), x / UNSEEN);
            p.headroom = true;
        }
        Setting st = groupSetting(x);
        p.exposureNs = st.exposureNs;
        p.iso = st.iso;
        p.predictedPeak = l * st.x();
        // limited: the camera cannot bring the brightest step into 30-70 % (with a margin for the model)
        if (st.exposureNs >= eMax && st.iso >= lim.maxIso && p.predictedPeak < 0.35) p.limited = "max-exposure";
        else if (st.exposureNs <= eMin && st.iso <= lim.minIso && p.predictedPeak > 0.6) p.limited = "min-exposure";
        return p;
    }

    /** the setting for an exposure group (with the S corrections so far) */
    public Setting setting(int g) {
        plans[g] = computePlan(g);
        return new Setting(plans[g].exposureNs, plans[g].iso);
    }

    // ---------------- during the body ----------------

    /** the setting the controller has asked for (group start or clip halving) */
    public void applied(Setting st) {
        current = st;
    }

    public Setting current() { return current; }

    /**
     * a frame inside exposure group g (not a gap, not a sync).
     * @return a halved setting when the frame clips (the controller applies it at once), else null
     */
    public Setting onGroupFrame(int g, CameraPort.Frame f) {
        return onGroupFrame(g, f, null);
    }

    /**
     * a frame inside exposure group g; step: the timeline step the whole frame lies in (null if not sure).
     * @return a reduced setting when the frame clips (the controller applies it at once), else null
     */
    public Setting onGroupFrame(int g, CameraPort.Frame f, RunFile.Step step) {
        if (g < 0 || g >= groupMaxL.length || current == null) return null;
        if (step != null && step.group == g && step.lit() && !clipped(f) && f.exposureNs > 0) {
            String k = key(step, refLed);
            Double m = ledMax.get(g).get(k);
            if (m != null && step.expect >= 0.98 * m) {
                List<Double> l = ledL.get(g).get(k);
                if (l == null) ledL.get(g).put(k, l = new ArrayList<>());
                l.add(channelLinear(f));
            }
        }
        noteSaturation(f);
        boolean withCurrent = matches(f, current);
        double l = channelLinear(f);
        if (clipped(f)) {
            if (!Double.isNaN(l)) groupMaxClippedL[g] = Math.max(groupMaxClippedL[g], l);
            if (!withCurrent) return null;          // the frame has an older exposure: wait
            groupClips[g]++;
            // hard clipping: halve; only the hot centre of the spot clips (moderate mean): down to the
            // target, which has just been lowered to below this level
            double factor = f.peak < 0.6 ? Math.max(0.5, Math.min(0.85, target() / f.peak)) : 0.5;
            Setting h = groupSetting(current.x() * factor);
            if (h.x() >= current.x() * 0.99) {
                if (groupClips[g] == 1)
                    notes.add("group " + g + ": clipping at the shortest exposure and lowest ISO " + current);
                return null;
            }
            notes.add(String.format(Locale.ROOT, "group %d: clipping (sat %.2f %%, peak %.2f): %s -> %s",
                    g, f.sat * 100, f.peak, current, h));
            current = h;
            return current;
        }
        if (!Double.isNaN(l) && channelPeak(f) > 0.003) groupMaxL[g] = Math.max(groupMaxL[g], l);
        return null;
    }

    /** group g is over (its gap was seen): correct S of its LED with what was measured */
    public void endGroup(int g) {
        if (g < 0 || g >= groupMaxL.length) return;
        RunFile.Group gr = sec.groups.get(g);
        GroupPlan pl = plans == null ? null : plans[g];
        boolean any = false;
        // per LED key only in groups with several keys (short groups, steps attributed by the clock);
        // a group with one key: the brightest frame of the whole group (needs no clock)
        if (ledMax.get(g).size() > 1) for (Map.Entry<String, List<Double>> e : ledL.get(g).entrySet()) {
            // per LED key: the median of the frames inside its brightest steps (robust against a frame
            // given to the wrong step) / that expect
            List<Double> v = new ArrayList<>(e.getValue());
            if (v.size() < 2) continue;
            java.util.Collections.sort(v);
            double med = v.get(v.size() / 2);
            if (pl != null && med * pl.exposureNs / 1e6 * pl.iso / 100 < 0.004) continue;   // below the noise
            String k = e.getKey();
            double nw = med / ledMax.get(g).get(k);
            double old = s(k);
            s.put(k, nw);
            sSource.put(k, "group " + g);
            any = true;
            if (Math.abs(nw / old - 1) > 0.1)
                notes.add(String.format(Locale.ROOT, "S(%s) corrected x%.2f after group %d", k, nw / old, g));
        }
        if (any || ledMax.get(g).size() > 1) return;
        String led = ledMax.get(g).isEmpty() ? gr.led() : ledMax.get(g).keySet().iterator().next();
        if (led == null || !(gr.maxExpect > 0)) return;
        double old = s(led);
        double nw;
        if (groupMaxL[g] > 0 && groupMaxL[g] >= groupMaxClippedL[g]) {
            nw = groupMaxL[g] / gr.maxExpect;
        } else if (groupMaxClippedL[g] > 0) {
            nw = Math.max(old, groupMaxClippedL[g] / gr.maxExpect * 1.3);   // only a lower bound
        } else {
            return;
        }
        // a group measured far below the noise is not trusted
        GroupPlan p = plans[g];
        if (p != null && p.predictedPeak > 0 && groupMaxL[g] * p.exposureNs / 1e6 * p.iso / 100 < 0.004 && groupMaxClippedL[g] == 0)
            return;
        s.put(led, nw);
        sSource.put(led, "group " + g);
        if (Math.abs(nw / old - 1) > 0.1)
            notes.add(String.format(Locale.ROOT, "S(%s) corrected x%.2f after group %d", led, nw / old, g));
    }

    public int clips(int g) { return groupClips[g]; }

    public Map<String, Object> toJson() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("target", target());
        m.put("satOnsetPeak", Double.isInfinite(satOnset) ? null : (Object) satOnset);
        m.put("isoPerGroup", true);
        m.put("minIso", lim.minIso);
        m.put("maxIso", lim.maxIso);
        m.put("minExposureMs", eMin / 1e6);
        m.put("maxExposureMs", eMax / 1e6);
        m.put("pwmMs", sec.camera.pwmMs);
        m.put("refLed", refLed);
        m.put("refExpect", refExpect);
        Map<String, Object> sm = new LinkedHashMap<>();
        for (Map.Entry<String, Double> e : s.entrySet())
            sm.put(e.getKey(), Json.map("s", e.getValue(), "from", sSource.get(e.getKey())));
        m.put("s", sm);
        List<Object> gl = new ArrayList<>();
        if (plans != null)
            for (GroupPlan p : plans)
                gl.add(Json.map("group", p.group, "led", p.led, "maxExpect", p.maxExpect, "exposureMs", p.exposureNs / 1e6,
                        "iso", p.iso, "predictedPeak", p.predictedPeak, "limited", p.limited, "headroom", p.headroom, "clips", groupClips[p.group],
                        "measuredMaxL", groupMaxL[p.group]));
        m.put("groups", gl);
        return m;
    }

    static String fmt(double v) { return String.format(Locale.ROOT, "%.3f", v); }

    // ---------------- hs: auto exposure search ----------------

    /** auto exposure for hs sections: converge, search the compensation, lock */
    public static final class Hs {
        public static final double WANT = 200, LOW = 178, HIGH = 222, SAT_MAX = 0.001;

        public static final class Command {
            public final int comp;
            public final boolean lock;
            Command(int comp, boolean lock) { this.comp = comp; this.lock = lock; }
        }

        private final double step;
        private final int minSteps, maxSteps;
        private int comp;
        private boolean locked;
        private long changedNs = Long.MIN_VALUE;
        private final double[] hist = new double[64];
        private final long[] histT = new long[64];
        private int hn;
        private int searches;
        private final List<Map<String, Object>> log = new ArrayList<>();
        private final List<String> notes = new ArrayList<>();
        private double lockedM;

        public Hs(double aeStepEv) {
            this(aeStepEv, Integer.MIN_VALUE, Integer.MIN_VALUE);
        }

        /** with the camera's compensation range (steps); MIN_VALUE: assume +-2 EV */
        public Hs(double aeStepEv, int minCompSteps, int maxCompSteps) {
            step = aeStepEv > 0 ? aeStepEv : 1.0 / 3;
            int two = (int) Math.round(2.0 / step);
            minSteps = minCompSteps == Integer.MIN_VALUE ? -two : Math.min(0, minCompSteps);
            maxSteps = maxCompSteps == Integer.MIN_VALUE ? two : Math.max(0, maxCompSteps);
        }

        /** true when the reference still clipped at the lowest compensation */
        public boolean clipsAtMinimum() { return clipsAtMin; }
        private boolean clipsAtMin;

        public boolean locked() { return locked; }
        public int comp() { return comp; }
        public List<Map<String, Object>> log() { return log; }
        public List<String> notes() { return notes; }
        public double lockedLevel() { return lockedM; }

        public Command start(long tNs) {
            changedNs = tNs;
            hn = 0;
            entry(tNs, "converge", -1, -1);
            return new Command(0, false);
        }

        /** a frame (Frame.peak = brightest channel / 255); returns a command or null */
        public Command onFrame(CameraPort.Frame f) {
            if (locked) return null;
            double m = f.peak * 255;
            hist[hn % 64] = m;
            histT[hn % 64] = f.tNs;
            hn++;
            if (changedNs == Long.MIN_VALUE) changedNs = f.tNs;
            double since = (f.tNs - changedNs) / 1e9;
            // converged: the last 0.25 s within 4 %, at least 0.2 s after the last change; or 1.5 s
            boolean settled = false;
            if (since >= 0.2) {
                double mn = Double.MAX_VALUE, mx = 0;
                int n = 0;
                for (int k = hn - 1; k >= 0 && k >= hn - 64; k--) {
                    if (f.tNs - histT[k % 64] > 0.25e9) break;
                    mn = Math.min(mn, hist[k % 64]);
                    mx = Math.max(mx, hist[k % 64]);
                    n++;
                }
                settled = n >= 4 && mx <= mn * 1.04 + 2;
            }
            if (!settled && since < 1.5) return null;
            boolean clipped = f.sat >= SAT_MAX;
            boolean high = clipped || m > HIGH;
            seen.put(comp, new double[]{m, f.sat});
            if (finalComp) return lock(f, m, "best of the compensation steps");
            if (!high && m >= LOW) return lock(f, m, "ok");
            if (searches >= 12) return lock(f, m, "search limit");
            int d;
            if (high) {
                d = m >= 250 ? -(int) Math.max(1, Math.round(1.0 / step)) : -(int) Math.max(1, Math.round(Math.log(m / WANT) / Math.log(2) / step));
            } else {
                d = (int) Math.max(1, Math.round(Math.log(WANT / Math.max(m, 1)) / Math.log(2) / step));
            }
            int nc = Math.max(minSteps, Math.min(maxSteps, comp + d));
            // (two fully clipped readings say nothing about whether the camera follows)
            boolean noEffect = mBefore >= 0 && mBefore < 250 && m < 250 && Math.abs(m - mBefore) < 0.03 * mBefore + 1;
            if (nc == comp || noEffect) {
                // at the end of the range, or the camera does not follow the compensation
                if (!clipped) return lock(f, m, "compensation limit");
                notes.add("hs: the reference clips at the lowest compensation (" + comp + " steps): move the light further away");
                clipsAtMin = true;
                return lock(f, m, "clipping at the compensation limit");
            }
            if (seen.containsKey(nc)) {
                // the steps are too coarse for the band: take the unclipped step closest to WANT
                Integer best = null;
                double bestErr = Double.MAX_VALUE;
                for (Map.Entry<Integer, double[]> e : seen.entrySet()) {
                    double[] v = e.getValue();
                    if (v[1] >= SAT_MAX || v[0] > 245) continue;
                    double err = Math.abs(Math.log(v[0] / WANT));
                    if (err < bestErr) { bestErr = err; best = e.getKey(); }
                }
                if (best == null) best = Math.min(comp, nc);
                notes.add(String.format(Locale.ROOT, "hs: compensation steps of %.2f EV are too coarse for %.0f-%.0f: compensation %d",
                        step, LOW, HIGH, best));
                if (best == comp) return lock(f, m, "best of the compensation steps");
                nc = best;
                finalComp = true;
            }
            mBefore = m;
            comp = nc;
            searches++;
            changedNs = f.tNs;
            hn = 0;
            entry(f.tNs, "search", m, f.sat);
            return new Command(comp, false);
        }

        private final Map<Integer, double[]> seen = new LinkedHashMap<>();
        private boolean finalComp;
        private double mBefore = -1;

        private Command lock(CameraPort.Frame f, double m, String why) {
            locked = true;
            lockedM = m;
            Map<String, Object> e = entry(f.tNs, "lock", m, f.sat);
            e.put("why", why);
            return new Command(comp, true);
        }

        /** the setup window is ending: lock with what we have */
        public Command forceLock(long tNs) {
            if (locked) return null;
            locked = true;
            lockedM = hn > 0 ? hist[(hn - 1) % 64] : -1;
            notes.add("hs: auto exposure search not finished in the setup window, locked at compensation " + comp);
            Map<String, Object> e = entry(tNs, "lock", lockedM, -1);
            e.put("why", "setup window ending");
            return new Command(comp, true);
        }

        private Map<String, Object> entry(long tNs, String phase, double m, double sat) {
            Map<String, Object> e = new LinkedHashMap<>();
            e.put("tNs", tNs);
            e.put("phase", phase);
            e.put("comp", comp);
            e.put("compEv", comp * step);
            if (m >= 0) e.put("level", m);
            if (sat >= 0) e.put("sat", sat);
            log.add(e);
            return e;
        }
    }
}
