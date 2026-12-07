// Test helpers: checks, a RunUi that plays the user, a directory Storage, a full simulated run.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.test;

import anducal.core.RunController;
import anducal.core.RunFile;
import anducal.core.RunUi;
import anducal.core.Storage;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Random;

public final class Sim {
    private Sim() {}

    // ---------------- checks ----------------

    static int checks, failures;

    static void check(boolean ok, String what) {
        checks++;
        if (!ok) {
            failures++;
            System.out.println("  FAIL: " + what);
        }
    }

    static void info(String s) { System.out.println("  " + s); }

    static RunFile load(String name) throws IOException {
        Path p = Paths.get(System.getProperty("runs", "runs"), name + ".json");
        return RunFile.parse(new String(Files.readAllBytes(p), StandardCharsets.UTF_8));
    }

    // ---------------- the user ----------------

    static final class User implements RunUi {
        final SimCamera cam;
        final SimLight light;
        final Random rnd;
        boolean finished, ok;
        String summary;
        final List<String> log = new ArrayList<>();
        int startPrompts, clickPrompts;
        boolean verbose;

        User(SimCamera cam, SimLight light, long seed) {
            this.cam = cam;
            this.light = light;
            rnd = new Random(seed * 0x9E3779B97F4A7C15L + 77);
        }

        @Override public void status(String headline, String detail) {
            log.add(String.format("%.2f status %s | %s", cam.now, headline, detail));
            if (verbose) System.out.println(log.get(log.size() - 1));
            String d = (headline + " " + detail).toLowerCase();
            if (d.contains("press " + light.run.button.toLowerCase())) {
                startPrompts++;
                light.startRun(cam.now + 2 + 2 * rnd.nextDouble());
            } else if (d.contains("click the light once")) {
                clickPrompts++;
                light.requestClick(cam.now, 1.5 + 3 * rnd.nextDouble());
            }
        }

        @Override public void progress(int section, String name, String phase, double fraction) {}

        @Override public void note(String text) {
            log.add(String.format("%.2f note %s", cam.now, text));
            if (verbose) System.out.println(log.get(log.size() - 1));
        }

        @Override public void finished(boolean ok, String summary) {
            finished = true;
            this.ok = ok;
            this.summary = summary;
            log.add(String.format("%.2f finished %s %s", cam.now, ok, summary));
        }
    }

    // ---------------- storage ----------------

    static final class DirStorage implements Storage {
        final File base;
        File dir;

        DirStorage(File base) { this.base = base; }

        @Override public String newFolder(String name) throws IOException {
            dir = new File(base, name);
            if (!dir.mkdirs() && !dir.isDirectory()) throw new IOException("mkdir " + dir);
            return name;
        }

        @Override public Writer text(String fileName) throws IOException {
            return new OutputStreamWriter(new FileOutputStream(new File(dir, fileName)), StandardCharsets.UTF_8);
        }

        @Override public void keepVideo(String videoFile, String fileName) throws IOException {
            Files.write(new File(dir, fileName).toPath(), ("simulated video " + videoFile + "\n").getBytes(StandardCharsets.UTF_8));
        }
    }

    // ---------------- a whole run ----------------

    static final class Run {
        final RunFile run;
        final SimLight light;
        final SimCamera cam;
        final User user;
        final DirStorage store;
        final RunController ctl;
        double minPeak = 0.3, maxPeak = 0.7;      // where each group's brightest step must land
        double hsMinLevel = 178;                  // hs: the reference at the AE lock

        Run(RunFile run, long seed, File base) {
            this.run = run;
            light = new SimLight(run, seed);
            cam = new SimCamera(light, seed + 1);
            user = new User(cam, light, seed + 2);
            store = new DirStorage(base);
            ctl = new RunController(run, cam, user, store, "test", "sim");
            cam.setEvents(ctl);
        }

        /** run until the controller finishes (or maxS of simulated time) */
        void go(double maxS) {
            ctl.start();
            while (!user.finished && cam.now < maxS) {
                if (!cam.step()) break;
            }
        }
    }
}
