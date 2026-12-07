// The camera for the run logic (anducal.core.CameraPort), on its own camera thread.
// SPDX-License-Identifier: GPL-3.0-or-later
//
// Modes (one capture session each; a mode switch closes the old session and creates a new one):
//   listen  YUV ImageReader (~640x480, 30 fps), auto exposure / white balance / focus;
//           ROI means of Y, U, V -> approximate r, g, b (0..255)
//   raw     RAW10 (else RAW_SENSOR / RAW12) ImageReader at the smallest size that allows the fps,
//           plus a small preview stream; manual exposure / ISO / frame duration, 3A off, focus
//           fixed at the distance listen-mode AF found. Per frame: Bayer channel means of the ROI
//           minus the black level, divided by (exposure ms x ISO / 100)
//   yuv     fallback when raw is not possible at the fps: YUV with manual exposure and a linear
//           tone curve, ROI means 0..255
//   hs      constrained high-speed session (120 / 240 fps): preview SurfaceTexture (GL ROI read-back,
//           live values, lossy) + the persistent encoder surface; auto exposure with compensation
//           and lock; startVideo / stopVideo record an MP4 which is then decoded frame by frame
//
// Threads: "camera" (camera callbacks, all session state), "camera-img" (ImageReader callbacks),
// two "roi" workers (ROI math), "gl" (FrameProcessor), "decode" (VideoDecoder). Events are called
// from these threads; the host marshals them to the run logic's thread.
package anducal.recorder;

import android.content.Context;
import android.graphics.ImageFormat;
import android.graphics.SurfaceTexture;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraConstrainedHighSpeedCaptureSession;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CameraMetadata;
import android.hardware.camera2.CaptureFailure;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.TotalCaptureResult;
import android.hardware.camera2.params.BlackLevelPattern;
import android.graphics.Rect;
import android.hardware.camera2.params.ColorSpaceTransform;
import android.hardware.camera2.params.MeteringRectangle;
import android.hardware.camera2.params.OutputConfiguration;
import android.hardware.camera2.params.RggbChannelVector;
import android.hardware.camera2.params.SessionConfiguration;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.hardware.camera2.params.TonemapCurve;
import android.media.Image;
import android.media.ImageReader;
import android.media.MediaCodec;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;
import android.util.Range;
import android.util.Rational;
import android.util.Size;
import android.view.Surface;

import java.io.File;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.TreeMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

import anducal.core.CameraPort;

public final class CameraController implements CameraPort {
    static final String TAG = "anducal.cam";
    private static final String VIDEO_TAG = "video";
    private static final String LISTEN = Mode.LISTEN, RAW = Mode.RAW, YUV = Mode.YUV, HS = Mode.HS;

    /** what the camera does right now (for the UI and the camera test) */
    public static final class Stats {
        public String kind = "", info = "", format = "";
        public int fps, width, height, previewW, previewH;
        public boolean ready, recording, decoding;
        public double fpsMeasured, procMs;
        public double previewFps;          // hs: frames that reached the live preview (lossy)
        public long frames, drops;
        public long exposureNs;
        public int iso;
        public double black = Double.NaN, white = Double.NaN;
        public double rawMax;              // raw: brightest pixel in the ROI (DN)
        public double r, g, b, sat, peak;  // last frame
        public boolean linear;
        public float focusDistance = -1;
        public String error;
    }

    private final Context ctx;
    private final CameraManager cm;
    final String camId, hsId;
    final CameraCharacteristics ch, hsCh;
    private final HandlerThread camThread = new HandlerThread("camera");
    private final Handler cam;
    private final HandlerThread imgThread = new HandlerThread("camera-img");
    private final Handler imgH;
    private final ExecutorService workers;
    final FrameProcessor proc = new FrameProcessor();

    private volatile Events events;
    private volatile float roiFrac = 0.4f;
    private final Stats st = new Stats();

    // ---- camera-thread state ----
    private CameraDevice dev;
    private String devId;
    private boolean opening, closed;
    private Sess s;                     // current session
    private Mode want;
    private int gen;
    private long manExp = 4_000_000L;
    private int manIso = 100;
    private int aeComp;
    private boolean aeLock;
    private volatile float afDistance = -1;
    private volatile RggbChannelVector awbGains;
    private volatile ColorSpaceTransform awbCct;
    private volatile long lastExp;
    private volatile int lastIso;

    // video (hs)
    private Surface encSurface;
    private Size encSize;
    private MediaRecorder rec;
    private File recFile;
    private boolean recording, stopping;
    private final List<long[]> recResults = new ArrayList<>();   // sensor ts, exposure ns, iso
    private Runnable stopTimeout;
    private VideoDecoder decoder;

    public CameraController(Context c) throws CameraAccessException {
        ctx = c.getApplicationContext();
        cm = (CameraManager) ctx.getSystemService(Context.CAMERA_SERVICE);
        String raw = null, hs = null, any = null;
        for (String id : cm.getCameraIdList()) {
            CameraCharacteristics cc = cm.getCameraCharacteristics(id);
            Integer facing = cc.get(CameraCharacteristics.LENS_FACING);
            if (facing == null || facing != CameraMetadata.LENS_FACING_BACK) continue;
            if (any == null) any = id;
            if (raw == null && CameraInfo.hasCap(cc, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_RAW)
                    && CameraInfo.hasCap(cc, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR)) raw = id;
            if (hs == null && CameraInfo.hasCap(cc, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_CONSTRAINED_HIGH_SPEED_VIDEO))
                hs = id;
        }
        if (any == null) throw new CameraAccessException(CameraAccessException.CAMERA_ERROR, "no back camera");
        camId = raw != null ? raw : any;
        hsId = hs != null ? hs : camId;
        ch = cm.getCameraCharacteristics(camId);
        hsCh = cm.getCameraCharacteristics(hsId);
        camThread.start();
        cam = new Handler(camThread.getLooper());
        imgThread.start();
        imgH = new Handler(imgThread.getLooper());
        final AtomicInteger n = new AtomicInteger();
        workers = Executors.newFixedThreadPool(2, r -> {
            Thread t = new Thread(r, "roi-" + n.getAndIncrement());
            t.setPriority(Thread.MAX_PRIORITY - 1);
            return t;
        });
        proc.start();
        Log.i(TAG, "raw/manual camera " + camId + ", high-speed camera " + hsId);
    }

    // ================= CameraPort =================

    @Override public void setEvents(Events e) { events = e; }

    @Override
    public void configure(Mode mode) {
        cam.post(() -> {
            if (closed) return;
            // a new mode starts with free auto exposure: a lock and compensation set for the
            // 240 fps section must not carry over into listening (seen on the phone: the listen
            // session stayed locked at 0.1 ms, every frame looked "on", no header was found)
            if (!sameMode(want, mode)) { aeLock = false; aeComp = 0; }
            want = mode;
            if (recording) finishStop(true);
            Sess cur = s;
            if (cur != null && cur.session != null && sameMode(cur.mode, mode) && !cur.failed) {
                cur.mode = mode;
                cur.ready = false;          // onModeReady with the next frame
                return;
            }
            String id = HS.equals(mode.kind) ? hsId : camId;
            if (dev != null && id.equals(devId)) createSession();
            else openDevice(id);
        });
    }

    @Override
    public void setManualExposure(long exposureNs, int iso) {
        cam.post(() -> {
            manExp = exposureNs;
            manIso = iso;
            if (s != null && (RAW.equals(s.kind) || YUV.equals(s.kind))) repeat();
        });
    }

