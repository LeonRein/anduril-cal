// Live camera preview (rounded, centre-cropped) with the ROI square and a mode label.
// The camera's GL thread draws into the TextureView's surface.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Outline;
import android.graphics.Paint;
import android.graphics.SurfaceTexture;
import android.view.Gravity;
import android.view.Surface;
import android.view.TextureView;
import android.view.View;
import android.view.ViewOutlineProvider;
import android.widget.FrameLayout;
import android.widget.TextView;

final class PreviewView extends FrameLayout implements TextureView.SurfaceTextureListener {
    private final TextureView tv;
    private final Overlay overlay;
    final TextView modeChip, valueChip, lightChip;
    private CameraController cam;
    private Surface surface;
    private int sw, sh;

    PreviewView(Context c) {
        super(c);
        setBackgroundColor(0xFF000000);
        final float r = Ui.dp(c, 18);
        setOutlineProvider(new ViewOutlineProvider() {
            @Override public void getOutline(View v, Outline o) { o.setRoundRect(0, 0, v.getWidth(), v.getHeight(), r); }
        });
        setClipToOutline(true);
        tv = new TextureView(c);
        tv.setSurfaceTextureListener(this);
        addView(tv, new LayoutParams(-1, -1));
        overlay = new Overlay(c);
        addView(overlay, new LayoutParams(-1, -1));
        int m = Ui.dp(c, 10);
        modeChip = chip(c);
        LayoutParams lp = new LayoutParams(-2, -2, Gravity.TOP | Gravity.START);
        lp.setMargins(m, m, m, m);
        addView(modeChip, lp);
        valueChip = chip(c);
        valueChip.setTypeface(Ui.MONO);
        LayoutParams lp2 = new LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.START);
        lp2.setMargins(m, m, m, m);
        addView(valueChip, lp2);
        lightChip = chip(c);
        LayoutParams lp3 = new LayoutParams(-2, -2, Gravity.TOP | Gravity.END);
        lp3.setMargins(m, m, m, m);
        addView(lightChip, lp3);
    }

    /** the light ON / OFF dot (null: hidden) */
    void setLight(Boolean on) {
        if (on == null) { lightChip.setVisibility(GONE); return; }
        lightChip.setVisibility(VISIBLE);
        lightChip.setText(on ? "\u25cf  Light on" : "\u25cb  Light off");
        lightChip.setTextColor(on ? Ui.GOOD : Ui.TEXT2);
    }

    private static TextView chip(Context c) {
        TextView t = Ui.text(c, "", 12, Ui.TEXT, Ui.MEDIUM);
        int ph = Ui.dp(c, 10), pv = Ui.dp(c, 5);
        t.setPadding(ph, pv, ph, pv);
        t.setBackground(Ui.round(0xB0000000, Ui.dp(c, 12)));
        t.setVisibility(GONE);
        return t;
    }

    void setCamera(CameraController c) {
        if (cam == c) return;
        if (cam != null && surface != null) cam.setPreviewSurface(null, 0, 0);
        cam = c;
        if (cam != null && surface != null) cam.setPreviewSurface(surface, sw, sh);
        overlay.invalidate();
    }

    void refresh(String mode, String values) {
        modeChip.setText(mode);
        modeChip.setVisibility(mode == null || mode.isEmpty() ? GONE : VISIBLE);
        valueChip.setText(values);
        valueChip.setVisibility(values == null || values.isEmpty() ? GONE : VISIBLE);
        overlay.invalidate();
    }

    @Override public void onSurfaceTextureAvailable(SurfaceTexture st, int w, int h) {
        surface = new Surface(st);
        sw = w; sh = h;
        if (cam != null) cam.setPreviewSurface(surface, w, h);
    }

    @Override public void onSurfaceTextureSizeChanged(SurfaceTexture st, int w, int h) {
        sw = w; sh = h;
        if (cam != null && surface != null) cam.setPreviewSurface(surface, w, h);
    }

    @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture st) {
        if (cam != null) cam.setPreviewSurface(null, 0, 0);
        if (surface != null) surface.release();
        surface = null;
        return true;
    }

    @Override public void onSurfaceTextureUpdated(SurfaceTexture st) { }

    /** the ROI square (corner marks) where the camera measures */
    private final class Overlay extends View {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint shade = new Paint();

        Overlay(Context c) {
            super(c);
            p.setColor(Ui.ACCENT);
            p.setStyle(Paint.Style.STROKE);
            p.setStrokeWidth(Ui.dp(c, 2.5f));
            p.setStrokeCap(Paint.Cap.ROUND);
            shade.setColor(0x40000000);
        }

        @Override protected void onDraw(Canvas c) {
            CameraController cc = cam;
            if (cc == null) return;
            int[] fs = cc.previewShownSize();
            if (fs[0] <= 0 || fs[1] <= 0) return;
            float[] r = FrameProcessor.cropRect(getWidth(), getHeight(), fs[0], fs[1]);
            float scale = r[2] / fs[0];
            float side = cc.roiFraction() * Math.min(fs[0], fs[1]) * scale;
            float cx = r[0] + r[2] / 2f, cy = r[1] + r[3] / 2f;
            float x0 = cx - side / 2, y0 = cy - side / 2, x1 = cx + side / 2, y1 = cy + side / 2;
            // dim outside the ROI
            c.drawRect(0, 0, getWidth(), y0, shade);
            c.drawRect(0, y1, getWidth(), getHeight(), shade);
            c.drawRect(0, y0, x0, y1, shade);
            c.drawRect(x1, y0, getWidth(), y1, shade);
            float k = Math.min(side / 4, Ui.dp(getContext(), 22));
            c.drawLine(x0, y0, x0 + k, y0, p); c.drawLine(x0, y0, x0, y0 + k, p);
            c.drawLine(x1, y0, x1 - k, y0, p); c.drawLine(x1, y0, x1, y0 + k, p);
            c.drawLine(x0, y1, x0 + k, y1, p); c.drawLine(x0, y1, x0, y1 - k, p);
            c.drawLine(x1, y1, x1 - k, y1, p); c.drawLine(x1, y1, x1, y1 - k, p);
        }
    }
}
