// Per-frame samples of one section, written as the "samples" columns of a recording.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.io.IOException;
import java.io.Writer;
import java.util.Arrays;

final class Samples {
    int n;
    long[] t = new long[1024], frame = new long[1024], exp = new long[1024];
    double[] r = new double[1024], g = new double[1024], b = new double[1024], sat = new double[1024];
    int[] iso = new int[1024];

    void add(CameraPort.Frame f) {
        if (n == t.length) {
            int c = 2 * n;
            t = Arrays.copyOf(t, c); frame = Arrays.copyOf(frame, c); exp = Arrays.copyOf(exp, c);
            r = Arrays.copyOf(r, c); g = Arrays.copyOf(g, c); b = Arrays.copyOf(b, c); sat = Arrays.copyOf(sat, c);
            iso = Arrays.copyOf(iso, c);
        }
        t[n] = f.tNs; frame[n] = f.frame; exp[n] = f.exposureNs; iso[n] = f.iso;
        r[n] = f.r; g[n] = f.g; b[n] = f.b; sat[n] = f.sat;
        n++;
    }

    private interface Col { String at(int i); }

    private void column(Writer w, String name, Col c, boolean last) throws IOException {
        w.write("  " + Json.quote(name) + ": [");
        for (int i = 0; i < n; i++) {
            if (i > 0) w.write(i % 16 == 0 ? ",\n   " : ", ");
            w.write(c.at(i));
        }
        w.write(last ? "]\n" : "],\n");
    }

    /** the "samples" object: t in ms from baseNs, frame numbers from the first frame */
    void write(Writer w, final long baseNs) throws IOException {
        final long f0 = n > 0 ? frame[0] : 0;
        w.write("{\n");
        column(w, "t", i -> Json.fixed((t[i] - baseNs) / 1e6, 3), false);
        column(w, "frame", i -> Long.toString(frame[i] - f0), false);
        column(w, "r", i -> Json.num(r[i], 6), false);
        column(w, "g", i -> Json.num(g[i], 6), false);
        column(w, "b", i -> Json.num(b[i], 6), false);
        column(w, "sat", i -> Json.num(sat[i], 4), false);
        column(w, "exposureMs", i -> exp[i] > 0 ? Json.num(exp[i] / 1e6, 6) : "null", false);
        column(w, "iso", i -> iso[i] > 0 ? Integer.toString(iso[i]) : "null", true);
        w.write("}");
    }
}
