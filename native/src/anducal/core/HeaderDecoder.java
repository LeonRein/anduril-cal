// Decodes the section header pulse code (docs/RUNS.md "Header code") from listen-mode camera frames.
//
// Levels: each frame's brightest channel (Frame.peak, 0..1).
//  - dark room (the low frames of the last 1.5 s are near black < 0.12, the high ones bright > 0.3):
//    on / off is decided from the peak directly (bright vs near black), independent of exposure reports;
//  - otherwise (lit room, low contrast) the peak is linearized (gamma 2.2), divided by exposure x ISO / 100
//    and taken as a log, so auto exposure
//    cancels out. The frame <-> capture result matching may be off by one frame: the decoder works
//    one frame behind and uses the pairing (previous / same / next frame's exposure) that makes the
//    level smoothest where the exposure changes.
// On / off: while searching, lo / hi = min / max of the last 1.5 s, usable when hi - lo >= max(log 1.25
// (dark room: 0.18 of the range), 3 x the frame-to-frame noise of steady stretches); on above the middle + 15 % of the contrast, off
// below the middle - 15 % (hysteresis relative to the contrast: mains flicker does not toggle).
// Clipped frames (peak > 0.96 or > 5 % of the ROI saturated) count as on. After a start mark, its on
// level and the level of the dark before it are the two levels (following slow drifts).
// A start mark is checked on its own frames, after the fact: ~40 ticks above the middle, the
// >= ~25 ticks before it below (noise toggles before it do not matter), contrast >= 1.25x; its
// edges are re-timed with the middle of these levels. Then 20 bits: each by its rise-to-rise cell
// (on + dark = 12 or 20 ticks, not biased by long exposures), the last by its pulse length corrected
// by the lengthening measured on the earlier pulses; then the CRC. Tolerances: tick rate 64 Hz +-6 %,
// +-1 frame (on / off lengths also +-1 exposure). The WAIT blink (250 ms on, 750 ms off) and flicker
// never match the start mark or the bit sequence. Every step is logged (drainEvents()).
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

public final class HeaderDecoder {

    public static final class Result {
        public int run, section, hash8;
        public int[] bits;
        public long startRiseNs;   // rising edge of the start mark
        public long lastFallNs;    // falling edge of the last bit
        public long endNs;         // end of the code = end of the last bit's dark (lastFall + bit_dark ticks)
        public double tickHz;      // tick rate estimated from the code (clamped to nominal +-7 %)
        public int startToLastFallTicks;

        @Override public String toString() {
            return "run " + run + " section " + section + " hash8 " + hash8 + String.format(Locale.ROOT, " (%.2f Hz)", tickHz);
        }
    }

    private static final double WINDOW_S = 1.5;
    private static final double LOG125 = Math.log(1.25);
    private static final double BAND = 0.15;
    private static final double CLIPPED = 0.96, CLIPPED_SAT = 0.05;
    private static final double DARK_LO = 0.12, DARK_HI = 0.30;     // tone peak: near black / bright
    private static final int RING = 512;

    private final RunFile.Protocol p;
    private final double nominalHz;
    private final double rMin, rMax;

    // raw frames waiting: k-2, k-1, k, k+1 (frame k is processed)
    private final long[] qt = new long[4], qe = new long[4];
    private final double[] qv = new double[4], qx = new double[4], qp = new double[4];
    private final boolean[] qc = new boolean[4];
    private int qn;
    private final double[] lagCost = new double[3];
    private int lag;

    // processed frames
    private final long[] rt = new long[RING], re = new long[RING];
    private final double[] rn_ = new double[RING], rr = new double[RING];   // normalized log level / tone peak
    private final boolean[] rc = new boolean[RING];
    private int rn;

