# anduril-cal Android app

The measurement app: films the light with the phone camera while the calibration firmware plays a
run, and saves one recording per section for the analysis. Plain Java, Camera2, no libraries, built
without Gradle.

Requirements: an Android phone (Android 10 or newer) whose rear camera offers **RAW** capture with
manual exposure and a **constrained high-speed** (240 fps) mode. Tested on a Pixel 10 Pro XL. The
**Camera test** screen tells you whether your phone can do it.

## Build and install

Needs the Android SDK (a platform, build-tools and platform-tools; `ANDROID_HOME`, default
`/opt/android-sdk`) and JDK 17 (`JAVA_HOME_17`, default `/usr/lib/jvm/java-17-openjdk`).

```bash
native/build.sh              # -> native/build/anduril-cal.apk (signed with your debug key)
native/build.sh --install    # build, then install over adb (USB debugging on)
```

The build bundles the run files from `runs/` (written by `firmware/build.sh`), so build the app
after the firmware when a run changes. Package name: `anducal.recorder`.

The run logic (`src/anducal/core/`, no Android code) has PC tests with a simulated light and
camera: `native/test/run-tests.sh`.

## Using it

The home screen lists the runs. Each card shows the button that starts it on the light, the
duration, and what you will have to do.

1. Set up light, white card and phone as the run's first section says (see
   [docs/MEASURING.md](../docs/MEASURING.md)). Dark room.
2. Tap the run. The app starts the camera and listens.
3. Press the button shown on the card on the light: `1C` app self test, `2C` aux LEDs, `3C` aux
   white, `4C` main LED.
4. The light first stays on steadily for 5 s: aim the camera so the light spot fills the square
   in the middle of the preview. Then keep everything still.
5. From here on the app follows the light by itself, also from one section to the next. Only
   when the physical setup has to change (in the main LED run: a sheet of paper on the head for the
   dim part), the light's red aux LED blinks and the app vibrates and shows what to change: change
   it, then click the light once (`1C`). The light waits up to 10 min.
6. "Done" when all sections are recorded. To end a run early, go back and confirm; what was
   recorded so far is saved.

Clicking the light at any other time stops the run (that is its safety stop).

### How light and app talk

One way only: the light plays a short pulse code (a header) before each section: run number,
section number and a hash of the run file. The app decodes it from the camera, checks that light
and run file match ("Firmware and app do not match" means you need the run files of the firmware
on the light), and then knows the exact timeline of the section. Details in
[docs/RUNS.md](../docs/RUNS.md).

### Camera modes

- **Listen** (between sections): YUV at 30 fps with auto exposure, to find the header.
- **RAW** (30 or 60 fps, set per section): sensor data, linear, with exposure time and ISO set
  by the app (see below). Values are saved per ms of exposure at ISO 100, so different settings
  can be compared. (YUV with a linear tone curve is the fallback if RAW is not possible at that
  frame rate.)
- **High speed** (240 fps): a video, with auto exposure set up on the reference light and then
  locked. The video is decoded on the phone frame by frame after the section, so every frame is
  measured.

### When the app sets the exposure

A section's steps are split into exposure groups (steps of similar brightness), separated by 1 s
dark gaps. In RAW mode:

1. **Start of every section**, in the setup window: the light shows the section's reference (its
   brightest step) steadily; the app meters it and chooses exposure time and ISO for the first
   group (the brightest step at about half the sensor range; longer exposure is preferred over
   higher ISO).
2. **In every dark gap** between groups it switches to the next group's setting, planned from the
   expected brightness of that group and corrected with what it has measured from that LED so far.
3. **At once when frames clip** inside a group, it reduces the exposure.
4. **At group boundaries** overlap and anchor steps (the same light setting in both groups) let the
   analysis check that dividing by exposure × ISO gives consistent values.

None of this needs a click. Only physical setup changes (the paper on the head) need `1C`.

### Run files

Bundled with the app from `runs/`. A file with the same run name in the app folder overrides the
bundled one, so you can try a new run without rebuilding the app:

```bash
adb push runs/<name>.json /sdcard/Android/data/anducal.recorder/files/runs/
```

or use **Import run** on the home screen (the system file picker).

### Results

One folder per run, `<run name>_<yyyy-mm-ddTHH-MM-SS>/`, in two places:

- `Download/anduril-cal/` on the phone (visible in the Files app; share it to your computer);
- the app folder, for adb:
  `adb pull /sdcard/Android/data/anducal.recorder/files/results`

It holds `run.json`, one `<index>-<name>.json` per section (`.mp4` too for high-speed sections) and
some diagnostics (`listen-<n>.json`, `trace.json`). Analyse it on the computer:

```bash
cd analysis && uv run run.py <folder> --out ../results/
```

### Other screens

- **Camera test**: checks the camera layer without the light, in all modes (listen, RAW 60 fps
  with two manual exposures, YUV, 240 fps video with decoding) and lists what passed. Run it first
  on a new phone.
- **Free recording · 240 fps**: films the light while you use it by hand with its normal
  firmware (up to 60 s, every frame), e.g. to look at ramp steps. Set the light to its brightest
  level, wait 2 s, tap **Lock exposure**, then record and ramp. Saved as `free_<time>/free.json`
  and `free.mp4`.
- **Settings**: size of the measuring square, camera info (what the phone's cameras offer),
  run file locations.

## Source layout

```
src/anducal/core/       run logic without Android: RunController (state machine of a run),
                        HeaderDecoder (pulse code), ExposurePlanner, run file parsing
src/anducal/recorder/   Android: MainActivity (screens), RunScreen, FreeScreen, CameraTest,
                        CameraController (Camera2 modes), VideoDecoder, RunFiles, ResultStorage
test/                   PC tests of the core with a simulated light and camera
build.sh                aapt2, javac, d8, zipalign, apksigner
```
