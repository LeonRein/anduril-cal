// Run files: bundled ones (assets/runs/*.json, copied from runs/ by build.sh), overridden by files
// with the same run name in <external files>/runs/ (adb push target:
// /sdcard/Android/data/anducal.recorder/files/runs/) or imported with the system file picker.
// Parsed with org.json only for the picker list; the run logic gets the raw JSON text.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.content.Context;
import android.net.Uri;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

final class RunFiles {

    static final class Section {
        int index;
        String name, title, setup, mode, channel;
        int fps, pwmMs;
        boolean waitBefore;
        int aimTicks, headerTicks, timelineTicks, trailerTicks;   // what the light plays, without the WAIT

        int ticks() { return aimTicks + headerTicks + timelineTicks + trailerTicks; }
    }

    static final class Run {
        String name, title, button, hash, source, file;
        int run;
        double tickHz = 64;
        int startWaitTicks;
        List<Section> sections = new ArrayList<>();
        String json;
    }

    static File userDir(Context c) {
        File d = c.getExternalFilesDir("runs");
        if (d == null) d = new File(c.getFilesDir(), "runs");
        //noinspection ResultOfMethodCallIgnored
        d.mkdirs();
        return d;
    }

    static String read(InputStream is) throws IOException {
        ByteArrayOutputStream bo = new ByteArrayOutputStream();
        ResultStorage.pipe(is, bo);
        return new String(bo.toByteArray(), StandardCharsets.UTF_8);
    }

    static Run parse(String json, String source, String file) throws JSONException {
        JSONObject o = new JSONObject(json);
        if (!"anduril-cal-run".equals(o.optString("format")))
            throw new JSONException("not a run file (format \"" + o.optString("format") + "\")");
        Run r = new Run();
        r.name = o.getString("name");
        r.title = o.optString("title", r.name);
        r.button = o.optString("button", "");
        r.hash = o.optString("hash", "");
        r.run = o.optInt("run", 0);
        r.tickHz = o.optDouble("tick_hz_nominal", 64);
        r.startWaitTicks = o.optInt("start_wait_ticks", 0);
        r.source = source;
        r.file = file;
        r.json = json;
        JSONArray ss = o.getJSONArray("sections");
        for (int i = 0; i < ss.length(); i++) {
            JSONObject so = ss.getJSONObject(i);
            Section s = new Section();
            s.index = so.optInt("index", i);
            s.name = so.optString("name", "section " + i);
            s.title = so.optString("title", s.name);
            s.setup = so.optString("setup", "");
            s.waitBefore = so.optBoolean("wait_before", false);
            JSONObject cam = so.optJSONObject("camera");
            if (cam != null) {
                s.mode = cam.optString("mode", "raw");
                s.fps = cam.optInt("fps", 30);
                s.pwmMs = cam.optInt("pwm_ms", 0);
                s.channel = cam.optString("channel", "max");
            } else {
                s.mode = "raw"; s.fps = 30; s.channel = "max";
            }
            JSONObject hd = so.optJSONObject("header");
            s.headerTicks = hd == null ? 0 : hd.optInt("ticks", 0);
            JSONObject tl = so.optJSONObject("timeline");
            s.timelineTicks = tl == null ? 0 : tl.optInt("total_ticks", 0);
            s.trailerTicks = so.optInt("trailer_ticks", 128);
            s.aimTicks = so.optInt("aim_ticks", 0);
            r.sections.add(s);
        }
        return r;
    }

    /** all runs, user files overriding bundled ones of the same name, by run number; problems go to `errors` */
    static List<Run> load(Context c, List<String> errors) {
        Map<String, Run> byName = new LinkedHashMap<>();
        try {
            String[] names = c.getAssets().list("runs");
            if (names != null) for (String n : names) {
                if (!n.endsWith(".json") || n.equals("index.json")) continue;
                try (InputStream is = c.getAssets().open("runs/" + n)) {
                    Run r = parse(read(is), "bundled", n);
                    byName.put(r.name, r);
                } catch (Exception e) {
                    errors.add("bundled " + n + ": " + e.getMessage());
                }
            }
        } catch (IOException e) {
            errors.add("assets: " + e.getMessage());
        }
        File[] fs = userDir(c).listFiles((d, n) -> n.endsWith(".json") && !n.equals("index.json"));
        if (fs != null) for (File f : fs) {
            try (InputStream is = new FileInputStream(f)) {
                Run r = parse(read(is), "on the phone", f.getName());
                byName.put(r.name, r);
            } catch (Exception e) {
                errors.add(f.getName() + ": " + e.getMessage());
            }
        }
        List<Run> out = new ArrayList<>(byName.values());
        Collections.sort(out, (a, b) -> a.run != b.run ? Integer.compare(a.run, b.run) : a.name.compareTo(b.name));
        return out;
    }

    /** copy a picked file into the user folder (after checking it); returns the run */
    static Run importFrom(Context c, Uri uri) throws IOException, JSONException {
        String json;
        try (InputStream is = c.getContentResolver().openInputStream(uri)) {
            if (is == null) throw new IOException("cannot open " + uri);
            json = read(is);
        }
        Run r = parse(json, "on the phone", null);
        File f = new File(userDir(c), r.name.replaceAll("[^A-Za-z0-9._-]", "_") + ".json");
        try (OutputStream os = new FileOutputStream(f)) {
            os.write(json.getBytes(StandardCharsets.UTF_8));
        }
        r.file = f.getName();
        return r;
    }
}
