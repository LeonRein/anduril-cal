// What the run logic tells the user interface. All calls come on the run logic's thread.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

public interface RunUi {
    /** big status line (what is happening / what to do) and a detail line */
    void status(String headline, String detail);
    /** progress: section index (or -1), its name, phase ("wait", "header", "setup", "measure", "save", "done") and 0..1 */
    void progress(int section, String name, String phase, double fraction);
    /** a note for the log (warnings, decisions) */
    void note(String text);
    /** the run ended (ok = all sections recorded) */
    void finished(boolean ok, String summary);
}
