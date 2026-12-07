// The live camera stream as a GL texture, on its own GL thread: draws the preview into the
// screen's SurfaceView (centre-cropped, ~30 fps) and, when a sink is set (high-speed mode),
// reads back the ROI of every frame it gets (GlRoi, batches of 8). Lossy at 240 fps: frames
// that arrive while the thread is busy are skipped by the SurfaceTexture.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.graphics.SurfaceTexture;
import android.opengl.EGL14;
import android.opengl.EGLSurface;
import android.opengl.GLES20;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;
import android.view.Surface;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

final class FrameProcessor implements SurfaceTexture.OnFrameAvailableListener {
    private static final String TAG = "anducal.gl";

    interface Sink {
        /** GL thread: ROI mean of one frame (0..255) */
        void onGlFrame(long ts, float r, float g, float b, float sat);
    }

    static final long PREVIEW_NS = 30_000_000L;

    private final HandlerThread thread = new HandlerThread("gl");
    private Handler h;
    private final GlRoi gl = new GlRoi();
    private volatile boolean ok;
    private EGLSurface win = EGL14.EGL_NO_SURFACE;
    private int winW, winH;

    private static final class Stream {
        SurfaceTexture st;
        Surface surface;
        int tex, w, h;
    }
    private final List<Stream> streams = new ArrayList<>();
    private Stream cur;
    private final float[] texM = new float[16];
    private long lastTs, lastPreviewTs;

    volatile Sink sink;                 // null: no ROI read-back
    volatile float roiFrac = 0.4f;
    volatile boolean matrixRotates = true;
    volatile int bufW, bufH;            // size of the current stream
    volatile long frames, duplicates;

    private final GlRoi.Sink roiSink = (ts, r, g, b, sat) -> {
        Sink s = sink;
        if (s != null) s.onGlFrame(ts, r, g, b, sat);
    };

    void start() {
        thread.start();
        h = new Handler(thread.getLooper());
        h.post(() -> {
            try {
                gl.init();
                ok = true;
            } catch (RuntimeException e) {
                Log.e(TAG, "GL init", e);
            }
        });
    }

    boolean ok() { return ok; }

