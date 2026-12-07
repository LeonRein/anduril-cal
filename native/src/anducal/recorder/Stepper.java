// The user's actions of a run as a row: [3C] Start -> [1C] Main LED (dim) -> [✓] Done.
// SPDX-License-Identifier: GPL-3.0-or-later
package anducal.recorder;

import android.content.Context;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;

final class Stepper extends HorizontalScrollView {
    static final int PENDING = 0, CURRENT = 1, DONE = 2;

    private final List<TextView> badges = new ArrayList<>();
    private final List<TextView> labels = new ArrayList<>();
    private final List<View> links = new ArrayList<>();
    private final boolean compact;

    Stepper(Context c, List<RunActions.Action> actions, boolean compact) {
        super(c);
        this.compact = compact;
        setHorizontalScrollBarEnabled(false);
        setOverScrollMode(OVER_SCROLL_NEVER);
        LinearLayout row = Ui.hbox(c);
        row.setGravity(Gravity.TOP);
        int n = actions.size() + 1;
        for (int i = 0; i < n; i++) {
            boolean last = i == n - 1;
            String b = last ? "✓" : actions.get(i).button;
            String l = last ? "Done" : actions.get(i).label;
            if (i > 0) {
                View link = new View(c);
                link.setBackgroundColor(Ui.OUTLINE);
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(Ui.dp(c, compact ? 14 : 18), Ui.dp(c, 2));
                lp.topMargin = Ui.dp(c, compact ? 15 : 19);
                lp.leftMargin = lp.rightMargin = Ui.dp(c, 2);
                row.addView(link, lp);
                links.add(link);
            }
            LinearLayout item = Ui.vbox(c);
            item.setGravity(Gravity.CENTER_HORIZONTAL);
            TextView badge = Ui.text(c, b, compact ? 14 : 17, Ui.TEXT2, Ui.MEDIUM);
            badge.setGravity(Gravity.CENTER);
            item.addView(badge, new LinearLayout.LayoutParams(Ui.dp(c, compact ? 44 : 54), Ui.dp(c, compact ? 32 : 40)));
            TextView label = Ui.text(c, l, compact ? 11 : 12, Ui.TEXT3, Ui.REGULAR);
            label.setGravity(Gravity.CENTER_HORIZONTAL);
            label.setMaxLines(2);
            label.setEllipsize(TextUtils.TruncateAt.END);
            LinearLayout.LayoutParams llp = new LinearLayout.LayoutParams(Ui.dp(c, compact ? 72 : 84), -2);
            llp.topMargin = Ui.dp(c, 4);
            item.addView(label, llp);
            row.addView(item);
            badges.add(badge);
            labels.add(label);
        }
        addView(row);
        for (int i = 0; i < n; i++) set(i, PENDING);
    }

    int size() { return badges.size(); }

    void set(int i, int state) {
        if (i < 0 || i >= badges.size()) return;
        TextView b = badges.get(i), l = labels.get(i);
        float r = Ui.dp(getContext(), compact ? 10 : 12);
        switch (state) {
            case CURRENT:
                b.setBackground(Ui.round(Ui.ACCENT, r));
                b.setTextColor(Ui.ON_ACCENT);
                l.setTextColor(Ui.TEXT);
                break;
            case DONE:
                b.setBackground(Ui.round(Ui.alpha(Ui.GOOD, 0.18f), r));
                b.setTextColor(Ui.GOOD);
                l.setTextColor(Ui.TEXT3);
                break;
            default:
                b.setBackground(Ui.round(Ui.SURFACE2, r));
                b.setTextColor(Ui.TEXT2);
                l.setTextColor(Ui.TEXT3);
        }
        if (i > 0) links.get(i - 1).setBackgroundColor(state == PENDING ? Ui.OUTLINE : Ui.alpha(Ui.GOOD, 0.5f));
    }
}
