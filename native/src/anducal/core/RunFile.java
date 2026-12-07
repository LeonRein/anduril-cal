// A run file (runs/<name>.json, written by tools/sequences.py): typed access and validation.
// See docs/RUNS.md.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;

public final class RunFile {
    public static final String FORMAT = "anduril-cal-run";
    public static final int KIND_DARK = 1, KIND_MAIN = 2, KIND_AUX = 3, KIND_LEVEL = 4;

    public final Map<String, Object> raw;
    public final String name, button, title, hash;
    public final int run, hash8;
    public final double tickHzNominal;
    public final int startWaitTicks, totalTicks;
    public final Protocol protocol;
    public final List<Section> sections;

    /** header pulse code timing in ticks (docs/RUNS.md "Header code") */
    public static final class Protocol {
        public final int leadDark, startOn, startDark, bit0On, bit1On, bitDark, tailDark, dataBits, crcBits;

        public Protocol(int leadDark, int startOn, int startDark, int bit0On, int bit1On, int bitDark, int tailDark,
                        int dataBits, int crcBits) {
            this.leadDark = leadDark; this.startOn = startOn; this.startDark = startDark;
            this.bit0On = bit0On; this.bit1On = bit1On; this.bitDark = bitDark; this.tailDark = tailDark;
            this.dataBits = dataBits; this.crcBits = crcBits;
        }

        /** the protocol of tools/sequences.py HEADER */
        public static Protocol standard() { return new Protocol(32, 40, 12, 6, 14, 6, 24, 16, 4); }

        public int bits() { return dataBits + crcBits; }

        /** ticks of the whole header (lead dark .. tail dark) for these bits */
        public int headerTicks(int[] bits) {
            int t = leadDark + startOn + startDark + tailDark;
            for (int b : bits) t += (b != 0 ? bit1On : bit0On) + bitDark;
            return t;
        }

        /** ticks from the rising edge of the start mark to the falling edge of the last bit */
        public int startToLastFall(int[] bits) {
            int t = startOn + startDark;
            for (int k = 0; k < bits.length; k++) t += (bits[k] != 0 ? bit1On : bit0On) + (k < bits.length - 1 ? bitDark : 0);
            return t;
        }
    }

    public static final class Camera {
        public final String mode;     // "raw", "yuv", "hs"
        public final int fps;
        public final int pwmMs;       // 0: no constraint
        public final String channel;  // "g", "max", ...

        Camera(String mode, int fps, int pwmMs, String channel) {
            this.mode = mode; this.fps = fps; this.pwmMs = pwmMs; this.channel = channel;
        }

        public boolean isHs() { return "hs".equals(mode); }

        public CameraPort.Mode toMode() { return new CameraPort.Mode(mode, fps, pwmMs); }
    }

    public static final class Step {
        public final Map<String, Object> raw;
        public final int index, kind, ticks, startTick, group;
        public final double expect;
        public final String led, tag, block;

        Step(Map<String, Object> m, String what) {
            raw = m;
            index = (int) Json.optNum(m, "index", -1);
            kind = Json.integer(Json.req(m, "kind", what), what + ".kind");
            ticks = (int) Json.optNum(m, "ticks", 0);   // (the reference has none)
            startTick = (int) Json.optNum(m, "start_tick", 0);
            group = (int) Json.optNum(m, "group", -1);
            expect = Json.optNum(m, "expect", 0.0);
            led = Json.optStr(m, "led", null);
            tag = Json.optStr(m, "tag", "");
            block = Json.optStr(m, "block", "");
        }

        public int endTick() { return startTick + ticks; }

        public boolean lit() { return expect > 0; }
    }

    public static final class Group {
        public final int group;
        public final double maxExpect, minExpect;
        public final int ticks;
        public final List<String> leds, blocks;
        // derived from the timeline
        public int firstTick = -1, endTick = -1;      // first / after the last non-gap step of the group
        public int gapStart = -1, gapEnd = -1;        // the dark gap after the group

        Group(Map<String, Object> m, String what) {
            group = Json.integer(Json.req(m, "group", what), what + ".group");
            maxExpect = Json.num(Json.req(m, "max_expect", what), what + ".max_expect");
            Object mn = m.get("min_expect");
            minExpect = mn instanceof Number ? ((Number) mn).doubleValue() : 0.0;
            ticks = (int) Json.optNum(m, "ticks", 0);
            leds = strings(m.get("leds"));
            blocks = strings(m.get("blocks"));
        }

        /** the one LED of this group, or null if it has several (or none) */
        public String led() { return leds.size() == 1 ? leds.get(0) : null; }
    }