    private final WinMax hiN = new WinMax(), loN = new WinMax(), hiP = new WinMax(), loP = new WinMax();
    // the darkest normalized level of the last 30 s: "light on" only clearly above it
    private static final double BASE_S = 30, ON_FACTOR = Math.log(6);
    private final WinMax base = new WinMax(4096);
    private boolean lightOn;
    private double noiseAll = 0.3, prevUn;
    private final double[] smU = new double[5];
    private int smN;
    private long firstNs = Long.MIN_VALUE;
    private double lastBaseC;
    private boolean dark;                     // the dark-room (tone peak) levels are usable
    private boolean locked;
    private boolean lockedDark;
    private double onLvl, offLvl;
    private int state;
    private double lastU, lastLo, lastHi, lastC, lastPeak;
    private boolean lastUsable;

    private long lastT = Long.MIN_VALUE;
    private double frameS = 1.0 / 30;
    private final double[] dts = new double[15];
    private int dtN;
    private int frames;
    private double expS;

    private static final int SEARCH = 0, START_DARK = 1, BITS = 2;
    private int phase = SEARCH;
    private long startRiseNs, startFallNs;
    private final List<Integer> bits = new ArrayList<>();
    private final List<long[]> pulses = new ArrayList<>();
    private int crcErrors, decoded;
    private String lastProblem = "";
    private String lastEvent = "";
    private final List<Map<String, Object>> events = new ArrayList<>();
    private long lowContrastNoteNs = Long.MIN_VALUE;

    public HeaderDecoder(RunFile.Protocol protocol, double tickHzNominal) {
        this.p = protocol;
        this.nominalHz = tickHzNominal;
        this.rMin = tickHzNominal * 0.94;
        this.rMax = tickHzNominal * 1.06;
    }

    public void reset() {
        qn = 0;
        Arrays.fill(lagCost, 0);
        lag = 0;
        rn = 0;
        hiN.clear(); loN.clear(); hiP.clear(); loP.clear();
        base.clear();
        lightOn = false;
        noiseAll = 0.3;
        firstNs = Long.MIN_VALUE;
        smN = 0;
        locked = false;
        state = 0;
        norm.reset();
        tone.reset();
        lastT = Long.MIN_VALUE;
        prevT = Long.MIN_VALUE;
        dtN = 0;
        frameS = 1.0 / 30;
        frames = 0;
        phase = SEARCH;
        bits.clear();
        pulses.clear();
    }

    public int crcErrors() { return crcErrors; }
    public int decodedCount() { return decoded; }
    public String lastProblem() { return lastProblem; }
    /** current light state: 1 on, -1 off, 0 unknown (one frame behind the input) */
    public int state() { return state; }
    public double frameIntervalS() { return frameS; }
    /** level of the last processed frame and the low / high levels in use (same domain: log of the
     *  normalized level, or the tone peak 0..1 in a dark room, see darkRoom()) */
    public double level() { return lastU; }
    public double low() { return lastLo; }
    public double high() { return lastHi; }
    public double contrastRatio() { return darkRoom() ? (lastHi + 0.01) / (lastLo + 0.01) : Math.exp(lastC); }
    public boolean usable() { return lastUsable; }
    public boolean darkRoom() { return locked ? lockedDark : dark; }
    public int exposureLag() { return lag; }
    public double noise() { return (darkRoom() ? tone : norm).noise; }
    public boolean lockedToStartMark() { return locked; }
    /** the light is clearly on: well above the darkest level of the last 30 s (for aiming / diagnostics) */
    public boolean lightOn() { return lightOn; }
    /** level above the darkest of the last 30 s, as a ratio */
    public double contrastToDark() { return Math.exp(lastBaseC); }
    public String lastEvent() { return lastEvent; }

    /** decoder events since the last call ({tNs, event, ...}) */
    public List<Map<String, Object>> drainEvents() {
        List<Map<String, Object>> out = new ArrayList<>(events);
        events.clear();
        return out;
    }

