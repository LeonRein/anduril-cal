// What the user has to do on the light during a run, from the run file: start the run with its
// button (first section), then 1C before every section that waits (wait_before), with its setup.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import java.util.ArrayList;
import java.util.List;

final class RunActions {

    static final class Action {
        final String button;        // "3C", "1C"
        final String label;         // short: "Start", a section title
        final String setup;         // what to set up before pressing
        final boolean setupChanges; // the setup differs from the section before
        final int section;

        Action(String button, String label, String setup, boolean setupChanges, int section) {
            this.button = button;
            this.label = label;
            this.setup = setup;
            this.setupChanges = setupChanges;
            this.section = section;
        }
    }

    static List<Action> of(RunFiles.Run r) {
        List<Action> out = new ArrayList<>();
        if (r.sections.isEmpty()) return out;
        out.add(new Action(r.button.isEmpty() ? "?" : r.button, "Start", r.sections.get(0).setup, true, 0));
        for (int i = 1; i < r.sections.size(); i++) {
            RunFiles.Section s = r.sections.get(i);
            if (!s.waitBefore) continue;
            boolean changes = !s.setup.equals(r.sections.get(i - 1).setup);
            out.add(new Action("1C", changes ? s.title : "Continue", s.setup, changes, i));
        }
        return out;
    }

    /** "about 10 min" */
    static String duration(RunFiles.Run r) {
        long t = r.startWaitTicks;
        for (RunFiles.Section s : r.sections) t += s.ticks();
        double sec = t / (r.tickHz > 0 ? r.tickHz : 64);
        if (sec < 90) return "about " + Math.round(sec / 10.0) * 10 + " s";
        return "about " + Math.round(sec / 60) + " min";
    }
}
