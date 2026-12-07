// Maps camera time to the section's ticks (tick 0 = start of the setup window).
// Starts from the decoded header (its start mark and last bit, with the tick rate measured over the
// code) and is refined with anchors (sync flashes, gap edges): a least squares line through all
// anchors, the rate clamped to nominal +-7 %.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

final class SectionClock {
    private final double nominal;
    private double hz;
    private long t0Ns;                 // time of tick 0
    private long lastAnchorNs;
    private final long baseNs;         // time origin for the fit (precision)
    private double sw, st, sk, stt, stk;
    private int n;

    SectionClock(double nominalHz, HeaderDecoder.Result h, RunFile.Protocol p) {
        nominal = nominalHz;
        hz = h.tickHz;
        double fallTick = -(p.bitDark + p.tailDark);
        t0Ns = h.lastFallNs + (long) (-fallTick / hz * 1e9);
        baseNs = h.startRiseNs;
        add(fallTick - h.startToLastFallTicks, h.startRiseNs);
        add(fallTick, h.lastFallNs);
        lastAnchorNs = h.lastFallNs;
    }

    double hz() { return hz; }
    long t0Ns() { return t0Ns; }

    double tick(long tNs) { return (tNs - t0Ns) / 1e9 * hz; }

    long timeOf(double tick) { return t0Ns + (long) (tick / hz * 1e9); }

    /** tolerance of the clock now (s) */
    double tolS(long tNs) {
        return 0.25 + 0.015 * Math.max(0, (tNs - lastAnchorNs) / 1e9);
    }

    double tolTicks(long tNs) { return tolS(tNs) * hz; }

    boolean plausible(double tick, long tNs) {
        return Math.abs(tick(tNs) - tick) <= tolTicks(tNs);
    }

    /** an observed edge at a known tick; ignored (false) when it does not fit the clock */
    boolean anchor(double tick, long tNs) {
        if (!plausible(tick, tNs)) return false;
        add(tick, tNs);
        lastAnchorNs = tNs;
        return true;
    }

    private void add(double tick, long tNs) {
        double t = (tNs - baseNs) / 1e9;
        sw += 1; st += t; sk += tick; stt += t * t; stk += t * tick;
        n++;
        double var = stt - st * st / sw;
        if (n >= 2 && var > 1.0) {        // span of a few seconds at least
            double b = (stk - st * sk / sw) / var;
            b = Math.max(nominal * 0.93, Math.min(nominal * 1.07, b));
            double a = (sk - b * st) / sw;
            hz = b;
            t0Ns = baseNs + (long) (-a / b * 1e9);
        }
    }
}