    private void event(long tNs, String what, Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("tNs", tNs);
        m.put("event", what);
        for (int k = 0; k + 1 < kv.length; k += 2) m.put(String.valueOf(kv[k]), kv[k + 1]);
        if (events.size() < 2000) events.add(m);
        StringBuilder sb = new StringBuilder(what);
        for (int k = 0; k + 1 < kv.length; k += 2) {
            Object v = kv[k + 1];
            sb.append(' ').append(kv[k]).append(' ').append(v instanceof Double ? String.format(Locale.ROOT, "%.3g", (Double) v) : v);
        }
        lastEvent = sb.toString();
    }

    // ---------------- input ----------------

    /** one listen-mode frame (peak, sat, exposure, ISO) */
    public Result feed(CameraPort.Frame f) {
        double x = f.exposureNs > 0 ? f.exposureNs / 1e6 * (f.iso > 0 ? f.iso : 100) / 100.0 : 1.0;
        double pk = Math.max(0, f.peak);
        double lin = f.linear ? pk : Math.pow(pk, 2.2);
        return push(f.tNs, lin, x, pk, f.peak > CLIPPED || f.sat > CLIPPED_SAT, f.exposureNs);
    }

    /**
     * one frame: sensor time (ns), linear level already divided by the exposure (any unit), whether the
     * frame is clipped (then it counts as "on"), exposure (ns, 0 if unknown), exposure x ISO / 100 (1 if unknown).
     */
    public Result feed(long tNs, double level, boolean clipped, long exposureNs, double x) {
        double v = level * x;
        return push(tNs, v, x, Math.pow(Math.max(0, v), 1 / 2.2), clipped, exposureNs);
    }

    private Result push(long t, double v, double x, double pk, boolean clipped, long expNs) {
        if (qn > 0 && t <= qt[qn - 1]) return null;
        if (qn == 4) {
            for (int k = 0; k < 3; k++) { qt[k] = qt[k + 1]; qv[k] = qv[k + 1]; qx[k] = qx[k + 1]; qp[k] = qp[k + 1]; qc[k] = qc[k + 1]; qe[k] = qe[k + 1]; }
            qn = 3;
        }
        qt[qn] = t; qv[qn] = v; qx[qn] = x > 0 ? x : 1; qp[qn] = pk; qc[qn] = clipped; qe[qn] = expNs;
        qn++;
        if (qn < 4) return null;
        // frame 2 is processed now (1 = before, 3 = after, 0 = two before)
        double dlx = Math.abs(Math.log(qx[3] / qx[1]));
        if (dlx > 0.02 && !qc[2] && !qc[1] && qv[2] > 0 && qv[1] > 0) {
            double lv = Math.log(qv[2] / qv[1]);
            for (int d = -1; d <= 1; d++) {
                double c = Math.abs(lv - Math.log(qx[2 + d] / qx[1 + d]));
                lagCost[d + 1] = 0.97 * lagCost[d + 1] + Math.min(c, 1.0);
            }
            int best = lag + 1;
            for (int d = 0; d < 3; d++) if (lagCost[d] < lagCost[best] * 0.8) best = d;
            if (best - 1 != lag) {
                lag = best - 1;
                event(qt[2], "exposure pairing", "lag", lag);
            }
        }
        return process(qt[2], qv[2], qx[2 + lag], qp[2], qc[2], qe[2]);
    }