    private void runSync(Runnable r) {
        final CountDownLatch done = new CountDownLatch(1);
        h.post(() -> { try { r.run(); } finally { done.countDown(); } });
        try { done.await(2, TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
    }

    /** a new camera output surface of this size; frames of earlier surfaces are ignored from now on */
    Surface newCameraSurface(int w, int hgt) {
        final Surface[] out = new Surface[1];
        runSync(() -> {
            if (!ok) return;
            if (gl.pending() > 0) gl.flush(roiSink);
            Stream s = new Stream();
            s.tex = gl.newOesTexture();
            s.st = new SurfaceTexture(s.tex);
            s.st.setDefaultBufferSize(w, hgt);
            s.st.setOnFrameAvailableListener(this, h);
            s.surface = new Surface(s.st);
            s.w = w; s.h = hgt;
            streams.add(s);
            cur = s;
            bufW = w; bufH = hgt;
            lastTs = 0;
            out[0] = s.surface;
        });
        return out[0];
    }

    /** release a camera surface (after its session is closed) */
    void releaseSurface(Surface surface) {
        if (surface == null || h == null) return;
        h.post(() -> {
            for (int i = 0; i < streams.size(); i++) {
                Stream s = streams.get(i);
                if (s.surface != surface) continue;
                if (s == cur) {
                    if (gl.pending() > 0) gl.flush(roiSink);
                    cur = null;
                }
                s.st.setOnFrameAvailableListener(null);
                s.st.release();
                s.surface.release();
                gl.deleteTexture(s.tex);
                streams.remove(i);
                return;
            }
        });
    }

    /** hand out the ROI values still waiting for a read-back */
    void flush() {
        if (h != null) h.post(() -> { if (ok && gl.pending() > 0) gl.flush(roiSink); });
    }

    void release() {
        if (h == null) return;
        h.post(() -> {
            for (Stream s : streams) {
                s.st.setOnFrameAvailableListener(null);
                s.st.release();
                s.surface.release();
            }
            streams.clear();
            cur = null;
            if (win != EGL14.EGL_NO_SURFACE) {
                EGL14.eglMakeCurrent(gl.dpy, gl.pbuf, gl.pbuf, gl.ctx);
                EGL14.eglDestroySurface(gl.dpy, win);
                win = EGL14.EGL_NO_SURFACE;
            }
            gl.release();
            ok = false;
        });
        thread.quitSafely();
    }

    /** the preview window (null when it goes away); blocks, so the surface is not used after surfaceDestroyed() */
    void setPreviewSurface(Surface s, int w, int hgt) {
        if (h == null) return;
        runSync(() -> {
            if (!ok) return;
            if (win != EGL14.EGL_NO_SURFACE) {
                EGL14.eglMakeCurrent(gl.dpy, gl.pbuf, gl.pbuf, gl.ctx);
                EGL14.eglDestroySurface(gl.dpy, win);
                win = EGL14.EGL_NO_SURFACE;
            }
            if (s != null && s.isValid()) {
                try {
                    win = EGL14.eglCreateWindowSurface(gl.dpy, gl.config, s, new int[] { EGL14.EGL_NONE }, 0);
                    winW = w; winH = hgt;
                    EGL14.eglMakeCurrent(gl.dpy, win, win, gl.ctx);
                    EGL14.eglSwapInterval(gl.dpy, 0);
                    GLES20.glClearColor(0f, 0f, 0f, 1f);
                    GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT);
                    EGL14.eglSwapBuffers(gl.dpy, win);
                } catch (RuntimeException e) {
                    Log.w(TAG, "preview surface", e);
                    win = EGL14.EGL_NO_SURFACE;
                }
                EGL14.eglMakeCurrent(gl.dpy, gl.pbuf, gl.pbuf, gl.ctx);
            }
        });
    }

    @Override
    public void onFrameAvailable(SurfaceTexture surfaceTexture) {
        Stream s = cur;
        try {
            surfaceTexture.updateTexImage();
        } catch (RuntimeException e) {
            return;
        }
        if (s == null || surfaceTexture != s.st) return;
        long ts = s.st.getTimestamp();
        if (ts == lastTs) { duplicates++; return; }
        lastTs = ts;
        frames++;
        s.st.getTransformMatrix(texM);
        matrixRotates = GlRoi.matrixRotates(texM);
        if (sink != null) gl.roi(s.tex, texM, s.w, s.h, roiFrac, ts, roiSink);
        if (win != EGL14.EGL_NO_SURFACE && Math.abs(ts - lastPreviewTs) >= PREVIEW_NS) {
            lastPreviewTs = ts;
            drawPreview(s);
        }
    }

    private void drawPreview(Stream s) {
        if (!EGL14.eglMakeCurrent(gl.dpy, win, win, gl.ctx)) return;
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, 0);
        GLES20.glViewport(0, 0, winW, winH);
        GLES20.glClearColor(0f, 0f, 0f, 1f);
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT);
        // the matrix already turns the frame upright (the camera sets the rotation on its buffers)
        int fw = matrixRotates ? s.h : s.w, fh = matrixRotates ? s.w : s.h;
        float[] r = cropRect(winW, winH, fw, fh);
        GLES20.glViewport(Math.round(r[0]), Math.round(winH - r[1] - r[3]), Math.round(r[2]), Math.round(r[3]));
        gl.drawQuad(s.tex, texM, new float[] { -1, -1, 0, 0,  1, -1, 1, 0,  -1, 1, 0, 1,  1, 1, 1, 1 });
        EGL14.eglSwapBuffers(gl.dpy, win);
        EGL14.eglMakeCurrent(gl.dpy, gl.pbuf, gl.pbuf, gl.ctx);
    }

    /** where a fw x fh frame is drawn in a w x h view, centre-cropped (x, y from the top-left, width, height) */
    static float[] cropRect(int w, int hgt, int fw, int fh) {
        float sc = Math.max(w / (float) fw, hgt / (float) fh);
        float pw = fw * sc, ph = fh * sc;
        return new float[] { (w - pw) / 2f, (hgt - ph) / 2f, pw, ph };
    }
}
