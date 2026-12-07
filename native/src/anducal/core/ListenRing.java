// The last 90 s of listen-mode frames with the header decoder's view of them, and the decoder's
// event log: written as listen-<n>.json when listening ends without a header (diagnostics).
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.io.IOException;
import java.io.Writer;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

final class ListenRing {
    static final long KEEP_NS = 90_000_000_000L;
    private static final int N = 8192;
    private static final int LOG_MAX = 4000;

    private final long[] t = new long[N], exp = new long[N];
    private final float[] r = new float[N], g = new float[N], b = new float[N], peak = new float[N], sat = new float[N],
            level = new float[N], low = new float[N], high = new float[N];
    private final int[] iso = new int[N];
    private final byte[] state = new byte[N];
    private int n;                                   // frames in all
    final List<Map<String, Object>> log = new ArrayList<>();
    int dropped;

    void clear() {
        n = 0;
        log.clear();
        dropped = 0;
    }

    int frames() { return n; }

    void add(CameraPort.Frame f, HeaderDecoder d) {
        int i = n % N;
        t[i] = f.tNs; exp[i] = f.exposureNs; iso[i] = f.iso;
        r[i] = (float) f.r; g[i] = (float) f.g; b[i] = (float) f.b; peak[i] = (float) f.peak; sat[i] = (float) f.sat;
        level[i] = (float) d.level(); low[i] = (float) d.low(); high[i] = (float) d.high();
        state[i] = (byte) d.state();
        n++;
    }

    void event(Map<String, Object> e) {
        if (log.size() >= LOG_MAX) { log.remove(0); dropped++; }
        log.add(e);
    }

    void event(long tNs, String what, Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("tNs", tNs);
        m.put("event", what);
        for (int k = 0; k + 1 < kv.length; k += 2) m.put(String.valueOf(kv[k]), kv[k + 1]);
        event(m);
    }

    private interface Col { String at(int i); }

    private void column(Writer w, String name, int from, Col c, boolean last) throws IOException {
        w.write("  " + Json.quote(name) + ": [");
        for (int k = from; k < n; k++) {
            if (k > from) w.write((k - from) % 16 == 0 ? ",\n   " : ", ");
            w.write(c.at(k % N));
        }
        w.write(last ? "]\n" : "],\n");
    }

    /** the file: meta first, then the frames of the last 90 s (t in ms from t0Ns) and the log */
    void write(Writer w, Map<String, Object> meta) throws IOException {
        int from = Math.max(0, n - N);
        long lastT = n > 0 ? t[(n - 1) % N] : 0;
        while (from < n && t[from % N] < lastT - KEEP_NS) from++;
        final long base = from < n ? t[from % N] : 0;
        Map<String, Object> m = new LinkedHashMap<>(meta);
        m.put("t0Ns", base);
        m.put("frameCount", n - from);
        m.put("framesListened", n);
        m.put("columns", "level / low / high: the decoder's log level of the frame and its low / high levels; "
                + "state: 1 on, -1 off, 0 unknown (the decoder runs one frame behind)");
        List<Object> lg = new ArrayList<>();
        for (Map<String, Object> e : log) {
            Map<String, Object> x = new LinkedHashMap<>(e);
            Object tn = x.remove("tNs");
            if (tn instanceof Long && (Long) tn >= 0) x.put("t", ((Long) tn - base) / 1e6);
            lg.add(x);
        }
        m.put("listenLogDropped", dropped);
        String head = Json.write(m, 1);
        int end = head.lastIndexOf('}');
        while (end > 0 && Character.isWhitespace(head.charAt(end - 1))) end--;
        w.write(head, 0, end);
        w.write(",\n \"listenLog\": " + Json.write(lg, 1));
        w.write(",\n \"frames\": {\n");
        column(w, "t", from, i -> Json.fixed((t[i] - base) / 1e6, 3), false);
        column(w, "r", from, i -> Json.fixed(r[i], 2), false);
        column(w, "g", from, i -> Json.fixed(g[i], 2), false);
        column(w, "b", from, i -> Json.fixed(b[i], 2), false);
        column(w, "peak", from, i -> Json.fixed(peak[i], 4), false);
        column(w, "sat", from, i -> Json.fixed(sat[i], 4), false);
        column(w, "exposureMs", from, i -> Json.fixed(exp[i] / 1e6, 4), false);
        column(w, "iso", from, i -> Integer.toString(iso[i]), false);
        column(w, "level", from, i -> Json.fixed(level[i], 3), false);
        column(w, "low", from, i -> Json.fixed(low[i], 3), false);
        column(w, "high", from, i -> Json.fixed(high[i], 3), false);
        column(w, "state", from, i -> Integer.toString(state[i]), true);
        w.write(" }\n}\n");
    }
}