    private Result process(long tNs, double v, double x, double pk, boolean clipped, long expNs) {
        double vf = Math.max(v, 1e-6);              // (floor: tone ~0.002)
        double un = Math.log(vf / x);
        if (lastT != Long.MIN_VALUE) {
            double dt = (tNs - lastT) / 1e9;
            // frame interval: the median of the last 15 intervals (robust against a short interval at the
            // session start, jitter when the exposure changes, and dropped frames)
            if (dt > 0.002 && dt < 0.2) {
                dts[dtN % dts.length] = dt;
                dtN++;
                int m = Math.min(dtN, dts.length);
                double[] c = Arrays.copyOf(dts, m);
                Arrays.sort(c);
                frameS = c[m / 2];
            }
        }
        prevT = lastT;
        lastT = tNs;
        frames++;
        expS = frameS;        // (on / off lengths: up to one exposure longer / shorter; AE changes it within a pulse)
        frameExpNs = expNs;
        long cut = tNs - (long) (WINDOW_S * 1e9);
        hiN.push(tNs, un, cut); loN.push(tNs, -un, cut);
        hiP.push(tNs, pk, cut); loP.push(tNs, -pk, cut);
        int idx = rn;
        int ri = rn % RING;
        rt[ri] = tNs; rn_[ri] = un; rr[ri] = pk; rc[ri] = clipped; re[ri] = expNs;
        rn++;
        lastPeak = pk;
        boolean wasDark = dark;
        // the dark-room (tone peak) classifier first: when its levels are usable it decides alone
        Result r2 = tone.step(pk, clipped, idx, tNs);
        Result r1 = norm.step(un, clipped, idx, tNs);
        dark = tone.usable;
        if (dark != wasDark) event(tNs, dark ? "dark room levels usable" : "dark room levels not usable");
        Classifier c = locked ? (lockedDark ? tone : norm) : dark ? tone : norm;
        lastU = c.u; lastLo = c.lo; lastHi = c.hi; lastC = c.hi - c.lo; lastUsable = c.usable;
        state = c.state;
        // light on: clearly above the darkest level of the last 30 s (a raw peak or a stale classifier
        // state alone is not enough: auto exposure brightens noise in the dark)
        // (5-frame averages: the minimum of single noisy frames drifts far down)
        smU[smN % 5] = un;
        smN++;
        double sm = 0;
        int ns5 = Math.min(5, smN);
        for (int k = 0; k < ns5; k++) sm += smU[k];
        sm /= ns5;
        base.push(tNs, -sm, tNs - (long) (BASE_S * 1e9));
        double b0 = -base.top();
        lastBaseC = sm - b0;
        // frame-to-frame noise of all frames (edges are rare in steady light; the classifiers' own
        // estimates only see stable stretches, which noise toggling prevents)
        if (frames > 1 && !clipped) noiseAll += 0.05 * (Math.min(Math.abs(un - prevUn), 3 * noiseAll + 0.2) - noiseAll);
        prevUn = un;
        double nz = Math.max(norm.noise, noiseAll);
        boolean byClassifier = c.usable && c.state == 1 && lastBaseC >= Math.max(LOG125, 5 * nz);
        if (firstNs == Long.MIN_VALUE) firstNs = tNs;
        lightOn = tNs - firstNs > 2_000_000_000L && (byClassifier || lastBaseC >= Math.max(ON_FACTOR, 6 * nz)
                || clipped && lastBaseC >= Math.max(LOG125 * 2, 5 * nz));
        return r1 != null ? r1 : r2;
    }

    private long prevT = Long.MIN_VALUE, frameExpNs;

    /** on / off in one domain: normalized log level (lit rooms) or tone peak (dark room) */
    private final class Classifier {
        final boolean dom;               // true: tone peak (dark room)
        int state, stateRun, sinceIdx;
        long sinceNs;
        double noise = 0.05, u, lo, hi, prevU;
        boolean usable;

        Classifier(boolean dom) { this.dom = dom; }

        void reset() { state = 0; stateRun = 0; }