    @Override
    public void setAutoExposure(int compensationSteps, boolean lock) {
        cam.post(() -> {
            boolean wasLocked = aeLock;
            Range<Integer> r = chFor(s).get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE);
            aeComp = r == null ? 0 : Math.max(r.getLower(), Math.min(r.getUpper(), compensationSteps));
            aeLock = lock;
            if (s != null && (LISTEN.equals(s.kind) || HS.equals(s.kind))) {
                if (HS.equals(s.kind) && lock != wasLocked) afTrigger(lock);
                repeat();
            }
        });
    }

    @Override public long minExposureNs() {
        Range<Long> r = ch.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE);
        return r == null ? 100_000L : r.getLower();
    }

    @Override public long maxExposureNs(int fps) {
        Range<Long> r = ch.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE);
        long frame = 1_000_000_000L / Math.max(1, fps);
        return r == null ? frame : Math.min(r.getUpper(), frame);
    }

    @Override public int minIso() {
        Range<Integer> r = ch.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE);
        return r == null ? 100 : r.getLower();
    }

    @Override public int maxIso() {
        Range<Integer> r = ch.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE);
        return r == null ? 800 : r.getUpper();
    }

    @Override public int minAeCompensationSteps() {
        Range<Integer> r = hsCh.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE);
        return r == null ? 0 : r.getLower();
    }

    @Override public int maxAeCompensationSteps() {
        Range<Integer> r = hsCh.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE);
        return r == null ? 0 : r.getUpper();
    }

    @Override public double aeStepEv() {
        Rational r = ch.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_STEP);
        return r == null ? 1.0 / 3 : r.doubleValue();
    }

    @Override
    public void startVideo(String name) {
        cam.post(() -> startRecording(name));
    }

    @Override
    public void stopVideo() {
        cam.post(this::requestStop);
    }

    @Override
    public void close() {
        cam.post(() -> {
            closed = true;
            if (recording) finishStop(true);
            if (decoder != null) decoder.cancel();
            closeSession();
            if (dev != null) { dev.close(); dev = null; }
            if (encSurface != null) { encSurface.release(); encSurface = null; }
            proc.release();
            workers.shutdown();
            imgThread.quitSafely();
            camThread.quitSafely();
        });
    }

    // ================= for the UI =================

    public void setRoiFraction(float f) {
        roiFrac = Math.max(0.05f, Math.min(0.95f, f));
        proc.roiFrac = roiFrac;
    }

    public float roiFraction() { return roiFrac; }

    public void setPreviewSurface(Surface surface, int w, int h) { proc.setPreviewSurface(surface, w, h); }

    /** preview frame size as shown (upright) */
    public int[] previewShownSize() {
        int w = proc.bufW, h = proc.bufH;
        return proc.matrixRotates ? new int[] { h, w } : new int[] { w, h };
    }

    public Stats stats() {
        Stats c = new Stats();
        synchronized (st) {
            c.kind = st.kind; c.info = st.info; c.format = st.format; c.fps = st.fps;
            c.width = st.width; c.height = st.height; c.previewW = st.previewW; c.previewH = st.previewH;
            c.ready = st.ready; c.recording = st.recording; c.decoding = st.decoding;
            c.fpsMeasured = st.fpsMeasured; c.previewFps = st.previewFps; c.procMs = st.procMs; c.frames = st.frames; c.drops = st.drops;
            c.exposureNs = st.exposureNs; c.iso = st.iso; c.black = st.black; c.white = st.white;
            c.rawMax = st.rawMax; c.r = st.r; c.g = st.g; c.b = st.b; c.sat = st.sat; c.peak = st.peak;
            c.linear = st.linear; c.focusDistance = afDistance; c.error = st.error;
        }
        return c;
    }

    /** whether raw frames at this rate are possible (else configure(raw) falls back to yuv) */
    public boolean rawPossible(int fps) { return pickRaw(fps) != null; }

    private volatile int lastRawFormat;
    private volatile Size lastRawSize;

    /** static facts of the RAW camera for the analysis (colour matrices, illuminants, levels, CFA, optics) */
    @Override
    public java.util.Map<String, Object> cameraFacts() {
        java.util.Map<String, Object> m = new java.util.LinkedHashMap<>();
        m.put("device", Build.MANUFACTURER + " " + Build.MODEL);
        m.put("cameraId", camId);
        Integer il1 = ch.get(CameraCharacteristics.SENSOR_REFERENCE_ILLUMINANT1);
        if (il1 != null) { m.put("referenceIlluminant1", illuminantName(il1)); m.put("referenceIlluminant1Code", il1); }
        Byte il2 = ch.get(CameraCharacteristics.SENSOR_REFERENCE_ILLUMINANT2);
        if (il2 != null) { m.put("referenceIlluminant2", illuminantName(il2)); m.put("referenceIlluminant2Code", (int) il2); }
        putMatrix(m, "forwardMatrix1", ch.get(CameraCharacteristics.SENSOR_FORWARD_MATRIX1));
        putMatrix(m, "forwardMatrix2", ch.get(CameraCharacteristics.SENSOR_FORWARD_MATRIX2));
        putMatrix(m, "colorTransform1", ch.get(CameraCharacteristics.SENSOR_COLOR_TRANSFORM1));
        putMatrix(m, "colorTransform2", ch.get(CameraCharacteristics.SENSOR_COLOR_TRANSFORM2));
        putMatrix(m, "calibrationTransform1", ch.get(CameraCharacteristics.SENSOR_CALIBRATION_TRANSFORM1));
        putMatrix(m, "calibrationTransform2", ch.get(CameraCharacteristics.SENSOR_CALIBRATION_TRANSFORM2));
        Integer cfa = ch.get(CameraCharacteristics.SENSOR_INFO_COLOR_FILTER_ARRANGEMENT);
        if (cfa != null) { m.put("colorFilterArrangement", cfaName(cfa)); m.put("colorFilterArrangementCode", cfa); }
        Integer wl = ch.get(CameraCharacteristics.SENSOR_INFO_WHITE_LEVEL);
        if (wl != null) m.put("whiteLevel", wl);
        BlackLevelPattern bl = ch.get(CameraCharacteristics.SENSOR_BLACK_LEVEL_PATTERN);
        if (bl != null) {
            List<Integer> b = new ArrayList<>();
            for (int k = 0; k < 4; k++) b.add(bl.getOffsetForIndex(k & 1, k >> 1));
            m.put("blackLevelPattern", b);     // row-major 2x2: (0,0), (1,0), (0,1), (1,1)
        }
        if (lastRawSize != null) {
            m.put("rawFormat", formatName(lastRawFormat));
            m.put("rawWidth", lastRawSize.getWidth());
            m.put("rawHeight", lastRawSize.getHeight());
        }
        for (int fps : new int[] { 30, 60 }) {
            Object[] p = pickRaw(fps);
            if (p != null) m.put("rawStreamAt" + fps + "fps", formatName((Integer) p[0]) + " " + p[1]);
        }
        android.util.SizeF ps = ch.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE);
        if (ps != null) { m.put("physicalWidthMm", (double) ps.getWidth()); m.put("physicalHeightMm", (double) ps.getHeight()); }
        Size pa = ch.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE);
        if (pa != null) { m.put("pixelArrayWidth", pa.getWidth()); m.put("pixelArrayHeight", pa.getHeight()); }
        float[] fl = ch.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS);
        if (fl != null) {
            List<Double> l = new ArrayList<>();
            for (float f : fl) l.add((double) f);
            m.put("focalLengthsMm", l);
        }
        float[] ap = ch.get(CameraCharacteristics.LENS_INFO_AVAILABLE_APERTURES);
        if (ap != null) {
            List<Double> l = new ArrayList<>();
            for (float f : ap) l.add((double) f);
            m.put("apertures", l);
        }
        return m;
    }

    /** a 3x3 matrix as rows of doubles */
    private static void putMatrix(java.util.Map<String, Object> m, String key, ColorSpaceTransform t) {
        if (t == null) return;
        List<List<Double>> rows = new ArrayList<>();
        for (int r = 0; r < 3; r++) {
            List<Double> row = new ArrayList<>();
            for (int c = 0; c < 3; c++) row.add(t.getElement(c, r).doubleValue());
            rows.add(row);
        }
        m.put(key, rows);
    }

    static String illuminantName(int c) {
        switch (c) {
            case 1: return "DAYLIGHT";
            case 2: return "FLUORESCENT";
            case 3: return "TUNGSTEN";
            case 4: return "FLASH";
            case 9: return "FINE_WEATHER";
            case 10: return "CLOUDY_WEATHER";
            case 11: return "SHADE";
            case 12: return "DAYLIGHT_FLUORESCENT";
            case 13: return "DAY_WHITE_FLUORESCENT";
            case 14: return "COOL_WHITE_FLUORESCENT";
            case 15: return "WHITE_FLUORESCENT";
            case 17: return "STANDARD_A";
            case 18: return "STANDARD_B";
            case 19: return "STANDARD_C";
            case 20: return "D55";
            case 21: return "D65";
            case 22: return "D75";
            case 23: return "D50";
            case 24: return "ISO_STUDIO_TUNGSTEN";
            default: return "code " + c;
        }
    }

    // ================= device and sessions =================

    private static boolean sameMode(Mode a, Mode b) {
        return a != null && b != null && a.kind.equals(b.kind) && a.fps == b.fps;
    }

    private CameraCharacteristics chFor(Sess x) {
        return x != null && HS.equals(x.kind) ? hsCh : ch;
    }

    private void openDevice(String id) {
        closeSession();
        if (dev != null) { dev.close(); dev = null; devId = null; }
        if (opening) return;            // the open in progress picks up `want`
        opening = true;
        final int g = ++gen;
        try {
            cm.openCamera(id, new CameraDevice.StateCallback() {
                @Override public void onOpened(CameraDevice d) {
                    opening = false;
                    if (closed) { d.close(); return; }
                    dev = d;
                    devId = id;
                    String need = want != null && HS.equals(want.kind) ? hsId : camId;
                    if (!need.equals(id)) openDevice(need);
                    else createSession();
                }
                @Override public void onDisconnected(CameraDevice d) {
                    opening = false;
                    d.close();
                    if (dev == d) { dev = null; devId = null; s = null; }
                    error("The camera was disconnected (used by another app?)");
                }
                @Override public void onError(CameraDevice d, int e) {
                    opening = false;
                    d.close();
                    if (dev == d) { dev = null; devId = null; s = null; }
                    error("Camera error " + e + (e == ERROR_CAMERA_IN_USE ? " (in use)" : ""));
                }
            }, cam);
        } catch (CameraAccessException | SecurityException | IllegalArgumentException e) {
            opening = false;
            error("Cannot open the camera: " + e.getMessage());
        }
    }

    private void closeSession() {
        Sess old = s;
        s = null;
        if (old == null) return;
        old.closing = true;
        if (old.session != null) {
            try { old.session.stopRepeating(); } catch (Exception ignored) { }
            try { old.session.close(); } catch (Exception ignored) { }  // resources released in onClosed
        } else {
            old.release();
        }
    }

    /** one capture session and what belongs to it */
    private final class Sess {
        final int gen;
        Mode mode;
        String kind;                    // effective kind (raw may fall back to yuv)
        String note = "";
        CameraCaptureSession session;
        CameraConstrainedHighSpeedCaptureSession hs;
        Surface preview;
        Size previewSize, size;
        ImageReader reader;
        int format;
        int maxImages;
        boolean ready, failed, closing, released;
        // raw levels (in the delivered format's units)
        double levelScale = 1, maxCode = 65535;
        double[] black = new double[4];
        double white;
        int satLevel;
        int[] cfaIndex = { 0, 1, 2, 3 }; // CFA position of R, G1, G2, B
        // matching images and results
        final TreeMap<Long, Pend> pend = new TreeMap<>();
        long firstFrameNo = -1, lastFrameNo = -1, lastEmittedTs;
        long frames, drops;
        int inFlight;
        // fps
        long fpsT0, fpsN;
        long procNs, procN;
        long hsCount;

        Sess(int g, Mode m) { gen = g; mode = m; }

        void release() {
            if (released) return;
            released = true;
            if (reader != null) {
                final ImageReader r = reader;
                imgH.post(() -> {
                    r.setOnImageAvailableListener(null, null);
                    closeReaderWhenIdle(this);
                });
            }
            proc.releaseSurface(preview);
        }
        boolean readerClosed;
    }

    private static final class Pend {
        long ts;
        RoiStats.Raw raw;
        RoiStats.Yuv yuv;
        boolean hasImg;
        TotalCaptureResult res;
    }

    private void createSession() {
        if (dev == null || want == null || closed) return;
        closeSession();
        final Mode m = want;
        final Sess x = new Sess(++gen, m);
        s = x;
        try {
            List<OutputConfiguration> outs = new ArrayList<>();
            int type = SessionConfiguration.SESSION_REGULAR;
            String kind = m.kind;
            if (RAW.equals(kind) && pickRaw(m.fps) == null) {
                x.note = "raw is not possible at " + m.fps + " fps, using yuv";
                kind = YUV;
            }
            x.kind = kind;
            StreamConfigurationMap map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            if (HS.equals(kind)) {
                StreamConfigurationMap hm = hsCh.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
                Size best = null;
                try {
                    for (Size z : hm.getHighSpeedVideoSizesFor(new Range<>(m.fps, m.fps)))
                        if (best == null || area(z) < area(best)) best = z;
                } catch (IllegalArgumentException e) { best = null; }
                if (best == null) throw new IllegalStateException("no high-speed size for " + m.fps + " fps");
                x.size = best;
                x.previewSize = best;
                x.preview = proc.newCameraSurface(best.getWidth(), best.getHeight());
                ensureEncoderSurface(best, m.fps);
                outs.add(new OutputConfiguration(x.preview));
                outs.add(new OutputConfiguration(encSurface));
                type = SessionConfiguration.SESSION_HIGH_SPEED;
                x.format = ImageFormat.PRIVATE;
                proc.sink = (ts, r, g, b, sat) -> onGlFrame(x, ts, r, g, b, sat);
            } else {
                proc.sink = null;
                if (RAW.equals(kind)) {
                    Object[] p = pickRaw(m.fps);
                    x.format = (Integer) p[0];
                    x.size = (Size) p[1];
                    lastRawFormat = x.format;
                    lastRawSize = x.size;
                    x.maxImages = 8;
                    rawLevels(x);
                } else {
                    x.format = ImageFormat.YUV_420_888;
                    x.size = pickYuv(map, LISTEN.equals(kind) ? 30 : m.fps);
                    x.maxImages = 6;
                }
                x.previewSize = pickPreview(map, x.size, LISTEN.equals(kind) ? 30 : m.fps);
                x.preview = proc.newCameraSurface(x.previewSize.getWidth(), x.previewSize.getHeight());
                x.reader = ImageReader.newInstance(x.size.getWidth(), x.size.getHeight(), x.format, x.maxImages);
                x.reader.setOnImageAvailableListener(r -> pump(x), imgH);
                outs.add(new OutputConfiguration(x.preview));
                outs.add(new OutputConfiguration(x.reader.getSurface()));
            }
            if (x.preview == null) throw new IllegalStateException("GL preview surface not available");
            synchronized (st) {
                st.kind = kind; st.fps = m.fps; st.ready = false;
                st.width = x.size.getWidth(); st.height = x.size.getHeight();
                st.previewW = x.previewSize.getWidth(); st.previewH = x.previewSize.getHeight();
                st.format = formatName(x.format);
                st.frames = 0; st.drops = 0; st.fpsMeasured = 0; st.procMs = 0; st.previewFps = 0;
                hsT0 = 0; pvT0 = 0;
                st.black = x.white > 0 ? avg(x.black) : Double.NaN;
                st.white = x.white > 0 ? x.white : Double.NaN;
                st.linear = RAW.equals(kind);
                st.error = null;
                st.info = "";
            }
            Log.i(TAG, "session " + x.gen + ": " + m + " -> " + kind + " " + formatName(x.format) + " "
                + x.size + " preview " + x.previewSize + (x.note.isEmpty() ? "" : " (" + x.note + ")"));
            SessionConfiguration cfg = new SessionConfiguration(type, outs, cam::post,
                new CameraCaptureSession.StateCallback() {
                    @Override public void onConfigured(CameraCaptureSession cs) {
                        x.session = cs;
                        if (x != s || x.closing) { try { cs.close(); } catch (Exception ignored) { } return; }
                        if (cs instanceof CameraConstrainedHighSpeedCaptureSession)
                            x.hs = (CameraConstrainedHighSpeedCaptureSession) cs;
                        repeat();
                    }
                    @Override public void onConfigureFailed(CameraCaptureSession cs) {
                        x.failed = true;
                        x.release();
                        if (x == s) error("The camera could not set up " + m + " (" + formatName(x.format)
                            + " " + x.size + ")");
                    }
                    @Override public void onClosed(CameraCaptureSession cs) {
                        x.release();
                    }
                });
            try {
                // the session parameters carry the frame rate: some HALs (Pixel) pick the sensor mode from them
                if (!HS.equals(kind)) cfg.setSessionParameters(request(x));
            } catch (Exception e) {
                Log.w(TAG, "session parameters", e);
            }
            dev.createCaptureSession(cfg);
        } catch (Exception e) {
            Log.e(TAG, "session", e);
            x.failed = true;
            x.release();
            error("Camera session for " + m + ": " + e.getMessage());
        }
    }

    private static long area(Size z) { return (long) z.getWidth() * z.getHeight(); }

    private static double avg(double[] a) { double t = 0; for (double v : a) t += v; return t / a.length; }

    static String formatName(int f) {
        switch (f) {
            case ImageFormat.RAW10: return "RAW10";
            case ImageFormat.RAW12: return "RAW12";
            case ImageFormat.RAW_SENSOR: return "RAW16";
            case ImageFormat.YUV_420_888: return "YUV";
            case ImageFormat.PRIVATE: return "video";
            default: return "format " + f;
        }
    }

    /** {format, size} of the raw stream for this rate, or null */
    private Object[] pickRaw(int fps) {
        StreamConfigurationMap map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        if (map == null || !CameraInfo.hasCap(ch, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_RAW)) return null;
        long maxDur = (long) (1e9 / fps * 1.01);
        int[] have = map.getOutputFormats();
        for (int f : new int[] { ImageFormat.RAW10, ImageFormat.RAW_SENSOR, ImageFormat.RAW12 }) {
            boolean ok = false;
            for (int h : have) if (h == f) ok = true;
            if (!ok) continue;
            Size[] sizes = map.getOutputSizes(f);
            if (sizes == null) continue;
            Size[] sorted = sizes.clone();
            Arrays.sort(sorted, Comparator.comparingLong(CameraController::area));
            for (Size z : sorted) {
                long d = map.getOutputMinFrameDuration(f, z);
                long stall = map.getOutputStallDuration(f, z);
                if (d <= maxDur && stall == 0) return new Object[] { f, z };
            }
        }
        return null;
    }

    /** the smallest YUV size (at least 480 wide) that allows the rate, 4:3 preferred */
    private static Size pickYuv(StreamConfigurationMap map, int fps) {
        long maxDur = (long) (1e9 / fps * 1.01);
        Size best = null;
        for (int pass = 0; pass < 2 && best == null; pass++) {
            for (Size z : map.getOutputSizes(ImageFormat.YUV_420_888)) {
                if (pass == 0 && z.getWidth() * 3 != z.getHeight() * 4) continue;
                if (z.getWidth() < 480 || map.getOutputMinFrameDuration(ImageFormat.YUV_420_888, z) > maxDur) continue;
                if (best == null || area(z) < area(best)) best = z;
            }
        }
        if (best == null) {
            for (Size z : map.getOutputSizes(ImageFormat.YUV_420_888))
                if (z.getWidth() >= 480 && (best == null || area(z) < area(best))) best = z;
        }
        return best;
    }

    /** a small preview size with the aspect of the measured stream */
    private static Size pickPreview(StreamConfigurationMap map, Size meas, int fps) {
        double asp = meas.getWidth() / (double) meas.getHeight();
        long maxDur = (long) (1e9 / fps * 1.01);
        Size best = null;
        for (Size z : map.getOutputSizes(SurfaceTexture.class)) {
            if (Math.abs(z.getWidth() / (double) z.getHeight() - asp) > 0.02) continue;
            if (z.getWidth() > 1024 || z.getWidth() < 320) continue;
            if (map.getOutputMinFrameDuration(SurfaceTexture.class, z) > maxDur) continue;
            if (best == null || area(z) > area(best)) best = z;
        }
        return best != null ? best : new Size(640, 480);
    }

    /** black / white level and CFA of the raw stream, scaled to the delivered bit depth */
    private void rawLevels(Sess x) {
        Integer wl = ch.get(CameraCharacteristics.SENSOR_INFO_WHITE_LEVEL);
        double white = wl == null ? 1023 : wl;
        int bits = x.format == ImageFormat.RAW10 ? 10 : x.format == ImageFormat.RAW12 ? 12 : 16;
        double maxCode = (1 << bits) - 1;
        double scale = 1;
        while (Math.floor(white * scale) > maxCode) scale /= 2;   // e.g. 12-bit levels for a 10-bit stream
        x.levelScale = scale;
        x.maxCode = maxCode;
        x.white = Math.min(maxCode, Math.round(white * scale));
        BlackLevelPattern bl = ch.get(CameraCharacteristics.SENSOR_BLACK_LEVEL_PATTERN);
        for (int k = 0; k < 4; k++)
            x.black[k] = bl == null ? 0 : bl.getOffsetForIndex(k & 1, k >> 1) * scale;
        x.satLevel = (int) Math.ceil(0.95 * x.white);
        Integer cfa = ch.get(CameraCharacteristics.SENSOR_INFO_COLOR_FILTER_ARRANGEMENT);
        // index = row * 2 + column of R, G (first), G (second), B
        int c = cfa == null ? 0 : cfa;
        switch (c) {
            case CameraMetadata.SENSOR_INFO_COLOR_FILTER_ARRANGEMENT_GRBG: x.cfaIndex = new int[] { 1, 0, 3, 2 }; break;
            case CameraMetadata.SENSOR_INFO_COLOR_FILTER_ARRANGEMENT_GBRG: x.cfaIndex = new int[] { 2, 0, 3, 1 }; break;
            case CameraMetadata.SENSOR_INFO_COLOR_FILTER_ARRANGEMENT_BGGR: x.cfaIndex = new int[] { 3, 1, 2, 0 }; break;
            default: x.cfaIndex = new int[] { 0, 1, 2, 3 };
        }
        x.note = (x.note.isEmpty() ? "" : x.note + "; ") + "CFA " + cfaName(c)
            + (scale != 1 ? String.format(Locale.ROOT, "; levels scaled x%.3g", scale) : "");
    }

    static String cfaName(int c) {
        switch (c) {
            case 0: return "RGGB";
            case 1: return "GRBG";
            case 2: return "GBRG";
            case 3: return "BGGR";
            default: return "#" + c;
        }
    }

    // ================= requests =================

    private void repeat() {
        Sess x = s;
        if (x == null || x.session == null || dev == null) return;
        try {
            if (HS.equals(x.kind)) {
                x.hs.setRepeatingBurst(x.hs.createHighSpeedRequestList(hsRequest(x, recording && !stopping)),
                    hsCb, cam);
            } else {
                x.session.setRepeatingRequest(request(x), cb, cam);
            }
        } catch (CameraAccessException | RuntimeException e) {
            error("Camera request: " + e.getMessage());
        }
    }

    private static boolean has(CameraCharacteristics c, CameraCharacteristics.Key<int[]> k, int v) {
        int[] a = c.get(k);
        if (a == null) return false;
        for (int x : a) if (x == v) return true;
        return false;
    }

    private CaptureRequest request(Sess x) throws CameraAccessException {
        boolean manual = !LISTEN.equals(x.kind);
        int tmpl = manual && CameraInfo.hasCap(ch, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR)
            ? CameraDevice.TEMPLATE_MANUAL : CameraDevice.TEMPLATE_PREVIEW;
        CaptureRequest.Builder b = dev.createCaptureRequest(tmpl);
        b.addTarget(x.preview);
        b.addTarget(x.reader.getSurface());
        b.set(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE, CameraMetadata.CONTROL_VIDEO_STABILIZATION_MODE_OFF);
        if (!manual) {
            b.set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_AUTO);
            b.set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON);
            b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, listenFpsRange());
            b.set(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, aeComp);
            b.set(CaptureRequest.CONTROL_AE_LOCK, aeLock);
            b.set(CaptureRequest.CONTROL_AWB_MODE, CameraMetadata.CONTROL_AWB_MODE_AUTO);
            b.set(CaptureRequest.CONTROL_AWB_LOCK, aeLock);
            b.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
            // no ROI metering while listening: with the AE region on a dark ROI, auto exposure
            // brightens the noise and the on/off contrast of the header code collapses (seen on
            // the Pixel in a dark room); whole-frame metering is what decoded the real traces
            return b.build();
        }
        long frame = 1_000_000_000L / x.mode.fps;
        long e = Math.max(minExposureNs(), Math.min(manExp, maxExposureNs(x.mode.fps)));
        int iso = Math.max(minIso(), Math.min(manIso, maxIso()));
        b.set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_OFF);
        b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, new Range<>(x.mode.fps, x.mode.fps));
        b.set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_OFF);
        b.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_OFF);
        b.set(CaptureRequest.CONTROL_AWB_MODE, CameraMetadata.CONTROL_AWB_MODE_OFF);
        b.set(CaptureRequest.SENSOR_EXPOSURE_TIME, e);
        b.set(CaptureRequest.SENSOR_SENSITIVITY, iso);
        b.set(CaptureRequest.SENSOR_FRAME_DURATION, frame);
        Range<Integer> boost = ch.get(CameraCharacteristics.CONTROL_POST_RAW_SENSITIVITY_BOOST_RANGE);
        if (boost != null) b.set(CaptureRequest.CONTROL_POST_RAW_SENSITIVITY_BOOST, Math.max(100, boost.getLower()));
        Float minFocus = ch.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
        if (minFocus != null && minFocus > 0 && afDistance >= 0)
            b.set(CaptureRequest.LENS_FOCUS_DISTANCE, Math.min(minFocus, afDistance));
        RggbChannelVector gains = awbGains;
        ColorSpaceTransform cct = awbCct;
        if (gains != null && cct != null) {
            b.set(CaptureRequest.COLOR_CORRECTION_MODE, CameraMetadata.COLOR_CORRECTION_MODE_TRANSFORM_MATRIX);
            b.set(CaptureRequest.COLOR_CORRECTION_GAINS, gains);
            b.set(CaptureRequest.COLOR_CORRECTION_TRANSFORM, cct);
        }
        if (YUV.equals(x.kind)) {
            if (has(ch, CameraCharacteristics.TONEMAP_AVAILABLE_TONE_MAP_MODES, CameraMetadata.TONEMAP_MODE_CONTRAST_CURVE)) {
                float[] lin = { 0f, 0f, 1f, 1f };
                b.set(CaptureRequest.TONEMAP_MODE, CameraMetadata.TONEMAP_MODE_CONTRAST_CURVE);
                b.set(CaptureRequest.TONEMAP_CURVE, new TonemapCurve(lin, lin, lin));
            }
            if (has(ch, CameraCharacteristics.NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES, CameraMetadata.NOISE_REDUCTION_MODE_OFF))
                b.set(CaptureRequest.NOISE_REDUCTION_MODE, CameraMetadata.NOISE_REDUCTION_MODE_OFF);
            if (has(ch, CameraCharacteristics.EDGE_AVAILABLE_EDGE_MODES, CameraMetadata.EDGE_MODE_OFF))
                b.set(CaptureRequest.EDGE_MODE, CameraMetadata.EDGE_MODE_OFF);
        }
        return b.build();
    }

    private Range<Integer> listenFpsRange() {
        Range<Integer>[] rs = ch.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES);
        Range<Integer> best = null;
        if (rs != null) for (Range<Integer> r : rs) {
            if (r.getUpper() != 30) continue;
            if (best == null || r.getLower() > best.getLower()) best = r;
        }
        return best != null ? best : new Range<>(30, 30);
    }

    private CaptureRequest hsRequest(Sess x, boolean video) throws CameraAccessException {
        CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
        b.addTarget(x.preview);
        if (video) b.addTarget(encSurface);
        b.setTag(video ? VIDEO_TAG : null);
        b.set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_AUTO);
        b.set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON);
        b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, new Range<>(x.mode.fps, x.mode.fps));
        b.set(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, aeComp);
        b.set(CaptureRequest.CONTROL_AE_LOCK, aeLock);
        b.set(CaptureRequest.CONTROL_AWB_LOCK, aeLock);
        b.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_VIDEO);
        regions(b, hsCh, x.size);
        return b.build();
    }

    /** meter (AE, AWB, AF) on the ROI square: the light spot, not the dark room around it */
    private void regions(CaptureRequest.Builder b, CameraCharacteristics c, Size stream) {
        MeteringRectangle[] m = roiRegion(c, stream);
        if (m == null) return;
        Integer ae = c.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AE);
        Integer awb = c.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AWB);
        Integer af = c.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AF);
        if (ae != null && ae > 0) b.set(CaptureRequest.CONTROL_AE_REGIONS, m);
        if (awb != null && awb > 0) b.set(CaptureRequest.CONTROL_AWB_REGIONS, m);
        if (af != null && af > 0) b.set(CaptureRequest.CONTROL_AF_REGIONS, m);
    }

    /** the ROI square of a stream in active-array coordinates (the stream shows the largest centred
     *  part of the active array with its aspect ratio) */
    private MeteringRectangle[] roiRegion(CameraCharacteristics c, Size stream) {
        Rect a = c.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
        if (a == null || stream == null) return null;
        double aw = a.width(), ah = a.height(), sa = stream.getWidth() / (double) stream.getHeight();
        double vw, vh;
        if (sa >= aw / ah) { vw = aw; vh = aw / sa; } else { vh = ah; vw = ah * sa; }
        double side = roiFrac * Math.min(vw, vh);
        int sz = (int) Math.round(side);
        int x = (int) Math.round((aw - side) / 2), y = (int) Math.round((ah - side) / 2);
        return new MeteringRectangle[] { new MeteringRectangle(x, y, sz, sz, MeteringRectangle.METERING_WEIGHT_MAX) };
    }

    private void afTrigger(boolean lock) {
        Sess x = s;
        if (x == null || x.hs == null) return;
        try {
            CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
            CaptureRequest base = hsRequest(x, false);
            b.addTarget(x.preview);
            b.set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_AUTO);
            b.set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON);
            b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, base.get(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE));
            b.set(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, aeComp);
            b.set(CaptureRequest.CONTROL_AE_LOCK, aeLock);
            b.set(CaptureRequest.CONTROL_AWB_LOCK, aeLock);
            b.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_VIDEO);
            regions(b, hsCh, x.size);
            b.set(CaptureRequest.CONTROL_AF_TRIGGER, lock ? CameraMetadata.CONTROL_AF_TRIGGER_START
                : CameraMetadata.CONTROL_AF_TRIGGER_CANCEL);
            x.hs.captureBurst(x.hs.createHighSpeedRequestList(b.build()), hsCb, cam);
        } catch (CameraAccessException | RuntimeException e) {
            Log.w(TAG, "af trigger", e);
        }
    }

    // ================= results (camera thread) =================

    private final CameraCaptureSession.CaptureCallback cb = new CameraCaptureSession.CaptureCallback() {
        @Override
        public void onCaptureCompleted(CameraCaptureSession cs, CaptureRequest req, TotalCaptureResult r) {
            Sess x = s;
            if (x == null || x.session != cs) return;
            if (LISTEN.equals(x.kind)) {
                Integer af = r.get(CaptureResult.CONTROL_AF_STATE);
                Float fd = r.get(CaptureResult.LENS_FOCUS_DISTANCE);
                if (fd != null && af != null && (af == CameraMetadata.CONTROL_AF_STATE_PASSIVE_FOCUSED
                        || af == CameraMetadata.CONTROL_AF_STATE_FOCUSED_LOCKED)) afDistance = fd;
                RggbChannelVector g = r.get(CaptureResult.COLOR_CORRECTION_GAINS);
                ColorSpaceTransform t = r.get(CaptureResult.COLOR_CORRECTION_TRANSFORM);
                if (g != null && t != null) { awbGains = g; awbCct = t; }
            }
            Long ts = r.get(CaptureResult.SENSOR_TIMESTAMP);
            if (ts == null) return;
            Pend p;
            synchronized (x) {
                p = x.pend.get(ts);
                if (p == null) { p = new Pend(); p.ts = ts; x.pend.put(ts, p); }
                p.res = r;
            }
            drain(x);
        }

        @Override
        public void onCaptureFailed(CameraCaptureSession cs, CaptureRequest req, CaptureFailure f) {
            Log.w(TAG, "capture failed: frame " + f.getFrameNumber() + " reason " + f.getReason());
        }

        @Override
        public void onCaptureBufferLost(CameraCaptureSession cs, CaptureRequest req, Surface target, long frameNumber) {
            Log.w(TAG, "buffer lost: frame " + frameNumber);
        }
    };

    private final CameraCaptureSession.CaptureCallback hsCb = new CameraCaptureSession.CaptureCallback() {
        @Override
        public void onCaptureCompleted(CameraCaptureSession cs, CaptureRequest req, TotalCaptureResult r) {
            Long e = r.get(CaptureResult.SENSOR_EXPOSURE_TIME);
            Integer iso = r.get(CaptureResult.SENSOR_SENSITIVITY);
            Long ts = r.get(CaptureResult.SENSOR_TIMESTAMP);
            if (e != null) lastExp = e;
            if (iso != null) lastIso = iso;
            if (ts != null) captureRate(ts);
            if (++hsLogN % 240 == 0) {
                Integer aes = r.get(CaptureResult.CONTROL_AE_STATE);
                Boolean lk = r.get(CaptureResult.CONTROL_AE_LOCK);
                Integer comp = r.get(CaptureResult.CONTROL_AE_EXPOSURE_COMPENSATION);
                Log.i(TAG, "hs: AE state " + aes + " lock " + lk + " comp " + comp + " exposure " + (e == null ? "?" : e / 1e6)
                    + " ms ISO " + iso + (recording ? " (recording)" : ""));
            }
            boolean video = VIDEO_TAG.equals(req.getTag());
            if (recording && video && ts != null)
                recResults.add(new long[] { ts, e == null ? 0 : e, iso == null ? 0 : iso });
            if (stopping && !video) finishStop(false);
        }
    };

    // high speed: the capture rate from the capture results (every frame), not the lossy preview
    private long hsT0, hsN, hsLogN;

    private long pvT0, pvN;

    private void previewRate(long ts) {
        if (pvT0 == 0 || ts < pvT0) { pvT0 = ts; pvN = 0; }
        pvN++;
        if (ts - pvT0 >= 1_000_000_000L) {
            double f = (pvN - 1) * 1e9 / (ts - pvT0);
            pvT0 = ts; pvN = 1;
            synchronized (st) { st.previewFps = f; }
        }
    }

    private void captureRate(long ts) {
        if (hsT0 == 0 || ts < hsT0) { hsT0 = ts; hsN = 0; }
        hsN++;
        if (ts - hsT0 >= 1_000_000_000L) {
            double f = (hsN - 1) * 1e9 / (ts - hsT0);
            hsT0 = ts; hsN = 1;
            synchronized (st) { st.fpsMeasured = f; }
        }
    }

    // ================= images (camera-img thread + workers) =================

    /** take images while fewer than maxImages - 1 are being worked on */
    private void pump(Sess x) {
        while (!x.released) {
            synchronized (x) { if (x.inFlight >= x.maxImages - 1) return; }
            Image im;
            try {
                im = x.reader.acquireNextImage();
            } catch (RuntimeException e) {
                return;
            }
            if (im == null) return;
            synchronized (x) { x.inFlight++; }
            final Image img = im;
            workers.execute(() -> work(x, img));
        }
    }

    private final ThreadLocal<RoiStats> roiStats = new ThreadLocal<RoiStats>() {
        @Override protected RoiStats initialValue() { return new RoiStats(); }
    };

    private void work(Sess x, Image img) {
        long t0 = System.nanoTime();
        Pend p = null;
        try {
            long ts = img.getTimestamp();
            RoiStats rs = roiStats.get();
            float frac = roiFrac;
            if (RAW.equals(x.kind)) {
                RoiStats.Raw r = new RoiStats.Raw();
                rs.raw(img, frac, x.satLevel, r);
                p = new Pend(); p.ts = ts; p.raw = r;
            } else {
                RoiStats.Yuv y = new RoiStats.Yuv();
                rs.yuv(img, frac, y);
                p = new Pend(); p.ts = ts; p.yuv = y;
            }
        } catch (RuntimeException e) {
            Log.e(TAG, "roi", e);
        } finally {
            img.close();
        }
        synchronized (x) {
            x.inFlight--;
            x.procNs += System.nanoTime() - t0;
            x.procN++;
            if (p != null) {
                Pend q = x.pend.get(p.ts);
                if (q == null) { x.pend.put(p.ts, p); q = p; }
                q.raw = p.raw; q.yuv = p.yuv; q.hasImg = true;
            }
        }
        imgH.post(() -> pump(x));
        drain(x);
        if (x.released) imgH.post(() -> closeReaderWhenIdle(x));
    }

    /** close a released session's reader once no worker holds one of its images (camera-img thread) */
    private void closeReaderWhenIdle(Sess x) {
        synchronized (x) {
            if (x.readerClosed || x.inFlight > 0 || x.reader == null) return;
            x.readerClosed = true;
        }
        x.reader.close();
    }

    /** emit completed frames in timestamp order; drop entries that will never complete */
    private void drain(Sess x) {
        List<Frame> out = null;
        boolean first = false;
        synchronized (x) {
            while (!x.pend.isEmpty()) {
                Long head = x.pend.firstKey();
                Pend p = x.pend.get(head);
                if (!(p.hasImg && p.res != null)) {
                    long newest = x.pend.lastKey();
                    if (newest - head < 400_000_000L) break;
                    // incomplete for 0.4 s: a result without image is a dropped frame (a missing result
                    // shows up as a frame-number gap)
                    x.pend.remove(head);
                    if (p.res != null) x.drops++;
                    continue;
                }
                x.pend.remove(head);
                if (head <= x.lastEmittedTs) continue;
                x.lastEmittedTs = head;
                long fn = p.res.getFrameNumber();
                if (x.firstFrameNo < 0) x.firstFrameNo = fn;
                if (x.lastFrameNo >= 0 && fn > x.lastFrameNo + 1) x.drops += fn - x.lastFrameNo - 1;
                x.lastFrameNo = fn;
                Frame f = toFrame(x, p, fn - x.firstFrameNo);
                x.frames++;
                fps(x, f.tNs);
                if (!x.ready) { x.ready = true; first = true; }
                if (out == null) out = new ArrayList<>(2);
                out.add(f);
            }
        }
        if (out == null) return;
        if (first && x == s) modeReady(x, out.get(0));
        Events e = events;
        for (Frame f : out) {
            updateStats(x, f);
            if (e != null && x == s) e.onFrame(f);
        }
    }

    private void fps(Sess x, long ts) {
        if (x.fpsT0 == 0) { x.fpsT0 = ts; x.fpsN = 0; }
        x.fpsN++;
        if (ts - x.fpsT0 >= 1_000_000_000L) {
            double f = (x.fpsN - 1) * 1e9 / (ts - x.fpsT0);
            x.fpsT0 = ts; x.fpsN = 1;
            synchronized (st) {
                st.fpsMeasured = f;
                st.procMs = x.procN == 0 ? 0 : x.procNs / 1e6 / x.procN;
            }
            x.procNs = 0; x.procN = 0;
        }
    }

    private Frame toFrame(Sess x, Pend p, long frameNo) {
        Frame f = new Frame();
        f.tNs = p.ts;
        f.frame = frameNo;
        Long e = p.res.get(CaptureResult.SENSOR_EXPOSURE_TIME);
        Integer iso = p.res.get(CaptureResult.SENSOR_SENSITIVITY);
        f.exposureNs = e == null ? 0 : e;
        f.iso = iso == null ? 0 : iso;
        if (p.raw != null) {
            RoiStats.Raw r = p.raw;
            double[] black = x.black;
            float[] dyn = p.res.get(CaptureResult.SENSOR_DYNAMIC_BLACK_LEVEL);
            // the dynamic levels may already be in the stream's units (Pixel: 64 / 1023 for RAW10
            // while the static ones are 256 / 4095): scale them by their own white level
            Integer dw = p.res.get(CaptureResult.SENSOR_DYNAMIC_WHITE_LEVEL);
            double dynScale = 1;
            if (dw != null && dw > 0) while (Math.floor(dw * dynScale) > x.maxCode) dynScale /= 2;
            else dynScale = x.levelScale;
            if (dyn != null && dyn.length == 4) {
                black = new double[4];
                for (int k = 0; k < 4; k++) black[k] = dyn[k] * dynScale;
            }
            double white = x.white;
            if (dw != null && dw > 0) white = Math.floor(dw * dynScale);
            double[] m = new double[4];
            for (int k = 0; k < 4; k++) m[k] = r.sum[k] / (double) r.count[k] - black[k];
            int[] ci = x.cfaIndex;
            double rr = m[ci[0]], gg = (m[ci[1]] + m[ci[2]]) / 2, bb = m[ci[3]];
            double range = white - avg(black);
            f.peak = Math.max(rr, Math.max(gg, bb)) / range;
            f.sat = r.sat / (double) r.total;
            double norm = (f.exposureNs / 1e6) * f.iso / 100.0;
            if (norm <= 0) norm = 1;
            f.r = rr / norm; f.g = gg / norm; f.b = bb / norm;
            f.linear = true;
            synchronized (st) { st.rawMax = r.max; st.black = avg(black); st.white = white; }
        } else {
            RoiStats.Yuv y = p.yuv;
            double u = y.u - 128, v = y.v - 128;
            f.r = clamp(y.y + 1.402 * v);
            f.g = clamp(y.y - 0.344136 * u - 0.714136 * v);
            f.b = clamp(y.y + 1.772 * u);
            f.sat = y.sat;
            f.peak = Math.max(f.r, Math.max(f.g, f.b)) / 255.0;
            f.linear = false;
        }
        return f;
    }

    private static double clamp(double v) { return v < 0 ? 0 : v > 255 ? 255 : v; }

    private void modeReady(Sess x, Frame f) {
        StringBuilder sb = new StringBuilder();
        sb.append(x.kind).append(' ').append(formatName(x.format)).append(' ')
          .append(x.size.getWidth()).append('x').append(x.size.getHeight()).append(" @").append(x.mode.fps).append(" fps");
        if (RAW.equals(x.kind)) sb.append(String.format(Locale.ROOT, ", black %.1f, white %.0f", avg(x.black), x.white));
        if (!x.note.isEmpty()) sb.append(", ").append(x.note);
        String info = sb.toString();
        synchronized (st) { st.ready = true; st.info = info; }
        Log.i(TAG, "mode ready: " + info);
        Events e = events;
        if (e != null) e.onModeReady(x.mode, info);
    }

    private void updateStats(Sess x, Frame f) {
        synchronized (st) {
            st.frames = x.frames;
            st.drops = x.drops;
            st.exposureNs = f.exposureNs;
            st.iso = f.iso;
            st.r = f.r; st.g = f.g; st.b = f.b; st.sat = f.sat; st.peak = f.peak;
            st.linear = f.linear;
        }
    }

    // ================= high speed (GL thread) =================

    private void onGlFrame(Sess x, long ts, float r, float g, float b, float sat) {
        if (x != s) return;
        Frame f = new Frame();
        f.tNs = ts;
        f.frame = x.hsCount++;
        f.r = r; f.g = g; f.b = b;
        f.sat = sat;
        f.peak = Math.max(r, Math.max(g, b)) / 255.0;
        f.exposureNs = lastExp;
        f.iso = lastIso;
        f.linear = false;
        x.frames++;
        previewRate(ts);
        boolean first = !x.ready;
        x.ready = true;
        if (first) modeReady(x, f);
        updateStats(x, f);
        Events e = events;
        if (e != null) e.onFrame(f);
    }

    // ================= video (camera thread) =================

    private MediaRecorder newRecorder(File file, Size z, int fps) {
        MediaRecorder r = Build.VERSION.SDK_INT >= 31 ? new MediaRecorder(ctx) : new MediaRecorder();
        r.setVideoSource(MediaRecorder.VideoSource.SURFACE);
        r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
        r.setOutputFile(file.getAbsolutePath());
        r.setVideoEncoder(MediaRecorder.VideoEncoder.H264);
        r.setVideoEncodingBitRate((int) Math.min(80_000_000L, (long) z.getWidth() * z.getHeight() * fps / 6));
        r.setVideoFrameRate(fps);
        r.setCaptureRate(fps);
        r.setVideoSize(z.getWidth(), z.getHeight());
        Integer so = hsCh.get(CameraCharacteristics.SENSOR_ORIENTATION);
        r.setOrientationHint(so == null ? 90 : so);
        r.setInputSurface(encSurface);
        return r;
    }

    /** the persistent encoder surface, sized for this stream (a throw-away recorder sets its size) */
    private void ensureEncoderSurface(Size z, int fps) throws Exception {
        if (encSurface != null && z.equals(encSize)) return;
        if (encSurface == null) encSurface = MediaCodec.createPersistentInputSurface();
        File dummy = new File(ctx.getCacheDir(), "dummy.mp4");
        MediaRecorder r = newRecorder(dummy, z, fps);
        try {
            r.prepare();
        } finally {
            r.release();
            //noinspection ResultOfMethodCallIgnored
            dummy.delete();
        }
        encSize = z;
    }

    private void startRecording(String name) {
        Sess x = s;
        if (x == null || !HS.equals(x.kind) || x.hs == null) { error("startVideo: not in high-speed mode"); return; }
        if (recording) { error("startVideo: already recording"); return; }
        File dir = ctx.getExternalFilesDir("video");
        if (dir == null) dir = new File(ctx.getFilesDir(), "video");
        //noinspection ResultOfMethodCallIgnored
        dir.mkdirs();
        recFile = new File(dir, name.replaceAll("[^A-Za-z0-9._-]", "_") + ".mp4");
        try {
            rec = newRecorder(recFile, x.size, x.mode.fps);
            rec.prepare();
            rec.start();
        } catch (Exception e) {
            if (rec != null) rec.release();
            rec = null;
            error("Video recorder: " + e.getMessage());
            return;
        }
        recResults.clear();
        recording = true;
        stopping = false;
        synchronized (st) { st.recording = true; }
        repeat();
        Log.i(TAG, "recording " + recFile);
    }

    private void requestStop() {
        if (!recording || stopping) return;
        stopping = true;
        repeat();       // preview only; the recorder stops when the first frame without video is done
        stopTimeout = () -> finishStop(false);
        cam.postDelayed(stopTimeout, 800);
    }

    private void finishStop(boolean abandon) {
        if (!recording) return;
        if (stopTimeout != null) { cam.removeCallbacks(stopTimeout); stopTimeout = null; }
        recording = false;
        stopping = false;
        String err = null;
        try {
            rec.stop();
        } catch (RuntimeException e) {
            err = "the video is empty or broken (" + e.getMessage() + ")";
        }
        rec.release();
        rec = null;
        synchronized (st) { st.recording = false; }
        if (abandon) {
            if (s != null && s.session != null && HS.equals(s.kind)) repeat();
            return;
        }
        final File file = recFile;
        final List<long[]> results = new ArrayList<>(recResults);
        recResults.clear();
        if (err != null) {
            error(err);
            Events e = events;
            if (e != null) e.onVideoFrames(Collections.<Frame>emptyList(), true, file.getAbsolutePath());
            return;
        }
        decode(file, results);
    }

    private void decode(File file, List<long[]> results) {
        final String path = file.getAbsolutePath();
        final long firstTs = results.isEmpty() ? 0 : results.get(0)[0];
        final long[] rts = new long[results.size()];
        for (int i = 0; i < rts.length; i++) rts[i] = results.get(i)[0];
        synchronized (st) { st.decoding = true; }
        final List<Frame> chunk = new ArrayList<>();
        final long[] pts0 = { -1 };
        final int[] count = { 0 };
        decoder = new VideoDecoder(path, roiFrac, new VideoDecoder.Out() {
            @Override public void frame(long ptsNs, float r, float g, float b, float sat) {
                if (pts0[0] < 0) pts0[0] = ptsNs;
                Frame f = new Frame();
                f.tNs = firstTs + (ptsNs - pts0[0]);
                f.frame = count[0]++;
                f.r = r; f.g = g; f.b = b; f.sat = sat;
                f.peak = Math.max(r, Math.max(g, b)) / 255.0;
                int k = nearest(rts, f.tNs);
                if (k >= 0) { f.exposureNs = results.get(k)[1]; f.iso = (int) results.get(k)[2]; }
                chunk.add(f);
                if (chunk.size() >= 240) {
                    Events e = events;
                    if (e != null) e.onVideoFrames(new ArrayList<>(chunk), false, path);
                    chunk.clear();
                }
            }
            @Override public void done(int frames, int missing, String error) {
                Log.i(TAG, "decoded " + frames + " frames (" + missing + " missing, " + results.size()
                    + " capture results) of " + path + (error != null ? ": " + error : ""));
                synchronized (st) { st.decoding = false; }
                if (error != null) error("Video decoding: " + error);
                else if (missing > 0) error("Video decoding: " + missing + " frames did not arrive");
                Events e = events;
                if (e != null) e.onVideoFrames(new ArrayList<>(chunk), true, path);
                chunk.clear();
            }
        });
        decoder.start();
    }

    private static int nearest(long[] a, long t) {
        if (a.length == 0) return -1;
        int i = Arrays.binarySearch(a, t);
        if (i >= 0) return i;
        i = -i - 1;
        if (i == 0) return 0;
        if (i >= a.length) return a.length - 1;
        return t - a[i - 1] <= a[i] - t ? i - 1 : i;
    }

    private void error(String msg) {
        Log.e(TAG, msg);
        synchronized (st) { st.error = msg; }
        Events e = events;
        if (e != null) e.onCameraError(msg);
    }
}
