// A simulated camera (CameraPort) looking at a SimLight: frame rate per mode, exposure integrated over
// the frame, auto exposure with lag (listen / hs), manual exposure applied 3 frames late, raw linear
// with 12-bit clipping and noise, dropped frames, mode switch delay 0.3-1 s, hs video delivered with
// onVideoFrames after stopVideo. Single threaded: step() advances the simulated time to the next event.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.test;

import anducal.core.CameraPort;

import java.util.ArrayList;
import java.util.List;
import java.util.Random;

public final class SimCamera implements CameraPort {
    public static final double WHITE = 4031;     // raw range above black

    public final SimLight light;
    final Random rnd;
    private Events ev;
    public double now = 0;                       // simulated time (s)

    // settings of the simulated phone
    public int listenFps = 30;
    public double dropProb = 0.003;
    public long minExp = 20000;
    public int minIso = 50, maxIso = 3200;
    public double aeStep = 1.0 / 3;
    public int hsLiveDivider = 4;
    public int manualDelay = 3;                  // frames until a manual exposure takes effect
    public boolean roundIso = false;             // the sensor reports a slightly different ISO (1179 -> 1178)
    public double flickerProb = 0;               // random bright single frames (listen mode)
    public boolean flickerOnlyInDark = false;
    // listen mode realism (defaults: off)
    public double mainsFlicker = 0;              // ambient light modulated at 100 Hz, +- this fraction per frame
    private final double mainsPhase;
    public double spot = 1;                      // fraction of the ROI lit by the light (the rest: ambient only)
    public double aeTau = 0.25;                  // AE time constant (s)
    public double aeMaxStep = 1.15;              // AE: largest change per 1/30 s
    public int reportLag = 0;
    public boolean skipListenModeReady = false;
    public double listenExtraNoise = 0;          // extra noise (of 255) in listen mode, e.g. high gain in the dark  // a camera layer that never says LISTEN is ready                    // listen: +1 the frame reports the previous frame's exposure, -1 the next one's
    private long prevActE = 0;
    private int prevActIso = 0;
    private Frame held;

    private Mode mode, pending;
    private double readyAt = Double.NaN, nextFrame = Double.NaN;
    private long frameNo = 1000;
    private long expNs = 10000000;
    private int iso = 100;
    private final List<long[]> manualQueue = new ArrayList<>();   // {applyFrame, exp, iso}
    private double aeX = 5;                       // AE: exposure ms x ISO / 100
    private int comp;
    private boolean locked;
    private boolean recording;
    private List<Frame> videoFrames = new ArrayList<>();
    private List<Frame> toDeliver;
    private double deliverAt = Double.NaN;
    private String deliverName;
    private int videoCount;
    private int liveCount;

    // logs for the tests
    public final List<double[]> manualLog = new ArrayList<>();    // {time, frameNo applied, exp, iso}
    public final List<String> calls = new ArrayList<>();
    public double videoStartT = Double.NaN, videoStopT = Double.NaN;

    public SimCamera(SimLight light, long seed) {
        this.light = light;
        rnd = new Random(seed * 0x9E3779B97F4A7C15L + 0x1234567L);
        mainsPhase = 2 * Math.PI * rnd.nextDouble();
    }

    @Override public void setEvents(Events e) { ev = e; }

    @Override public void configure(Mode m) {
        calls.add(String.format("%.3f configure %s", now, m));
        mode = null;
        pending = m;
        readyAt = now + 0.3 + 0.7 * rnd.nextDouble();
        manualQueue.clear();
    }

    @Override public void setManualExposure(long exposureNs, int iso) {
        long e = Math.max(minExp, Math.min(maxExposureNs(mode != null ? mode.fps : 30), exposureNs));
        int i = Math.max(minIso, Math.min(maxIso, iso));
        if (roundIso && i > 1000) i -= 1;
        manualQueue.add(new long[]{frameNo + manualDelay, e, i});
        manualLog.add(new double[]{now, frameNo + manualDelay, e, i});
    }

    @Override public void setAutoExposure(int compensationSteps, boolean lock) {
        comp = Math.max(minAeCompensationSteps(), Math.min(maxAeCompensationSteps(), compensationSteps));
        locked = lock;
    }

    @Override public long minExposureNs() { return minExp; }
    @Override public long maxExposureNs(int fps) { return (long) (1e9 / fps * 0.97); }
    @Override public int minIso() { return minIso; }
    @Override public int maxIso() { return maxIso; }
    @Override public double aeStepEv() { return aeStep; }

    @Override public void startVideo(String name) {
        calls.add(String.format("%.3f startVideo %s", now, name));
        recording = true;
        videoFrames = new ArrayList<>();
        videoStartT = now;
    }

