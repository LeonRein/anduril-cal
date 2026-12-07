// Decodes a recorded high-speed video (MP4) frame by frame into ROI means, on its own thread
// with its own GL context: MediaExtractor + MediaCodec render each frame into a SurfaceTexture,
// GlRoi reads the ROI back. Paced: the next output buffer is released only after the previous
// frame has arrived in the texture, so no frame is skipped.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.graphics.SurfaceTexture;
import android.media.MediaCodec;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;
import android.view.Surface;

import java.nio.ByteBuffer;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;

final class VideoDecoder {
    private static final String TAG = "anducal.decode";

    interface Out {
        /** decode thread: one frame, in order; ptsNs from the container */
        void frame(long ptsNs, float r, float g, float b, float sat);
        /** decode thread: finished (error null) or failed */
        void done(int frames, int missing, String error);
    }

    private final String path;
    private final float roiFrac;
    private final Out out;
    private volatile boolean cancel;

    VideoDecoder(String path, float roiFrac, Out out) {
        this.path = path;
        this.roiFrac = roiFrac;
        this.out = out;
    }

    void start() {
        new Thread(this::run, "decode").start();
    }

    void cancel() { cancel = true; }

    private void run() {
        GlRoi gl = new GlRoi();
        HandlerThread cbThread = new HandlerThread("decode-cb");
        cbThread.start();
        MediaExtractor ex = new MediaExtractor();
        MediaCodec dec = null;
        SurfaceTexture st = null;
        Surface surface = null;
        int frames = 0, missing = 0;
        String error = null;
        try {
            gl.init();
            int tex = gl.newOesTexture();
            st = new SurfaceTexture(tex);
            final Semaphore avail = new Semaphore(0);
            st.setOnFrameAvailableListener(t -> avail.release(), new Handler(cbThread.getLooper()));
            surface = new Surface(st);

            ex.setDataSource(path);
            int track = -1;
            MediaFormat fmt = null;
            for (int i = 0; i < ex.getTrackCount(); i++) {
                MediaFormat f = ex.getTrackFormat(i);
                String mime = f.getString(MediaFormat.KEY_MIME);
                if (mime != null && mime.startsWith("video/")) { track = i; fmt = f; break; }
            }
            if (track < 0) throw new RuntimeException("no video track in " + path);
            ex.selectTrack(track);
            int w = fmt.getInteger(MediaFormat.KEY_WIDTH), hgt = fmt.getInteger(MediaFormat.KEY_HEIGHT);
            st.setDefaultBufferSize(w, hgt);
            dec = MediaCodec.createDecoderByType(fmt.getString(MediaFormat.KEY_MIME));
            dec.configure(fmt, surface, null, 0);
            dec.start();

            final float[] texM = new float[16];
            final GlRoi.Sink sink = out::frame;
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            boolean inputDone = false;
            while (!cancel) {
                if (!inputDone) {
                    int ii = dec.dequeueInputBuffer(5_000);
                    if (ii >= 0) {
                        ByteBuffer buf = dec.getInputBuffer(ii);
                        int n = ex.readSampleData(buf, 0);
                        if (n < 0) {
                            dec.queueInputBuffer(ii, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                            inputDone = true;
                        } else {
                            dec.queueInputBuffer(ii, 0, n, ex.getSampleTime(), 0);
                            ex.advance();
                        }
                    }
                }
                int oi = dec.dequeueOutputBuffer(info, 5_000);
                if (oi >= 0) {
                    boolean render = info.size > 0;
                    dec.releaseOutputBuffer(oi, render);
                    if (render) {
                        if (avail.tryAcquire(1, TimeUnit.SECONDS)) {
                            st.updateTexImage();
                            st.getTransformMatrix(texM);
                            gl.roi(tex, texM, w, hgt, roiFrac, info.presentationTimeUs * 1000L, sink);
                            frames++;
                        } else {
                            missing++;
                            Log.w(TAG, "frame did not arrive, pts " + info.presentationTimeUs);
                        }
                    }
                    if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) break;
                }
            }
            gl.flush(sink);
            if (cancel) error = "cancelled";
        } catch (Exception e) {
            Log.e(TAG, "decode", e);
            error = e.toString();
        } finally {
            try { if (dec != null) { dec.stop(); dec.release(); } } catch (RuntimeException ignored) { }
            ex.release();
            if (surface != null) surface.release();
            if (st != null) st.release();
            gl.release();
            cbThread.quitSafely();
        }
        out.done(frames, missing, error);
    }
}
