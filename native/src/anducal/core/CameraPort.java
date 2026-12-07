// The camera as the run logic sees it. Implemented by the Android layer
// (anducal.recorder.CameraController) and by the PC test harness (a simulated camera).
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.core;

public interface CameraPort {

    /** what the camera should do; switching takes some time, then Events.onModeReady() */
    final class Mode {
        public static final String LISTEN = "listen";   // YUV, ~30 fps, auto exposure (headers, "light on?")
        public static final String RAW = "raw";         // RAW sensor data, manual exposure and ISO
        public static final String YUV = "yuv";         // YUV with a linear tone curve, manual exposure
        public static final String HS = "hs";           // constrained high speed (120/240 fps), AE lock, video

        public final String kind;
        public final int fps;
        public final int pwmMs;          // > 0: exposure must be a multiple of this (aux PWM)

        public Mode(String kind, int fps, int pwmMs) { this.kind = kind; this.fps = fps; this.pwmMs = pwmMs; }

        @Override public String toString() { return kind + " " + fps + " fps" + (pwmMs > 0 ? " pwm " + pwmMs + " ms" : ""); }
    }

    /** one frame: mean of the ROI */
    final class Frame {
        public long tNs;                 // sensor timestamp
        public long frame;               // frame counter (gaps = dropped frames)
        public double r, g, b;           // raw: black corrected sensor mean / (exposure ms x ISO / 100);
                                         // other modes: camera values 0..255
        public double sat;               // fraction of ROI pixels near clipping
        public double peak;              // raw: brightest channel mean as a fraction of the sensor range
                                         // (before the exposure division); other modes: max(r,g,b)/255
        public long exposureNs;          // actual exposure of this frame (0 if unknown)
        public int iso;                  // actual ISO (0 if unknown)
        public boolean linear;           // r, g, b are linear (raw)
    }

    interface Events {
        void onModeReady(Mode mode, String info);
        void onFrame(Frame f);
        /** hs: the decoded video of the last recording (every frame), in order; then done == true */
        void onVideoFrames(java.util.List<Frame> frames, boolean done, String videoFile);
        void onCameraError(String message);
    }

    void setEvents(Events e);

    /** switch to a mode (asynchronous; Events.onModeReady when frames of the new mode arrive) */
    void configure(Mode mode);

    /** raw / yuv: manual exposure; takes effect a few frames later (frames report the actual values) */
    void setManualExposure(long exposureNs, int iso);

    /** listen / hs: auto exposure compensation (steps of the camera's AE step) and lock */
    void setAutoExposure(int compensationSteps, boolean lock);

    /** camera facts for planning: exposure range (ns), ISO range, AE compensation step (EV) */
    long minExposureNs();
    long maxExposureNs(int fps);
    int minIso();
    int maxIso();
    double aeStepEv();

    /** auto exposure compensation range of the camera, in steps of aeStepEv() */
    default int minAeCompensationSteps() { return (int) Math.round(-2 / aeStepEv()); }
    default int maxAeCompensationSteps() { return (int) Math.round(2 / aeStepEv()); }

    /** static camera facts for the analysis (raw colour: forward / colour / calibration matrices,
     *  reference illuminants, black / white level, CFA, sensor size ...), as JSON-able values;
     *  null if none. Written into every section recording ("cameraFacts") and run.json. */
    default java.util.Map<String, Object> cameraFacts() { return null; }

    /** hs: start / stop the video of the current section; after stop the app decodes it
     *  and delivers the frames with Events.onVideoFrames */
    void startVideo(String name);
    void stopVideo();

    void close();
}