    public static final class Section {
        public final Map<String, Object> raw;
        public final int index;
        public final String name, title, setup;
        public final boolean waitBefore;
        public final Camera camera;
        public final Step ref;
        public final int[] headerBits;
        public final int headerTicks, startTick;
        public final int trailerTicks;      // dark after the end sync (trailer_ticks, 128 if missing)
        public final int aimTicks;          // steady reference light before the header, for aiming (aim_ticks, 0 if missing)
        public final List<Group> groups;
        public final List<Step> steps;
        public final int totalTicks, timelineStartWaitTicks;
        public final double timelineTickHz;
        // derived
        public int setupTicks;              // the setup window ("preview") at tick 0
        public int bodyStartTick;           // first step after the start sync
        public int endSyncStartTick;        // first step of the end sync
        public int[] startSyncRises = new int[0], endSyncRises = new int[0];

        Section(Map<String, Object> m, String what) {
            raw = m;
            index = Json.integer(Json.req(m, "index", what), what + ".index");
            name = Json.str(Json.req(m, "name", what), what + ".name");
            title = Json.optStr(m, "title", name);
            setup = Json.optStr(m, "setup", "");
            waitBefore = Boolean.TRUE.equals(m.get("wait_before"));
            Map<String, Object> c = Json.obj(Json.req(m, "camera", what), what + ".camera");
            camera = new Camera(Json.str(Json.req(c, "mode", what + ".camera"), what + ".camera.mode"),
                    Json.integer(Json.req(c, "fps", what + ".camera"), what + ".camera.fps"),
                    (int) Json.optNum(c, "pwm_ms", 0), Json.optStr(c, "channel", "max"));
            ref = new Step(Json.obj(Json.req(m, "ref", what), what + ".ref"), what + ".ref");
            Map<String, Object> h = Json.obj(Json.req(m, "header", what), what + ".header");
            List<Object> bl = Json.arr(Json.req(h, "bits", what + ".header"), what + ".header.bits");
            headerBits = new int[bl.size()];
            for (int k = 0; k < bl.size(); k++) headerBits[k] = Json.integer(bl.get(k), what + ".header.bits");
            headerTicks = Json.integer(Json.req(h, "ticks", what + ".header"), what + ".header.ticks");
            startTick = (int) Json.optNum(m, "start_tick", 0);
            trailerTicks = (int) Json.optNum(m, "trailer_ticks", 128);
            aimTicks = (int) Json.optNum(m, "aim_ticks", 0);
            List<Group> gs = new ArrayList<>();
            for (Object o : Json.arr(Json.req(m, "groups", what), what + ".groups"))
                gs.add(new Group(Json.obj(o, what + ".groups[]"), what + ".groups[]"));
            groups = Collections.unmodifiableList(gs);
            Map<String, Object> tl = Json.obj(Json.req(m, "timeline", what), what + ".timeline");
            if (!"anduril-cal-sequence".equals(tl.get("format")) || Json.optNum(tl, "version", 0) != 1)
                throw new IllegalArgumentException(what + ".timeline: not an anduril-cal-sequence v1");
            totalTicks = Json.integer(Json.req(tl, "total_ticks", what + ".timeline"), what + ".timeline.total_ticks");
            timelineTickHz = Json.optNum(tl, "tick_hz_nominal", 64);
            timelineStartWaitTicks = (int) Json.optNum(tl, "start_wait_ticks", 24);
            List<Step> st = new ArrayList<>();
            List<Object> sl = Json.arr(Json.req(tl, "steps", what + ".timeline"), what + ".timeline.steps");
            for (int k = 0; k < sl.size(); k++)
                st.add(new Step(Json.obj(sl.get(k), what + ".timeline.steps[" + k + "]"), what + ".timeline.steps[" + k + "]"));
            steps = Collections.unmodifiableList(st);
        }

        public Group group(int g) {
            for (Group x : groups) if (x.group == g) return x;
            return null;
        }

        /** the step playing at this tick (null outside the timeline) */
        public Step stepAt(double tick) {
            if (tick < 0 || tick >= totalTicks) return null;
            int lo = 0, hi = steps.size() - 1;
            while (lo < hi) {
                int mid = (lo + hi + 1) >>> 1;
                if (steps.get(mid).startTick <= tick) lo = mid; else hi = mid - 1;
            }
            return steps.get(lo);
        }

        /** expected relative light of the reference */
        public double refExpect() { return ref.expect; }

        public double durationS(double tickHz) { return totalTicks / tickHz; }
    }