    @Override public void stopVideo() {
        calls.add(String.format("%.3f stopVideo", now));
        if (!recording) return;
        recording = false;
        videoStopT = now;
        toDeliver = videoFrames;
        deliverName = "sim-video-" + (++videoCount) + ".mp4";
        deliverAt = now + 0.5 + toDeliver.size() / 240.0 * 0.3;
    }

    @Override public void close() {}

    @Override public java.util.Map<String, Object> cameraFacts() {
        return anducal.core.Json.map("sensor", "simulated", "white", WHITE, "colorMatrix", new double[]{1, 0, 0, 0, 1, 0, 0, 0, 1});
    }

    public Mode mode() { return mode; }

    /** advance to the next event; returns false when there is nothing to do */
    public boolean step() {
        double t = Double.POSITIVE_INFINITY;
        int what = 0;
        if (pending != null && readyAt < t) { t = readyAt; what = 1; }
        if (mode != null && nextFrame < t) { t = nextFrame; what = 2; }
        if (!Double.isNaN(deliverAt) && deliverAt < t) { t = deliverAt; what = 3; }
        if (what == 0) return false;
        now = t;
        if (what == 1) {
            mode = pending;
            pending = null;
            nextFrame = now;
            if (Mode.RAW.equals(mode.kind) || Mode.YUV.equals(mode.kind)) { expNs = 10000000; iso = 100; }
            else { comp = 0; locked = false; }
            if (!(skipListenModeReady && Mode.LISTEN.equals(mode.kind))) ev.onModeReady(mode, "sim " + mode);
        } else if (what == 2) {
            frame();
        } else {
            List<Frame> fs = toDeliver;
            String name = deliverName;
            toDeliver = null;
            deliverAt = Double.NaN;
            for (int k = 0; k < fs.size(); k += 2000) ev.onVideoFrames(new ArrayList<>(fs.subList(k, Math.min(fs.size(), k + 2000))), false, null);
            ev.onVideoFrames(new ArrayList<Frame>(), true, name);
        }
        return true;
    }

    private double gauss() { return rnd.nextGaussian(); }

    /** clipped mean and saturated fraction of an ROI whose pixels spread uniformly +-20 % around m */
    public double hotFrac = 0, hotGain = 1;      // a hot centre: this fraction of the ROI pixels at this gain
    public int minComp = Integer.MIN_VALUE, maxComp = Integer.MIN_VALUE;   // AE compensation range (steps)

    @Override public int minAeCompensationSteps() { return minComp != Integer.MIN_VALUE ? minComp : (int) Math.round(-2 / aeStep); }
    @Override public int maxAeCompensationSteps() { return maxComp != Integer.MIN_VALUE ? maxComp : (int) Math.round(2 / aeStep); }

    /** clipped mean and saturated fraction, with the optional hot centre */
    double[] clipRoi(double m) {
        if (hotFrac <= 0) return clip(m);
        double b = (1 - hotFrac * hotGain) / (1 - hotFrac);
        double[] u = clip(m * b);
        double hot = Math.min(1, m * hotGain);
        return new double[]{(1 - hotFrac) * u[0] + hotFrac * hot, (1 - hotFrac) * u[1] + (m * hotGain >= 0.98 ? hotFrac : 0)};
    }

    static double[] clip(double m) {
        double w = 0.2;
        if (m <= 0) return new double[]{m, 0};
        double mean;
        if (m * (1 + w) <= 1) mean = m;
        else if (m * (1 - w) >= 1) mean = 1;
        else {
            double uc = 1 / m;
            mean = (m * (uc * uc - (1 - w) * (1 - w)) / 2 + (1 + w - uc)) / (2 * w);
        }
        double sat = Math.max(0, Math.min(1, (1 + w - 0.98 / m) / (2 * w)));
        return new double[]{mean, sat};
    }

