// The last minutes of camera frames and mode changes, as the run logic received them; written
// into the result folder when a run ends, so a run that fails (e.g. no header detected) can be
// diagnosed afterwards: trace.json.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import java.io.IOException;
import java.io.Writer;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

import anducal.core.CameraPort;

final class FrameTrace {
    static final int N = 1 << 15;   // ~9 min at 60 fps, ~2 min of the hs live preview

    private final long[] t = new long[N], exp = new long[N];
    private final float[] r = new float[N], g = new float[N], b = new float[N], peak = new float[N], sat = new float[N];
    private final int[] iso = new int[N];
    private final byte[] mode = new byte[N];
    private int pos, count;
    private byte cur;
    private final List<String> events = new ArrayList<>();
    private final long t0 = System.nanoTime();

    synchronized void event(String what) {
        if (events.size() < 5000)
            events.add(String.format(Locale.ROOT, "%.3f %s", (System.nanoTime() - t0) / 1e9, what));
    }

    synchronized void configure(CameraPort.Mode m) {
        cur = (byte) (m == null ? 0 : m.kind.charAt(0));
        event("configure " + m);
    }

    synchronized void frame(CameraPort.Frame f) {
        int i = pos;
        t[i] = f.tNs; exp[i] = f.exposureNs; iso[i] = f.iso;
        r[i] = (float) f.r; g[i] = (float) f.g; b[i] = (float) f.b;
        peak[i] = (float) f.peak; sat[i] = (float) f.sat; mode[i] = cur;
        pos = (pos + 1) % N;
        if (count < N) count++;
    }

    synchronized void write(Writer w) throws IOException {
        int start = (pos - count + N) % N;
        w.write("{\n\"format\": \"anduril-cal-trace\", \"version\": 1,\n\"events\": [");
        for (int i = 0; i < events.size(); i++) {
            w.write(i == 0 ? "\n" : ",\n");
            w.write("\"" + events.get(i).replace("\\", "\\\\").replace("\"", "\\\"") + "\"");
        }
        w.write("\n],\n\"frames\": {\"columns\": [\"tNs\", \"mode\", \"r\", \"g\", \"b\", \"peak\", \"sat\", \"exposureNs\", \"iso\"],\n\"rows\": [");
        for (int k = 0; k < count; k++) {
            int i = (start + k) % N;
            w.write(k == 0 ? "\n" : ",\n");
            w.write(String.format(Locale.ROOT, "[%d,\"%c\",%.5g,%.5g,%.5g,%.5g,%.4g,%d,%d]",
                t[i], mode[i] == 0 ? '?' : (char) mode[i], r[i], g[i], b[i], peak[i], sat[i], exp[i], iso[i]));
        }
        w.write("\n]}\n}\n");
    }
}
