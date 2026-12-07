// Live graph of the last seconds: the brightest channel of the ROI as a fraction of the
// camera's range (Frame.peak), with the clipping level marked.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.DashPathEffect;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Shader;
import android.view.View;

import java.util.Locale;

final class GraphView extends View {
    static final long WINDOW_NS = 4_000_000_000L;
    private final Paint line = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint grid = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint clip = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint label = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path path = new Path(), area = new Path();
    private final long[] t = new long[LiveFrames.RING];
    private final float[] v = new float[LiveFrames.RING];
    LiveFrames live;
    private int lastH;

    GraphView(Context c) {
        super(c);
        line.setColor(Ui.ACCENT);
        line.setStyle(Paint.Style.STROKE);
        line.setStrokeWidth(Ui.dp(c, 2));
        line.setStrokeJoin(Paint.Join.ROUND);
        fill.setStyle(Paint.Style.FILL);
        grid.setColor(Ui.OUTLINE);
        grid.setStrokeWidth(Math.max(1, Ui.dp(c, 1) / 2f));
        clip.setColor(Ui.BAD);
        clip.setStrokeWidth(Ui.dp(c, 1));
        clip.setPathEffect(new DashPathEffect(new float[] { Ui.dp(c, 4), Ui.dp(c, 4) }, 0));
        label.setColor(Ui.TEXT3);
        label.setTextSize(Ui.dp(c, 11));
        label.setTypeface(Ui.REGULAR);
    }

    private float y(float val, int h, float pad) {
        return h - pad - Math.max(0, Math.min(1.05f, val)) * (h - 2 * pad);
    }

    @Override
    protected void onDraw(Canvas c) {
        int w = getWidth(), h = getHeight();
        float pad = Ui.dp(getContext(), 8);
        if (h != lastH) {
            fill.setShader(new LinearGradient(0, 0, 0, h, Ui.alpha(Ui.ACCENT, 0.28f), Ui.alpha(Ui.ACCENT, 0f),
                Shader.TileMode.CLAMP));
            lastH = h;
        }
        for (float g : new float[] { 0f, 0.5f }) c.drawLine(0, y(g, h, pad), w, y(g, h, pad), grid);
        float yc = y(0.95f, h, pad);
        c.drawLine(0, yc, w, yc, clip);
        c.drawText("clip", w - label.measureText("clip") - pad, yc - Ui.dp(getContext(), 4), label);
        LiveFrames l = live;
        if (l == null) return;
        int n = l.window(WINDOW_NS, t, v);
        if (n < 2) {
            c.drawText("waiting for frames", pad, h / 2f, label);
            return;
        }
        long end = t[n - 1];
        path.reset();
        area.reset();
        for (int i = 0; i < n; i++) {
            float x = w - (end - t[i]) / (float) WINDOW_NS * w;
            float yy = y(v[i], h, pad);
            if (i == 0) { path.moveTo(x, yy); area.moveTo(x, h); area.lineTo(x, yy); }
            else { path.lineTo(x, yy); area.lineTo(x, yy); }
        }
        area.lineTo(w, h);
        area.close();
        c.drawPath(area, fill);
        c.drawPath(path, line);
        String s = String.format(Locale.ROOT, "%.0f %%", v[n - 1] * 100);
        label.setColor(Ui.TEXT2);
        c.drawText(s, pad, h - pad, label);
        label.setColor(Ui.TEXT3);
    }
}
