// Look of the app: dark theme colours, type scale, spacing, and small view builders.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.TextView;

final class Ui {
    // colours
    static final int BG = 0xFF0E1014;
    static final int SURFACE = 0xFF171A20;
    static final int SURFACE2 = 0xFF20242C;
    static final int OUTLINE = 0xFF2C313B;
    static final int TEXT = 0xFFECEFF4;
    static final int TEXT2 = 0xFFA4ACB9;
    static final int TEXT3 = 0xFF6F7786;
    static final int ACCENT = 0xFFFFB547;
    static final int ON_ACCENT = 0xFF221600;
    static final int GOOD = 0xFF4CC38A;
    static final int BAD = 0xFFF0616D;
    static final int INFO = 0xFF6AA8F7;
    static final int WARN = 0xFFF5C451;

    static final Typeface MEDIUM = Typeface.create("sans-serif-medium", Typeface.NORMAL);
    static final Typeface REGULAR = Typeface.create("sans-serif", Typeface.NORMAL);
    static final Typeface MONO = Typeface.create("monospace", Typeface.NORMAL);

    private Ui() { }

    static int dp(Context c, float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, c.getResources().getDisplayMetrics()));
    }

    static int alpha(int color, float a) {
        return (color & 0x00FFFFFF) | (Math.round(a * 255) << 24);
    }

    static TextView text(Context c, String s, float sp, int color, Typeface tf) {
        TextView t = new TextView(c);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        t.setTypeface(tf);
        t.setIncludeFontPadding(true);
        return t;
    }

    static TextView display(Context c, String s) {
        TextView t = text(c, s, 26, TEXT, MEDIUM);
        t.setLineSpacing(0, 1.05f);
        return t;
    }
    static TextView headline(Context c, String s) {
        TextView t = text(c, s, 21, TEXT, MEDIUM);
        t.setLineSpacing(0, 1.1f);
        return t;
    }
    static TextView title(Context c, String s) { return text(c, s, 17, TEXT, MEDIUM); }
    static TextView body(Context c, String s) {
        TextView t = text(c, s, 15, TEXT2, REGULAR);
        t.setLineSpacing(0, 1.15f);
        return t;
    }
    static TextView small(Context c, String s) { return text(c, s, 13, TEXT3, REGULAR); }
    static TextView overline(Context c, String s) {
        TextView t = text(c, s.toUpperCase(java.util.Locale.ROOT), 12, TEXT3, MEDIUM);
        t.setLetterSpacing(0.08f);
        return t;
    }
    static TextView mono(Context c, String s) { return text(c, s, 13, TEXT2, MONO); }

    static GradientDrawable round(int color, float radiusPx) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(radiusPx);
        return d;
    }

    static GradientDrawable round(int color, float radiusPx, int stroke, int strokeColor) {
        GradientDrawable d = round(color, radiusPx);
        d.setStroke(stroke, strokeColor);
        return d;
    }

    static Drawable ripple(Drawable content, int rippleColor, float radiusPx) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), content, round(Color.WHITE, radiusPx));
    }

    static LinearLayout vbox(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    static LinearLayout hbox(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    static LinearLayout card(Context c) {
        LinearLayout l = vbox(c);
        int p = dp(c, 16);
        l.setPadding(p, p, p, p);
        l.setBackground(round(SURFACE, dp(c, 18)));
        return l;
    }

    static void clickable(View v, View.OnClickListener l, int bg, float radius) {
        v.setBackground(ripple(round(bg, radius), alpha(Color.WHITE, 0.12f), radius));
        v.setOnClickListener(l);
        v.setClickable(true);
        v.setFocusable(true);
    }

    enum Kind { PRIMARY, TONAL, OUTLINE, DANGER }

    static TextView button(Context c, String s, Kind k, View.OnClickListener l) {
        TextView b = text(c, s, 15, TEXT, MEDIUM);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(dp(c, 48));
        int ph = dp(c, 20);
        b.setPadding(ph, dp(c, 10), ph, dp(c, 10));
        b.setSingleLine(true);
        b.setEllipsize(TextUtils.TruncateAt.END);
        float r = dp(c, 24);
        switch (k) {
            case PRIMARY:
                b.setTextColor(ON_ACCENT);
                b.setBackground(ripple(round(ACCENT, r), alpha(Color.BLACK, 0.18f), r));
                break;
            case DANGER:
                b.setTextColor(0xFF2A0508);
                b.setBackground(ripple(round(BAD, r), alpha(Color.BLACK, 0.18f), r));
                break;
            case OUTLINE:
                b.setTextColor(TEXT);
                b.setBackground(ripple(round(Color.TRANSPARENT, r, dp(c, 1), OUTLINE), alpha(Color.WHITE, 0.12f), r));
                break;
            default:
                b.setTextColor(TEXT);
                b.setBackground(ripple(round(SURFACE2, r), alpha(Color.WHITE, 0.12f), r));
        }
        b.setOnClickListener(l);
        return b;
    }

    static TextView chip(Context c, String s, int fg) {
        TextView t = text(c, s, 12, fg, MEDIUM);
        int ph = dp(c, 10), pv = dp(c, 4);
        t.setPadding(ph, pv, ph, pv);
        t.setBackground(round(alpha(fg, 0.14f), dp(c, 12)));
        t.setSingleLine(true);
        return t;
    }

    static void setChip(TextView t, String s, int fg) {
        t.setText(s);
        t.setTextColor(fg);
        t.setBackground(round(alpha(fg, 0.14f), Ui.dp(t.getContext(), 12)));
    }

    /** a round badge with a number or a short text */
    static TextView badge(Context c, String s, int fg, int bg) {
        TextView t = text(c, s, 13, fg, MEDIUM);
        t.setGravity(Gravity.CENTER);
        int d = dp(c, 28);
        t.setMinWidth(d);
        t.setMinHeight(d);
        t.setPadding(dp(c, 6), 0, dp(c, 6), 0);
        t.setBackground(round(bg, d / 2f));
        return t;
    }

    static View space(Context c, int dpv) {
        View v = new View(c);
        v.setLayoutParams(new LinearLayout.LayoutParams(dp(c, dpv), dp(c, dpv)));
        return v;
    }

    static View divider(Context c) {
        View v = new View(c);
        v.setBackgroundColor(OUTLINE);
        v.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dp(c, 1) / 2)));
        return v;
    }

    static LinearLayout.LayoutParams lp(int w, int h) { return new LinearLayout.LayoutParams(w, h); }

    static LinearLayout.LayoutParams lpm(Context c, int w, int h, int top) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
        p.topMargin = dp(c, top);
        return p;
    }

    static LinearLayout.LayoutParams weight(float w) {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, w);
    }

    /** a thin rounded progress bar */
    static final class Bar extends View {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final RectF r = new RectF();
        private float frac;
        private int color = ACCENT;

        Bar(Context c) { super(c); }

        void set(float f, int col) {
            frac = Math.max(0, Math.min(1, f));
            color = col;
            invalidate();
        }

        @Override protected void onDraw(Canvas c) {
            float h = getHeight(), w = getWidth();
            p.setColor(SURFACE2);
            r.set(0, 0, w, h);
            c.drawRoundRect(r, h / 2, h / 2, p);
            if (frac > 0) {
                p.setColor(color);
                r.set(0, 0, Math.max(h, w * frac), h);
                c.drawRoundRect(r, h / 2, h / 2, p);
            }
        }
    }
}
