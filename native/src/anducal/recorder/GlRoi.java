// GL helper: an EGL context with an offscreen pbuffer, and the ROI read-back used for
// frames that arrive as GL textures (high-speed preview, decoded video).
// SPDX-License-Identifier: GPL-3.0-or-later
//
// For every frame, the ROI (a centred square, `roiFrac` of the frame's short side) is drawn
// into an N x N tile of an offscreen framebuffer; K tiles side by side are read back at once
// (one glReadPixels per K frames). The tile mean is the frame's R, G, B (0..255 as the camera
// delivers them); sat = fraction of tile pixels with a channel >= CLIP.
// All methods must be called on the thread that called init().
package anducal.recorder;

import android.opengl.EGL14;
import android.opengl.EGLConfig;
import android.opengl.EGLContext;
import android.opengl.EGLDisplay;
import android.opengl.EGLSurface;
import android.opengl.GLES11Ext;
import android.opengl.GLES20;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;

final class GlRoi {

    interface Sink {
        void roi(long ts, float r, float g, float b, float sat);
    }

    static final int N = 64;            // ROI is sampled into N x N pixels
    static final int K = 8;             // frames per read-back
    static final int CLIP = 250;        // a channel at or above this counts as clipped

    EGLDisplay dpy = EGL14.EGL_NO_DISPLAY;
    EGLContext ctx = EGL14.EGL_NO_CONTEXT;
    EGLConfig config;
    EGLSurface pbuf = EGL14.EGL_NO_SURFACE;
    private int fbo, fboTex, prog, aPos, aUv, uTexM;
    private final ByteBuffer pix = ByteBuffer.allocateDirect(K * N * N * 4).order(ByteOrder.nativeOrder());
    private final byte[] pixArr = new byte[K * N * N * 4];
    private final long[] pendTs = new long[K];
    private int pend;
    private final float[] q = new float[16];
    private final FloatBuffer quad = ByteBuffer.allocateDirect(16 * 4).order(ByteOrder.nativeOrder()).asFloatBuffer();

    void init() {
        dpy = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY);
        int[] v = new int[2];
        if (!EGL14.eglInitialize(dpy, v, 0, v, 1)) throw new RuntimeException("eglInitialize");
        int[] attr = {
            EGL14.EGL_RED_SIZE, 8, EGL14.EGL_GREEN_SIZE, 8, EGL14.EGL_BLUE_SIZE, 8, EGL14.EGL_ALPHA_SIZE, 8,
            EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
            EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT | EGL14.EGL_WINDOW_BIT,
            EGL14.EGL_NONE };
        EGLConfig[] cfgs = new EGLConfig[1];
        int[] n = new int[1];
        if (!EGL14.eglChooseConfig(dpy, attr, 0, cfgs, 0, 1, n, 0) || n[0] < 1)
            throw new RuntimeException("eglChooseConfig");
        config = cfgs[0];
        ctx = EGL14.eglCreateContext(dpy, config, EGL14.EGL_NO_CONTEXT,
            new int[] { EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE }, 0);
        pbuf = EGL14.eglCreatePbufferSurface(dpy, config,
            new int[] { EGL14.EGL_WIDTH, N, EGL14.EGL_HEIGHT, N, EGL14.EGL_NONE }, 0);
        if (!EGL14.eglMakeCurrent(dpy, pbuf, pbuf, ctx)) throw new RuntimeException("eglMakeCurrent");