        Result step(double val, boolean clipped, int idx, long tNs) {
            boolean mine = locked && lockedDark == dom;
            prevU = u;
            u = val;
            if (mine) { lo = offLvl; hi = onLvl; }
            else if (dom) { lo = -loP.top(); hi = hiP.top(); }
            else { lo = -loN.top(); hi = hiN.top(); }
            double c = hi - lo;
            usable = mine || (dom ? c >= Math.max(DARK_HI - DARK_LO, 3 * noise) && lo < DARK_LO
                    : c >= Math.max(LOG125, 3 * noise));
            int ns = state;
            if (clipped) {
                ns = 1;
            } else if (usable) {
                double mid = lo + 0.5 * c, h = BAND * c;
                if (u > mid + h) ns = 1;
                else if (u < mid - h) ns = -1;
                else if (ns == 0) ns = u > mid ? 1 : -1;
            } else if (!dom && c >= 0.12 && (lowContrastNoteNs == Long.MIN_VALUE || tNs - lowContrastNoteNs > 5e9)) {
                lowContrastNoteNs = tNs;
                event(tNs, "contrast too low", "ratio", Math.exp(c), "noise", noise);
            }
            if (ns == state && stateRun >= 2 && frames > 1 && !clipped)
                noise += 0.03 * (Math.min(Math.abs(u - prevU), 3 * noise + 0.1) - noise);
            if (mine && ns == state && stateRun >= 2 && !clipped) {
                if (ns == 1) onLvl += 0.1 * (u - onLvl);
                else if (ns == -1) offLvl += 0.1 * (u - offLvl);
            }
            if (ns == state) {
                stateRun++;
                return null;
            }
            long edge = prevT == Long.MIN_VALUE ? tNs : (prevT + tNs) / 2 + frameExpNs / 2;
            int old = state;
            long since = sinceNs;
            int sIdx = sinceIdx;
            state = ns;
            stateRun = 1;
            sinceNs = edge;
            sinceIdx = idx;
            if (old == 0) return null;
            if (phase != SEARCH && !(locked && lockedDark == dom)) return null;   // the code is read in the other domain
            return segment(dom, old == 1, since, edge, sIdx, idx);
        }
    }

    private final Classifier norm = new Classifier(false), tone = new Classifier(true);

    /** sliding window maximum (monotonic deque) */
    private static final class WinMax {
        private final int mask;
        private final long[] t;
        private final double[] v;
        private int h, n;

        WinMax() { this(1024); }

        WinMax(int size) {          // (a power of two)
            mask = size - 1;
            t = new long[size];
            v = new double[size];
        }

        void clear() { h = n = 0; }
        boolean empty() { return n == 0; }
        double top() { return n == 0 ? 0 : v[h]; }

        void push(long tt, double vv, long cut) {
            while (n > 0 && v[(h + n - 1) & mask] <= vv) n--;
            if (n == mask + 1) { h = (h + 1) & mask; n--; }
            t[(h + n) & mask] = tt;
            v[(h + n) & mask] = vv;
            n++;
            while (n > 1 && t[h] < cut) { h = (h + 1) & mask; n--; }
        }
    }

    // ---------------- segments ----------------

    // Duration bounds of n ticks (ns): tick rate +-6 %, +-1 frame and, for on / off durations, +-1
    // exposure (a frame counts as "on" with a small overlap when the light is much brighter than the
    // exposure expects). Rise to rise intervals (cells) are not biased that way.
    // Cells: +-1.5 frames (each edge +-0.5 frame, plus timestamp jitter when the exposure changes);
    // on / off lengths: +-(1 frame + 1 exposure).
    private long lo(int n, boolean cell) { return (long) ((n / rMax - (cell ? 1.5 * frameS : frameS + expS) - 0.004) * 1e9); }
    private long hi(int n, boolean cell) { return (long) ((n / rMin + (cell ? 1.5 * frameS : frameS + expS) + 0.004) * 1e9); }

