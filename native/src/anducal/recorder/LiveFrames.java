// The last frames for the live graph and value display (written by the camera threads, read by the UI).
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import anducal.core.CameraPort;

final class LiveFrames {
    static final int RING = 4096;
    private final long[] t = new long[RING];
    private final float[] v = new float[RING];
    private final float[] lum = new float[RING];   // brightness independent of exposure / ISO
    private int pos = -1, count;
    private CameraPort.Frame last;

    synchronized void add(CameraPort.Frame f) {
        if (count > 0 && f.tNs < t[pos]) clear();      // new mode / time base
        pos = (pos + 1) % RING;
        t[pos] = f.tNs;
        v[pos] = (float) f.peak;
        lum[pos] = (float) luminance(f);
        if (count < RING) count++;
        last = f;
    }

    /** relative scene brightness of the ROI: raw values are already divided by exposure x ISO; camera
     *  values (0..255, gamma) are linearised roughly and divided by exposure x ISO */
    static double luminance(CameraPort.Frame f) {
        if (f.linear) return Math.max(f.r, Math.max(f.g, f.b));
        double lin = Math.pow(Math.max(0, f.peak), 2.2);
        double norm = f.exposureNs > 0 && f.iso > 0 ? f.exposureNs / 1e6 * f.iso / 100.0 : 1;
        return lin / norm;
    }

    /** like window(), with the luminance instead of the peak */
    synchronized int lumWindow(long windowNs, float[] outV) {
        if (count == 0) return 0;
        long end = t[pos];
        int n = 0;
        for (int k = 0; k < count && n < outV.length; k++) {
            int i = (pos - k + RING) % RING;
            if (end - t[i] > windowNs) break;
            n++;
        }
        for (int j = 0; j < n; j++) outV[j] = lum[(pos - (n - 1 - j) + RING) % RING];
        return n;
    }

    synchronized void clear() { pos = -1; count = 0; last = null; }

    synchronized CameraPort.Frame last() { return last; }

    /** copies the frames of the last `windowNs` (oldest first) into t / v; returns the count */
    synchronized int window(long windowNs, long[] outT, float[] outV) {
        if (count == 0) return 0;
        long end = t[pos];
        int n = 0;
        for (int k = 0; k < count && n < outT.length; k++) {
            int i = (pos - k + RING) % RING;
            if (end - t[i] > windowNs) break;
            n++;
        }
        for (int j = 0; j < n; j++) {
            int i = (pos - (n - 1 - j) + RING) % RING;
            outT[j] = t[i];
            outV[j] = v[i];
        }
        return n;
    }
}