    private void frame() {
        Mode m = mode;
        int fps = Mode.LISTEN.equals(m.kind) ? listenFps : m.fps;
        double period = 1.0 / fps * (1 + 0.002 * gauss());
        double t0 = now;
        nextFrame = now + period;
        long fno = frameNo++;
        boolean manual = Mode.RAW.equals(m.kind) || Mode.YUV.equals(m.kind);
        long e;
        int is;
        if (manual) {
            for (int k = 0; k < manualQueue.size(); k++) {
                long[] q = manualQueue.get(k);
                if (q[0] <= fno) { expNs = q[1]; iso = (int) q[2]; manualQueue.remove(k); k--; }
            }
            e = Math.min(expNs, maxExposureNs(fps));
            is = iso;
        } else {
            double maxMs = maxExposureNs(fps) / 1e6;
            double xMin = minExp / 1e6 * minIso / 100, xMax = maxMs * maxIso / 100;
            aeX = Math.max(xMin, Math.min(xMax, aeX));
            double ems = Math.min(aeX, maxMs);
            if (ems < minExp / 1e6) ems = minExp / 1e6;
            e = (long) (ems * 1e6);
            is = (int) Math.round(Math.max(minIso, Math.min(maxIso, aeX * 100 / ems)));
        }
        double ems = e / 1e6;
        double[] in = light.integral(t0, t0 + ems / 1000);
        double k = is / 100.0;
        // ambient part (with 100 Hz flicker) and the light's part (only on the spot)
        double amb = light.ambient * ems;
        double ambF = amb * (1 + mainsFlicker * Math.sin(2 * Math.PI * 100 * (t0 + ems / 2000) + mainsPhase));
        double[] mean = new double[3], meanAmb = new double[3], meanSpot = new double[3];
        double sat = 0;
        for (int c = 0; c < 3; c++) {
            double[] cs = clipRoi((in[c] - amb + ambF) * k), ca = clip(ambF * k);
            meanSpot[c] = cs[0];
            meanAmb[c] = ca[0];
            mean[c] = spot * cs[0] + (1 - spot) * ca[0];
            sat = Math.max(sat, spot * cs[1] + (1 - spot) * ca[1]);
        }
        Frame f = new Frame();
        f.tNs = (long) (t0 * 1e9);
        f.frame = fno;
        f.exposureNs = e;
        f.iso = is;
        f.sat = sat;
        if (Mode.RAW.equals(m.kind)) {
            double peak = 0;
            double[] v = new double[3];
            for (int c = 0; c < 3; c++) {
                double dn = mean[c] * WHITE;
                dn += gauss() * (0.4 + 0.3 * k / 4 + 0.0015 * dn);
                dn = Math.min(WHITE, dn);
                v[c] = dn;
                peak = Math.max(peak, dn / WHITE);
            }
            f.r = v[0] / (ems * k); f.g = v[1] / (ems * k); f.b = v[2] / (ems * k);
            f.peak = peak;
            f.linear = true;
        } else {
            boolean gamma = Mode.LISTEN.equals(m.kind);
            double[] v = new double[3];
            for (int c = 0; c < 3; c++) {
                double x = gamma ? spot * Math.pow(Math.max(0, Math.min(1, meanSpot[c])), 1 / 2.2)
                        + (1 - spot) * Math.pow(Math.max(0, Math.min(1, meanAmb[c])), 1 / 2.2) : Math.min(1, mean[c]);
                double y = 255 * x + gauss() * (0.6 + 0.004 * 255 * x + 0.4 * Math.min(4, k / 8) + (gamma ? listenExtraNoise : 0));
                v[c] = Math.max(0, Math.min(255, y));
            }
            if (flickerProb > 0 && rnd.nextDouble() < flickerProb && (!flickerOnlyInDark || darkAround(t0, 0.4))) {
                double add = 60 + 150 * rnd.nextDouble();
                for (int c = 0; c < 3; c++) v[c] = Math.min(255, v[c] + add);
            }
            f.r = v[0]; f.g = v[1]; f.b = v[2];
            f.peak = Math.max(v[0], Math.max(v[1], v[2])) / 255;
            f.linear = false;
            // auto exposure (metering: half the ROI, half the dark surroundings), lag and limited speed
            if (!locked) {
                double meter = 0.5 * Math.max(mean[0], Math.max(mean[1], mean[2])) + 0.5 * light.ambient * ems * k;
                double target = 0.18 * Math.pow(2, comp * aeStep);
                double a = 1 - Math.exp(-period / aeTau);
                double fac = Math.pow(target / Math.max(meter, 1e-5), a);
                double lim = Math.pow(aeMaxStep, period * 30);
                fac = Math.max(1 / lim, Math.min(lim, fac));
                aeX *= fac;
            }
        }
        boolean hs = Mode.HS.equals(m.kind);
        if (hs && recording) videoFrames.add(copy(f));
        if (rnd.nextDouble() < dropProb) return;           // dropped frame
        if (hs && (liveCount++ % hsLiveDivider) != 0) return;
        if (Mode.LISTEN.equals(m.kind) && reportLag != 0) {
            long actE = f.exposureNs;
            int actI = f.iso;
            if (reportLag > 0) {
                if (prevActE > 0) { f.exposureNs = prevActE; f.iso = prevActIso; }
                prevActE = actE;
                prevActIso = actI;
            } else {
                Frame h = held;
                held = f;
                if (h == null) return;
                h.exposureNs = actE;
                h.iso = actI;
                f = h;
            }
        }
        ev.onFrame(f);
    }

    private boolean darkAround(double t, double w) {
        for (double x = t - w; x <= t + w; x += 0.01) if (light.at(x) > 0) return false;
        return true;
    }

    static Frame copy(Frame f) {
        Frame c = new Frame();
        c.tNs = f.tNs; c.frame = f.frame; c.r = f.r; c.g = f.g; c.b = f.b; c.sat = f.sat; c.peak = f.peak;
        c.exposureNs = f.exposureNs; c.iso = f.iso; c.linear = f.linear;
        return c;
    }
}