    /** a finished segment: on / off, edge times from..to, processed frame indices of its first frame and of the next */
    private Result segment(boolean dom, boolean on, long from, long to, int fromIdx, int toIdx) {
        long d = to - from;
        if (!on) {
            switch (phase) {
                case START_DARK: {
                    long cell = to - startRiseNs;
                    int n = p.startOn + p.startDark;
                    // (the cell decides; the dark's own length only roughly: +1 frame, it is biased in low contrast)
                    long slack = (long) (frameS * 1e9);
                    if (d >= lo(p.startDark, false) && d <= hi(p.startDark, false) + slack && cell >= lo(n, true) && cell <= hi(n, true))
                        phase = BITS;
                    else fail(to, "start dark " + ms(d) + ", start cell " + ms(cell));
                    break;
                }
                case BITS: {
                    int k = bits.size();
                    long[] pl = pulses.get(k);
                    long cell = to - pl[0];
                    // the nearer of the two cell lengths at the tick rate so far (rise to rise since the start mark)
                    int c0 = p.bit0On + p.bitDark, c1 = p.bit1On + p.bitDark;
                    int ticksSoFar = p.startOn + p.startDark;
                    for (int bb : bits) ticksSoFar += bb != 0 ? c1 : c0;
                    double hzNow = bits.size() >= 2 ? ticksSoFar / ((pl[0] - startRiseNs) / 1e9) : nominalHz;
                    hzNow = Math.max(rMin, Math.min(rMax, hzNow));
                    double cellTicks = cell / 1e9 * hzNow;
                    int b = cellTicks < (c0 + c1) / 2.0 ? 0 : 1;
                    if (cell < lo(c0, true) || cell > hi(c1, true)) b = -1;
                    if (b < 0 || d > hi(p.bitDark, false) + (long) (frameS * 1e9) || d < 0.4 * frameS * 1e9) {
                        fail(to, "bit " + k + ": cell " + ms(cell) + ", dark " + ms(d));
                    } else {
                        bits.add(b);
                        event(to, "bit", "index", k, "value", b, "cellMs", Math.round(cell / 1e6));
                    }
                    break;
                }
                default:
                    break;
            }
            return null;
        }
        if (phase == BITS) {
            if (pulses.size() != bits.size() || d > hi(p.bit1On, false) || d < 0.6 * frameS * 1e9) {
                fail(to, "pulse " + ms(d) + " after " + bits.size() + " bits");
            } else {
                pulses.add(new long[]{from, to});
                if (pulses.size() == p.bits()) return finish(to);
                return null;
            }
        } else if (phase == START_DARK) {
            fail(to, "pulse instead of the start dark");
        }
        // (longer pulses too: the mark may have merged with noise before it; it is re-timed on its frames)
        if (d >= lo(p.startOn, false) - 0.25e9) startMark(dom, fromIdx, toIdx);
        else if (d > 0.3e9) event(from, "pulse", "lengthMs", Math.round(d / 1e6));
        return null;
    }

    private double val(int k, boolean dom) {
        int i = k % RING;
        if (rc[i]) return Double.POSITIVE_INFINITY;
        return dom ? rr[i] : rn_[i];
    }

    private static double median(List<Double> l) {
        Double[] a = l.toArray(new Double[0]);
        Arrays.sort(a);
        return a[a.length / 2];
    }

