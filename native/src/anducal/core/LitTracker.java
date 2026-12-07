// Light on / off per frame with edge times (between two frames, plus half the exposure).
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

final class LitTracker {
    boolean lit;
    boolean known;              // at least one frame seen
    long sinceNs;               // edge time of the current state
    long prevSegmentNs = -1;    // duration of the segment before the current one
    private long lastT = Long.MIN_VALUE;

    /** returns +1 for a rising edge, -1 for a falling edge, 0 otherwise */
    int update(long tNs, long exposureNs, boolean on) {
        long prev = lastT;
        lastT = tNs;
        if (!known) {
            known = true;
            lit = on;
            sinceNs = tNs;
            return 0;
        }
        if (on == lit) return 0;
        long edge = (prev + tNs) / 2 + Math.max(0, exposureNs) / 2;
        prevSegmentNs = edge - sinceNs;
        lit = on;
        sinceNs = edge;
        return on ? 1 : -1;
    }

    long stateFor(long tNs) { return tNs - sinceNs; }

    void reset() {
        known = false;
        prevSegmentNs = -1;
        lastT = Long.MIN_VALUE;
    }
}