    private static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        if (o instanceof List) for (Object x : (List<?>) o) if (x != null) out.add(String.valueOf(x));
        return Collections.unmodifiableList(out);
    }

    // ---------------- header code ----------------

    /** CRC-4/ITU (x^4 + x + 1), init 0, MSB first, over the low nbits bits of value (tools/sequences.py crc4) */
    public static int crc4(int value, int nbits) {
        int crc = 0;
        for (int i = nbits - 1; i >= 0; i--) {
            int bit = (value >> i) & 1;
            int top = (crc >> 3) & 1;
            crc = (crc << 1) & 0xF;
            if ((top ^ bit) != 0) crc ^= 0x3;
        }
        return crc;
    }

    /** the 20 header bits, MSB first: run (3), section (5), hash8 (8), CRC-4 (4) */
    public static int[] headerBits(int run, int section, int hash8) {
        if (run < 0 || run >= 8 || section < 0 || section >= 32 || hash8 < 0 || hash8 >= 256)
            throw new IllegalArgumentException("header field out of range");
        int data = (run << 13) | (section << 8) | hash8;
        int word = (data << 4) | crc4(data, 16);
        int[] bits = new int[20];
        for (int k = 0; k < 20; k++) bits[k] = (word >> (19 - k)) & 1;
        return bits;
    }

    // ---------------- parsing ----------------

    private RunFile(Map<String, Object> m) {
        raw = m;
        if (!FORMAT.equals(m.get("format")) || Json.optNum(m, "version", 0) != 1)
            throw new IllegalArgumentException("not an anduril-cal-run v1 file");
        name = Json.str(Json.req(m, "name", "run"), "run.name");
        run = Json.integer(Json.req(m, "run", "run"), "run.run");
        button = Json.optStr(m, "button", run + "C");
        title = Json.optStr(m, "title", name);
        hash = Json.str(Json.req(m, "hash", "run"), "run.hash");
        hash8 = Json.integer(Json.req(m, "hash8", "run"), "run.hash8");
        tickHzNominal = Json.optNum(m, "tick_hz_nominal", 64);
        startWaitTicks = (int) Json.optNum(m, "start_wait_ticks", 128);
        totalTicks = (int) Json.optNum(m, "total_ticks", 0);
        Map<String, Object> p = Json.obj(Json.req(m, "protocol", "run"), "run.protocol");
        protocol = new Protocol(pi(p, "lead_dark"), pi(p, "start_on"), pi(p, "start_dark"), pi(p, "bit0_on"),
                pi(p, "bit1_on"), pi(p, "bit_dark"), pi(p, "tail_dark"), pi(p, "data_bits"), pi(p, "crc_bits"));
        List<Section> secs = new ArrayList<>();
        List<Object> sl = Json.arr(Json.req(m, "sections", "run"), "run.sections");
        for (int k = 0; k < sl.size(); k++) secs.add(new Section(Json.obj(sl.get(k), "sections[" + k + "]"), "sections[" + k + "]"));
        sections = Collections.unmodifiableList(secs);
        validate();
        for (Section s : sections) derive(s);
    }

    private static int pi(Map<String, Object> p, String k) {
        return Json.integer(Json.req(p, k, "protocol"), "protocol." + k);
    }

    public static RunFile parse(String json) {
        return new RunFile(Json.parseObject(json));
    }

    private void validate() {
        if (run < 1 || run > 7) throw new IllegalArgumentException("run number " + run + " out of range 1..7");
        if (hash8 < 0 || hash8 > 255) throw new IllegalArgumentException("hash8 out of range");
        if (hash.length() >= 2) {
            try {
                if (Integer.parseInt(hash.substring(0, 2), 16) != hash8)
                    throw new IllegalArgumentException("hash8 " + hash8 + " does not match hash " + hash);
            } catch (NumberFormatException e) {
                throw new IllegalArgumentException("hash is not hex: " + hash);
            }
        }
        if (tickHzNominal <= 0) throw new IllegalArgumentException("tick_hz_nominal");
        Protocol p = protocol;
        if (p.dataBits != 16 || p.crcBits != 4) throw new IllegalArgumentException("protocol: 16 data + 4 CRC bits expected");
        if (!(p.bit0On < p.bit1On && p.bit1On < p.startOn) || p.bit0On <= 0 || p.bitDark <= 0)
            throw new IllegalArgumentException("protocol: bit timing inconsistent");
        if (sections.isEmpty()) throw new IllegalArgumentException("no sections");
        for (int i = 0; i < sections.size(); i++) {
            Section s = sections.get(i);
            String w = "section " + i + " (" + s.name + ")";
            if (s.index != i) throw new IllegalArgumentException(w + ": index " + s.index);
            if (!("raw".equals(s.camera.mode) || "yuv".equals(s.camera.mode) || "hs".equals(s.camera.mode)))
                throw new IllegalArgumentException(w + ": camera mode " + s.camera.mode);
            if (s.camera.fps <= 0 || s.camera.pwmMs < 0) throw new IllegalArgumentException(w + ": camera fps / pwm_ms");
            if (s.headerBits.length != p.bits()) throw new IllegalArgumentException(w + ": " + s.headerBits.length + " header bits");
            int[] want = headerBits(run, i, hash8);
            int word = 0;
            for (int k = 0; k < s.headerBits.length; k++) {
                if (s.headerBits[k] != 0 && s.headerBits[k] != 1) throw new IllegalArgumentException(w + ": header bit not 0/1");
                word = (word << 1) | s.headerBits[k];
            }
            if (crc4(word >> 4, 16) != (word & 0xF)) throw new IllegalArgumentException(w + ": header CRC wrong");
            for (int k = 0; k < 20; k++)
                if (want[k] != s.headerBits[k])
                    throw new IllegalArgumentException(w + ": header bits do not encode run " + run + ", section " + i + ", hash8 " + hash8);
            if (s.headerTicks != p.headerTicks(s.headerBits))
                throw new IllegalArgumentException(w + ": header ticks " + s.headerTicks + ", expected " + p.headerTicks(s.headerBits));
            if (!(s.ref.expect > 0)) throw new IllegalArgumentException(w + ": reference without expect");
            int t = 0;
            for (int k = 0; k < s.steps.size(); k++) {
                Step st = s.steps.get(k);
                if (st.index != k || st.startTick != t) throw new IllegalArgumentException(w + ": step " + k + " index / start_tick inconsistent");
                if (st.ticks <= 0) throw new IllegalArgumentException(w + ": step " + k + " ticks");
                t += st.ticks;
            }
            if (t != s.totalTicks) throw new IllegalArgumentException(w + ": total_ticks " + s.totalTicks + " != " + t);
            for (int g = 0; g < s.groups.size(); g++)
                if (s.groups.get(g).group != g) throw new IllegalArgumentException(w + ": groups not numbered 0..n-1");
            for (Step st : s.steps)
                if (st.group >= s.groups.size()) throw new IllegalArgumentException(w + ": step group " + st.group + " without group entry");
        }
    }

    /** setup window, syncs, group extents and gaps from the timeline */
    private static void derive(Section s) {
        String w = "section " + s.index + " (" + s.name + ")";
        int k = 0;
        List<Step> st = s.steps;
        while (k < st.size() && "preview".equals(st.get(k).block)) k++;
        if (k == 0) throw new IllegalArgumentException(w + ": no setup window (block preview) at tick 0");
        s.setupTicks = st.get(k).startTick;
        List<Integer> rises = new ArrayList<>();
        while (k < st.size() && "sync-start".equals(st.get(k).block)) {
            if (st.get(k).lit()) rises.add(st.get(k).startTick);
            k++;
        }
        s.startSyncRises = ints(rises);
        if (k >= st.size()) throw new IllegalArgumentException(w + ": no body after the start sync");
        s.bodyStartTick = st.get(k).startTick;
        int bodyStart = k;
        int e = st.size();
        while (e > bodyStart && "sync-end".equals(st.get(e - 1).block)) e--;
        if (e == st.size()) throw new IllegalArgumentException(w + ": no end sync");
        s.endSyncStartTick = st.get(e).startTick;
        rises.clear();
        for (int j = e; j < st.size(); j++) if (st.get(j).lit()) rises.add(st.get(j).startTick);
        s.endSyncRises = ints(rises);
        if (s.startSyncRises.length == 0 || s.endSyncRises.length == 0) throw new IllegalArgumentException(w + ": sync without flashes");
        // groups: extents and the gap after each
        for (int j = bodyStart; j < e; j++) {
            Step x = st.get(j);
            if (x.group < 0) continue;
            Group g = s.groups.get(x.group);
            if ("gap".equals(x.tag)) {
                if (g.gapStart < 0) g.gapStart = x.startTick;
                g.gapEnd = x.endTick();
            } else {
                if (g.firstTick < 0) g.firstTick = x.startTick;
                g.endTick = x.endTick();
            }
        }
        int prevEnd = s.bodyStartTick;
        for (Group g : s.groups) {
            if (g.firstTick < 0) throw new IllegalArgumentException(w + ": group " + g.group + " has no steps");
            if (g.gapStart < 0) throw new IllegalArgumentException(w + ": no gap after group " + g.group);
            if (g.firstTick < prevEnd) throw new IllegalArgumentException(w + ": groups overlap");
            prevEnd = g.gapEnd;
        }
    }

    private static int[] ints(List<Integer> l) {
        int[] a = new int[l.size()];
        for (int k = 0; k < a.length; k++) a[k] = l.get(k);
        return a;
    }

    /** decoded header fields from 20 bits (MSB first); null if the CRC is wrong */
    public static int[] decodeHeader(int[] bits) {
        if (bits.length != 20) return null;
        int word = 0;
        for (int b : bits) word = (word << 1) | (b & 1);
        int data = word >> 4;
        if (crc4(data, 16) != (word & 0xF)) return null;
        return new int[]{(data >> 13) & 7, (data >> 8) & 31, data & 0xFF};
    }
}