        int[] t = new int[1];
        GLES20.glGenTextures(1, t, 0);
        fboTex = t[0];
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, fboTex);
        GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES20.GL_RGBA, K * N, N, 0,
            GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, null);
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_NEAREST);
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_NEAREST);
        GLES20.glGenFramebuffers(1, t, 0);
        fbo = t[0];
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo);
        GLES20.glFramebufferTexture2D(GLES20.GL_FRAMEBUFFER, GLES20.GL_COLOR_ATTACHMENT0,
            GLES20.GL_TEXTURE_2D, fboTex, 0);
        if (GLES20.glCheckFramebufferStatus(GLES20.GL_FRAMEBUFFER) != GLES20.GL_FRAMEBUFFER_COMPLETE)
            throw new RuntimeException("framebuffer incomplete");
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, 0);

        prog = program(
            "attribute vec2 aPos;\n" +
            "attribute vec2 aUv;\n" +
            "uniform mat4 uTexM;\n" +
            "varying vec2 vUv;\n" +
            "void main() {\n" +
            "  gl_Position = vec4(aPos, 0.0, 1.0);\n" +
            "  vUv = (uTexM * vec4(aUv, 0.0, 1.0)).xy;\n" +
            "}\n",
            "#extension GL_OES_EGL_image_external : require\n" +
            "precision mediump float;\n" +
            "uniform samplerExternalOES sTex;\n" +
            "varying vec2 vUv;\n" +
            "void main() { gl_FragColor = texture2D(sTex, vUv); }\n");
        aPos = GLES20.glGetAttribLocation(prog, "aPos");
        aUv = GLES20.glGetAttribLocation(prog, "aUv");
        uTexM = GLES20.glGetUniformLocation(prog, "uTexM");
    }

    int newOesTexture() {
        int[] t = new int[1];
        GLES20.glGenTextures(1, t, 0);
        GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, t[0]);
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR);
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR);
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE);
        GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE);
        return t[0];
    }

    void deleteTexture(int tex) {
        GLES20.glDeleteTextures(1, new int[] { tex }, 0);
    }

    void release() {
        if (dpy == EGL14.EGL_NO_DISPLAY) return;
        EGL14.eglMakeCurrent(dpy, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT);
        if (pbuf != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(dpy, pbuf);
        EGL14.eglDestroyContext(dpy, ctx);
        EGL14.eglTerminate(dpy);
        dpy = EGL14.EGL_NO_DISPLAY;
    }

    private static int shader(int type, String src) {
        int s = GLES20.glCreateShader(type);
        GLES20.glShaderSource(s, src);
        GLES20.glCompileShader(s);
        int[] ok = new int[1];
        GLES20.glGetShaderiv(s, GLES20.GL_COMPILE_STATUS, ok, 0);
        if (ok[0] == 0) throw new RuntimeException("shader: " + GLES20.glGetShaderInfoLog(s));
        return s;
    }

    private static int program(String vs, String fs) {
        int p = GLES20.glCreateProgram();
        GLES20.glAttachShader(p, shader(GLES20.GL_VERTEX_SHADER, vs));
        GLES20.glAttachShader(p, shader(GLES20.GL_FRAGMENT_SHADER, fs));
        GLES20.glLinkProgram(p);
        int[] ok = new int[1];
        GLES20.glGetProgramiv(p, GLES20.GL_LINK_STATUS, ok, 0);
        if (ok[0] == 0) throw new RuntimeException("program: " + GLES20.glGetProgramInfoLog(p));
        return p;
    }

    /** a quad: 4 vertices (x, y, u, v) as a triangle strip: bottom-left, bottom-right, top-left, top-right */
    void drawQuad(int tex, float[] texM, float[] xyuv) {
        quad.clear();
        quad.put(xyuv).position(0);
        GLES20.glUseProgram(prog);
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0);
        GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, tex);
        GLES20.glUniformMatrix4fv(uTexM, 1, false, texM, 0);
        quad.position(0);
        GLES20.glVertexAttribPointer(aPos, 2, GLES20.GL_FLOAT, false, 16, quad);
        GLES20.glEnableVertexAttribArray(aPos);
        quad.position(2);
        GLES20.glVertexAttribPointer(aUv, 2, GLES20.GL_FLOAT, false, 16, quad);
        GLES20.glEnableVertexAttribArray(aUv);
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4);
    }

    /** whether the texture matrix rotates by 90 / 270 degrees (column-major: weight off the diagonal) */
    static boolean matrixRotates(float[] texM) {
        return Math.abs(texM[1]) > Math.abs(texM[0]);
    }

    /** draw the ROI of the current frame into the next tile; reads back (calls sink) every K frames */
    void roi(int tex, float[] texM, int bufW, int bufH, float roiFrac, long ts, Sink sink) {
        boolean rot = matrixRotates(texM);
        float fw = rot ? bufH : bufW, fh = rot ? bufW : bufH;
        float side = roiFrac * Math.min(fw, fh);
        float hw = side / fw / 2f, hh = side / fh / 2f;
        float u0 = 0.5f - hw, u1 = 0.5f + hw, v0 = 0.5f - hh, v1 = 0.5f + hh;
        q[0] = -1; q[1] = -1; q[2] = u0; q[3] = v0;
        q[4] = 1;  q[5] = -1; q[6] = u1; q[7] = v0;
        q[8] = -1; q[9] = 1;  q[10] = u0; q[11] = v1;
        q[12] = 1; q[13] = 1; q[14] = u1; q[15] = v1;
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo);
        GLES20.glViewport(pend * N, 0, N, N);
        drawQuad(tex, texM, q);
        pendTs[pend++] = ts;
        if (pend == K) flush(sink);
    }

    int pending() { return pend; }

    long lastPendingTs() { return pend > 0 ? pendTs[pend - 1] : 0; }

    /** read the pending tiles back and hand them to the sink, in order */
    void flush(Sink sink) {
        if (pend == 0) return;
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, fbo);
        pix.position(0);
        GLES20.glReadPixels(0, 0, K * N, N, GLES20.GL_RGBA, GLES20.GL_UNSIGNED_BYTE, pix);
        pix.position(0);
        pix.get(pixArr);
        final byte[] a = pixArr;
        final int stride = K * N * 4;
        for (int j = 0; j < pend; j++) {
            long sr = 0, sg = 0, sb = 0;
            int clipped = 0;
            for (int y = 0; y < N; y++) {
                int o = y * stride + j * N * 4;
                for (int x = 0; x < N; x++, o += 4) {
                    int r = a[o] & 0xff, g = a[o + 1] & 0xff, b = a[o + 2] & 0xff;
                    sr += r; sg += g; sb += b;
                    if (r >= CLIP || g >= CLIP || b >= CLIP) clipped++;
                }
            }
            float n = N * N;
            sink.roi(pendTs[j], sr / n, sg / n, sb / n, clipped / n);
        }
        pend = 0;
        GLES20.glBindFramebuffer(GLES20.GL_FRAMEBUFFER, 0);
    }
}