    /** check a start mark candidate (on frames a .. b-1) on its frames; enters START_DARK if ok */
    private void startMark(boolean dom, int a, int b) {
        if (!dom && tone.usable) return;      // dark room: the tone peak is clean, exposure normalization is not
        if (phase != SEARCH) return;           // (the other domain found it already)
        int first = Math.max(0, rn - RING);
        if (a < first) a = first;
        if (b - a < 3) {
            event(rt[Math.max(first, b - 1) % RING], "start mark candidate", "rejected", "too few frames", "darkRoom", dom);
            return;
        }
        long minLeadNs = (long) (Math.max(0.25, 25 / rMax - frameS - expS - 0.004) * 1e9);
        double onMed = 0, offMed = 0, mid = 0;
        int ra = a, fb = b;
        // first a rough re-timing from the fall backwards (the segment may start long before the mark,
        // e.g. a stale "on" from noise): the last ~0.5 s before the fall against the window's low level
        {
            int n0 = Math.max(a, fb - 1 - (int) Math.round(0.5 / frameS));
            List<Double> on0 = new ArrayList<>();
            for (int k = n0; k < fb - 1; k++) on0.add(val(k, dom));
            if (on0.isEmpty()) on0.add(val(fb - 1, dom));
            double onEst = median(on0);
            double loEst = dom ? -loP.top() : -loN.top();
            double hiEst = dom ? hiP.top() : hiN.top();
            double mid0 = Double.isInfinite(onEst) ? (loEst + hiEst) / 2 : (onEst + loEst) / 2;
            // (the bootstrap fall may come late: drop trailing frames below the middle first)
            while (fb - 1 > a && !(val(fb - 1, dom) > mid0)) fb--;
            int k = fb - 1;
            while (k - 1 >= a && val(k - 1, dom) > mid0) k--;
            ra = k;
            if (fb - ra < 3) {
                event(rt[ra % RING], "start mark candidate", "rejected", "too few frames above the middle", "darkRoom", dom);
                return;
            }
        }
        for (int iter = 0; iter < 3; iter++) {
            List<Double> on = new ArrayList<>(), lead = new ArrayList<>();
            for (int k = ra + 1; k < fb - 1; k++) on.add(val(k, dom));
            if (on.isEmpty()) for (int k = ra; k < fb; k++) on.add(val(k, dom));
            long riseT = rt[ra % RING];
            // (the frame just before the rise may be partly lit: not used)
            for (int k = ra - 2; k >= first && rt[k % RING] >= riseT - minLeadNs - (long) (frameS * 1e9); k--) lead.add(val(k, dom));
            if (lead.size() < 3) {
                event(riseT, "start mark candidate", "rejected", "listening started just before it");
                return;
            }
            onMed = median(on);
            if (Double.isInfinite(onMed)) {          // (mostly clipped: the brightest unclipped frame, or a lower bound)
                double m = Double.NEGATIVE_INFINITY;
                for (int k = ra; k < fb; k++) m = Math.max(m, dom ? rr[k % RING] : rn_[k % RING]);
                if (dom) m = 1.0;
                onMed = m;
            }
            offMed = median(lead);
            mid = (onMed + offMed) / 2;
            // re-time: the contiguous run above the middle that ends at (or just after) the fall
            int last = fb - 1;
            while (last + 1 < rn && last + 1 - fb < 2 && val(last + 1, dom) > mid) last++;
            while (last > ra && !(val(last, dom) > mid)) last--;
            int na = last;
            while (na - 1 >= first && val(na - 1, dom) > mid) na--;
            if (na == ra && last + 1 == fb) break;
            ra = na;
            fb = last + 1;
            if (fb - ra < 3) {
                event(rt[ra % RING], "start mark candidate", "rejected", "too few frames above the middle", "darkRoom", dom);
                return;
            }
        }
        double c = onMed - offMed;
        long riseT = edgeAt(ra), fallT = edgeAt(fb);
        long dur = fallT - riseT;
        double maxLead = Double.NEGATIVE_INFINITY, minOn = Double.POSITIVE_INFINITY;
        int nLead = 0;
        for (int k = ra - 2; k >= first && rt[k % RING] >= rt[ra % RING] - minLeadNs; k--) {
            maxLead = Math.max(maxLead, val(k, dom));
            nLead++;
        }
        for (int k = ra + 1; k < fb - 1; k++) minOn = Math.min(minOn, val(k, dom));
        String why = null;
        if (!(c >= (dom ? DARK_HI - DARK_LO : LOG125))) why = dom ? String.format(Locale.ROOT, "contrast %.2f of the tone range", c)
                : String.format(Locale.ROOT, "contrast %.2fx", Math.exp(c));
        else if (dur < lo(p.startOn, false) || dur > hi(p.startOn, false)) why = "length";
        else if (nLead < 2) why = "listening started just before it";
        else if (maxLead > mid) why = "not dark before it";
        else if (minOn < mid) why = "not steadily on";
        if (why != null) {
            event(riseT, "start mark candidate", "rejected", why, "lengthMs", Math.round(dur / 1e6),
                    dom ? "peakContrast" : "contrast", dom ? c : Math.exp(c), "darkRoom", dom);
            return;
        }
        locked = true;
        lockedDark = dom;
        onLvl = onMed;
        offLvl = offMed;
        Classifier cl = dom ? tone : norm;
        cl.noise = Math.min(cl.noise, 0.25 * c);
        cl.state = -1;                     // (the fall is the current frame or just before it)
        cl.sinceNs = fallT;
        cl.sinceIdx = fb;
        cl.stateRun = 1;
        phase = START_DARK;
        startRiseNs = riseT;
        startFallNs = fallT;
        bits.clear();
        pulses.clear();
        event(riseT, "start mark", "lengthMs", Math.round(dur / 1e6), dom ? "peakContrast" : "contrast", dom ? c : Math.exp(c), "darkRoom", dom);
    }

