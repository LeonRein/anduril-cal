// Where the run logic writes its files (Android: Download/anduril-cal/<folder>/; PC tests: a directory).
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

import java.io.IOException;
import java.io.Writer;

public interface Storage {
    /** start a new result folder; returns its name */
    String newFolder(String name) throws IOException;
    /** a text file in the current folder */
    Writer text(String fileName) throws IOException;
    /** move a finished video (from CameraPort) into the current folder under this name */
    void keepVideo(String videoFile, String fileName) throws IOException;
}
