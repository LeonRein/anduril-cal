// Progress of the whole run from the run file's durations (header + timeline + trailer per section,
// at the nominal tick rate; WAIT time not counted), driven by RunUi.progress() phases and the
// wall time since the last update. UI thread only.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.os.SystemClock;

final class RunProgress {
    private final RunFiles.Run run;
    private final double hz;
    final long totalTicks;

    int section = -1;               // current section (-1: none yet)
    String phase = "";
    private double frac;            // fraction of the section's timeline (setup / measure)
    private long atMs;              // when the last update came
    private boolean finished;
    private final boolean[] complete;

    RunProgress(RunFiles.Run r) {
        run = r;
        hz = r.tickHz > 0 ? r.tickHz : 64;
        long t = r.startWaitTicks;
        for (RunFiles.Section s : r.sections) t += s.ticks();
        totalTicks = Math.max(1, t);
        complete = new boolean[r.sections.size()];
    }

    void update(int sec, String ph, double fraction) {
        long now = SystemClock.elapsedRealtime();
        if ("done".equals(ph) && sec < 0) {
            finished = true;
            for (int i = 0; i < complete.length; i++) complete[i] = true;
            return;
        }
        if (sec < 0 || sec >= complete.length) return;
        for (int i = 0; i < sec; i++) complete[i] = true;
        if ("done".equals(ph) || ("save".equals(ph) && fraction >= 1)) complete[sec] = true;
        if (sec != section || !ph.equals(phase)) atMs = now;
        else if (fraction != frac) atMs = now;
        section = sec;
        phase = ph;
        frac = fraction;
    }

    private double frozen = -1;     // stopped: ticks of the current section at that moment

    /** the run ended: complete (all sections count) or stopped (progress stays where it was) */
    void finish(boolean ok) {
        if (ok) {
            finished = true;
            phase = "done";
            for (int i = 0; i < complete.length; i++) complete[i] = true;
        } else if (section >= 0 && frozen < 0) {
            frozen = sectionTicks(section);
            phase = "stopped";
        }
    }

    /** ticks played of section i */
    double sectionTicks(int i) {
        RunFiles.Section s = run.sections.get(i);
        if (complete[i] || finished && i <= section) return s.ticks();
        if (i != section) return 0;
        if (frozen >= 0) return frozen;
        double dt = (SystemClock.elapsedRealtime() - atMs) / 1000.0;
        switch (phase) {
            case "setup":
            case "measure": {
                // updates come about every 0.5 s: run on with the clock in between, but not further
                double t = s.aimTicks + s.headerTicks + frac * s.timelineTicks + Math.min(dt, 0.6) * hz;
                return Math.min(t, s.aimTicks + s.headerTicks + s.timelineTicks);
            }
            case "save":
                return s.aimTicks + s.headerTicks + s.timelineTicks + Math.min(dt * hz, s.trailerTicks);
            default:        // wait, header (listening): the section has not started yet
                return 0;
        }
    }

    double sectionFraction(int i) {
        int d = run.sections.get(i).ticks();
        return d <= 0 ? 0 : sectionTicks(i) / d;
    }

    double elapsedTicks() {
        double t = 0;
        boolean started = finished;
        for (int i = 0; i < complete.length; i++) {
            double st = sectionTicks(i);
            if (st > 0) started = true;
            t += st;
        }
        if (started) t += run.startWaitTicks;
        return Math.min(t, totalTicks);
    }

    double fraction() { return elapsedTicks() / totalTicks; }

    double remainingSeconds() { return (totalTicks - elapsedTicks()) / hz; }

    double totalSeconds() { return totalTicks / hz; }

    /** sections after the current one that wait for 1C first */
    int waitsAhead() {
        int n = 0;
        for (int i = Math.max(0, section + 1); i < run.sections.size(); i++) if (run.sections.get(i).waitBefore) n++;
        if (section >= 0 && ("wait".equals(phase) || "header".equals(phase)) && run.sections.get(section).waitBefore
                && !complete[section]) n++;
        return n;
    }

    boolean listening() { return !finished && frozen < 0 && ("".equals(phase) || "wait".equals(phase) || "header".equals(phase)); }

    static String clock(double s) {
        long t = Math.max(0, Math.round(s));
        return t >= 3600 ? String.format(java.util.Locale.ROOT, "%d:%02d:%02d", t / 3600, t / 60 % 60, t % 60)
            : String.format(java.util.Locale.ROOT, "%d:%02d", t / 60, t % 60);
    }
}