    /** edge time before processed frame k (between frame k-1 and k, plus half the exposure) */
    private long edgeAt(int k) {
        if (k >= rn) return lastT;
        if (k <= 0 || k - 1 < rn - RING) return rt[k % RING];
        return (rt[(k - 1) % RING] + rt[k % RING]) / 2 + Math.max(0, re[k % RING]) / 2;
    }

    private void fail(long tNs, String why) {
        if (phase == BITS && bits.size() > 0 || phase == START_DARK) {
            lastProblem = why;
            event(tNs, "code broken", "why", why, "bits", bits.size());
        }
        phase = SEARCH;
        locked = false;
        bits.clear();
        pulses.clear();
    }

    private Result finish(long lastFall) {
        int n = pulses.size();
        long lastRise = pulses.get(n - 1)[0];
        int ticks = p.startOn + p.startDark;
        for (int b : bits) ticks += (b != 0 ? p.bit1On : p.bit0On) + p.bitDark;
        double hz = ticks / ((lastRise - startRiseNs) / 1e9);
        hz = Math.max(nominalHz * 0.93, Math.min(nominalHz * 1.07, hz));
        double sum = (startFallNs - startRiseNs) / 1e9 - p.startOn / hz;
        for (int k = 0; k < bits.size(); k++)
            sum += (pulses.get(k)[1] - pulses.get(k)[0]) / 1e9 - (bits.get(k) != 0 ? p.bit1On : p.bit0On) / hz;
        double delta = sum / (bits.size() + 1);
        double lastOn = (lastFall - lastRise) / 1e9 - delta;
        int last = lastOn * hz < (p.bit0On + p.bit1On) / 2.0 ? 0 : 1;
        int[] b = new int[n];
        for (int k = 0; k < n - 1; k++) b[k] = bits.get(k);
        b[n - 1] = last;
        phase = SEARCH;
        locked = false;
        bits.clear();
        pulses.clear();
        int[] f = RunFile.decodeHeader(b);
        if (f == null) {
            crcErrors++;
            lastProblem = "header CRC error";
            event(lastFall, "CRC error", "bits", Arrays.toString(b));
            return null;
        }
        Result r = new Result();
        r.run = f[0];
        r.section = f[1];
        r.hash8 = f[2];
        r.bits = b;
        r.startRiseNs = startRiseNs + (long) (delta / 2 * 1e9);
        r.lastFallNs = lastFall - (long) (delta / 2 * 1e9);
        r.startToLastFallTicks = p.startToLastFall(b);
        r.tickHz = hz;
        r.endNs = r.lastFallNs + (long) (p.bitDark / hz * 1e9);
        decoded++;
        event(lastFall, "header", "run", r.run, "section", r.section, "hash8", r.hash8);
        return r;
    }

    private static String ms(long ns) { return Math.round(ns / 1e6) + " ms"; }

    /** a short state line for the UI */
    public String diagnostic() {
        return String.format(Locale.ROOT, "light %s, peak %.2f, %.1fx the dark level, contrast %.2fx%s, %s, lag %d, last: %s",
                lightOn ? "ON" : "off", lastPeak, Math.exp(lastBaseC), contrastRatio(), lastUsable ? "" : " (too low)",
                darkRoom() ? "dark room" : "normalized", lag, lastEvent.isEmpty() ? "-" : lastEvent);
    }
}
