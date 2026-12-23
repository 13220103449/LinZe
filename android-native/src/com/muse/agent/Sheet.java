package com.muse.agent;

import android.app.Dialog;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.view.animation.DecelerateInterpolator;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/**
 * Modern rounded bottom-sheet helper replacing all stock 1998 AlertDialog popups.
 */
public class Sheet {
    public static class Handle {
        public final Dialog dialog;
        public final LinearLayout body;
        public final TextView titleTv;
        Handle(Dialog d, LinearLayout body, TextView titleTv) {
            this.dialog = d;
            this.body = body;
            this.titleTv = titleTv;
        }
        public void dismiss() {
            try { dialog.dismiss(); } catch (Exception ignored) {}
        }
    }

    public static Handle create(Context ctx, String title, String subtitle, boolean dark, boolean tall) {
        Dialog d = new Dialog(ctx);
        d.requestWindowFeature(Window.FEATURE_NO_TITLE);

        int sheetBg = dark ? Color.parseColor("#181B22") : UiKit.PANEL;
        int handleCol = dark ? Color.parseColor("#475569") : Color.parseColor("#D4D8E0");
        int titleCol = dark ? Color.WHITE : UiKit.TEXT;
        int subCol = dark ? Color.parseColor("#94A3B8") : UiKit.SUB;
        int closeBg = dark ? Color.parseColor("#262B36") : UiKit.SUBTLE;
        int closeCol = dark ? Color.parseColor("#CBD5E1") : UiKit.SUB;

        LinearLayout card = new LinearLayout(ctx);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.roundCorners(ctx, sheetBg, 28, 28, 0, 0, 0, 0));
        card.setPadding(UiKit.dp(ctx, 20), UiKit.dp(ctx, 10), UiKit.dp(ctx, 20), UiKit.dp(ctx, 22));

        // Drag handle
        View bar = new View(ctx);
        bar.setBackground(UiKit.round(ctx, handleCol, 3, 0, 0));
        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(UiKit.dp(ctx, 38), UiKit.dp(ctx, 4));
        bp.gravity = Gravity.CENTER_HORIZONTAL;
        bp.bottomMargin = UiKit.dp(ctx, 14);
        card.addView(bar, bp);

        // Header
        LinearLayout head = new LinearLayout(ctx);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout titleWrap = new LinearLayout(ctx);
        titleWrap.setOrientation(LinearLayout.VERTICAL);
        TextView titleTv = new TextView(ctx);
        titleTv.setText(title);
        titleTv.setTextSize(18.5f);
        titleTv.setTypeface(Typeface.DEFAULT_BOLD);
        titleTv.setTextColor(titleCol);
        titleWrap.addView(titleTv);
        if (subtitle != null && !subtitle.isEmpty()) {
            TextView subTv = new TextView(ctx);
            subTv.setText(subtitle);
            subTv.setTextSize(12.5f);
            subTv.setTextColor(subCol);
            subTv.setPadding(0, UiKit.dp(ctx, 2), 0, 0);
            titleWrap.addView(subTv);
        }
        head.addView(titleWrap, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));

        FrameLayout closeBtn = new FrameLayout(ctx);
        closeBtn.setBackground(UiKit.ripple(ctx, closeBg, 18, 0, 0));
        IconView xIco = new IconView(ctx, IconView.Kind.CLOSE, closeCol);
        closeBtn.addView(xIco, new FrameLayout.LayoutParams(UiKit.dp(ctx, 16), UiKit.dp(ctx, 16), Gravity.CENTER));
        closeBtn.setOnClickListener(v -> d.dismiss());
        head.addView(closeBtn, new LinearLayout.LayoutParams(UiKit.dp(ctx, 34), UiKit.dp(ctx, 34)));

        LinearLayout.LayoutParams hp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hp.bottomMargin = UiKit.dp(ctx, 14);
        card.addView(head, hp);

        ScrollView sc = new ScrollView(ctx);
        sc.setVerticalScrollBarEnabled(false);
        LinearLayout body = new LinearLayout(ctx);
        body.setOrientation(LinearLayout.VERTICAL);
        sc.addView(body);

        int maxH = (int) (ctx.getResources().getDisplayMetrics().heightPixels * (tall ? 0.72f : 0.60f));
        if (tall) {
            card.addView(sc, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, maxH));
        } else {
            card.addView(sc, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            card.post(() -> {
                if (sc.getHeight() > maxH) {
                    ViewGroup.LayoutParams lp = sc.getLayoutParams();
                    lp.height = maxH;
                    sc.setLayoutParams(lp);
                }
            });
        }

        d.setContentView(card);
        Window w = d.getWindow();
        if (w != null) {
            w.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            w.setGravity(Gravity.BOTTOM);
            w.setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            w.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
            WindowManager.LayoutParams wlp = w.getAttributes();
            wlp.dimAmount = dark ? 0.6f : 0.42f;
            w.setAttributes(wlp);
        }
        card.setTranslationY(UiKit.dp(ctx, 48));
        card.setAlpha(0.75f);
        d.show();
        card.animate().translationY(0).alpha(1f).setDuration(220)
                .setInterpolator(new DecelerateInterpolator()).start();
        return new Handle(d, body, titleTv);
    }

    public static Handle create(Context ctx, String title, String subtitle) {
        return create(ctx, title, subtitle, false, false);
    }

    public static View row(Context ctx, IconView.Kind kind, int tintBg, int tintFg,
                           String title, String sub, boolean chevron, View.OnClickListener click) {
        LinearLayout row = new LinearLayout(ctx);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackground(UiKit.ripple(ctx, UiKit.BG, 16, UiKit.LINE, 1));
        row.setPadding(UiKit.dp(ctx, 13), UiKit.dp(ctx, 12), UiKit.dp(ctx, 13), UiKit.dp(ctx, 12));
        if (click != null) row.setOnClickListener(click);

        FrameLayout icoBox = new FrameLayout(ctx);
        icoBox.setBackground(UiKit.round(ctx, tintBg, 12, 0, 0));
        IconView iv = new IconView(ctx, kind, tintFg);
        icoBox.addView(iv, new FrameLayout.LayoutParams(UiKit.dp(ctx, 20), UiKit.dp(ctx, 20), Gravity.CENTER));
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(UiKit.dp(ctx, 40), UiKit.dp(ctx, 40));
        ip.rightMargin = UiKit.dp(ctx, 12);
        row.addView(icoBox, ip);

        LinearLayout texts = new LinearLayout(ctx);
        texts.setOrientation(LinearLayout.VERTICAL);
        TextView t = new TextView(ctx);
        t.setText(title);
        t.setTextSize(15);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextColor(UiKit.TEXT);
        texts.addView(t);
        if (sub != null && !sub.isEmpty()) {
            TextView s = new TextView(ctx);
            s.setText(sub);
            s.setTextSize(12.5f);
            s.setTextColor(UiKit.SUB);
            s.setMaxLines(2);
            s.setPadding(0, UiKit.dp(ctx, 2), 0, 0);
            texts.addView(s);
        }
        row.addView(texts, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));

        if (chevron) {
            IconView ch = new IconView(ctx, IconView.Kind.CHEVRON, UiKit.MUTED);
            LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(UiKit.dp(ctx, 18), UiKit.dp(ctx, 18));
            cp.leftMargin = UiKit.dp(ctx, 6);
            row.addView(ch, cp);
        }

        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = UiKit.dp(ctx, 9);
        row.setLayoutParams(lp);
        return row;
    }

    public static EditText input(Context ctx, String hint, boolean password, boolean singleLine) {
        EditText et = new EditText(ctx);
        et.setHint(hint);
        et.setHintTextColor(UiKit.MUTED);
        et.setTextColor(UiKit.TEXT);
        et.setTextSize(14.5f);
        et.setBackground(UiKit.round(ctx, UiKit.SUBTLE, 14, UiKit.LINE, 1));
        et.setPadding(UiKit.dp(ctx, 14), UiKit.dp(ctx, 12), UiKit.dp(ctx, 14), UiKit.dp(ctx, 12));
        et.setSingleLine(singleLine);
        if (!singleLine) {
            et.setMinLines(2);
            et.setMaxLines(5);
            et.setGravity(Gravity.TOP | Gravity.START);
        }
        if (password) {
            et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        }
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = UiKit.dp(ctx, 10);
        et.setLayoutParams(lp);
        return et;
    }

    public static TextView label(Context ctx, String txt) {
        TextView tv = new TextView(ctx);
        tv.setText(txt);
        tv.setTextSize(12.5f);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setTextColor(UiKit.SUB);
        tv.setPadding(UiKit.dp(ctx, 2), UiKit.dp(ctx, 2), 0, UiKit.dp(ctx, 6));
        return tv;
    }

    public static TextView primaryBtn(Context ctx, String text, int fill, int textColor, View.OnClickListener click) {
        TextView b = new TextView(ctx);
        b.setText(text);
        b.setTextSize(15);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(textColor);
        b.setGravity(Gravity.CENTER);
        b.setBackground(fill == UiKit.TEXT || fill == UiKit.ACCENT || fill == UiKit.DANGER
                ? UiKit.darkRipple(ctx, fill, 25)
                : UiKit.ripple(ctx, fill, 25, UiKit.LINE, 1));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, UiKit.dp(ctx, 48));
        lp.topMargin = UiKit.dp(ctx, 4);
        b.setLayoutParams(lp);
        if (click != null) b.setOnClickListener(click);
        return b;
    }

    public static View emptyState(Context ctx, IconView.Kind icon, String title, String desc) {
        LinearLayout box = new LinearLayout(ctx);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setPadding(UiKit.dp(ctx, 16), UiKit.dp(ctx, 26), UiKit.dp(ctx, 16), UiKit.dp(ctx, 22));
        FrameLayout ico = new FrameLayout(ctx);
        ico.setBackground(UiKit.round(ctx, UiKit.SUBTLE, 24, 0, 0));
        ico.addView(new IconView(ctx, icon, UiKit.MUTED),
                new FrameLayout.LayoutParams(UiKit.dp(ctx, 24), UiKit.dp(ctx, 24), Gravity.CENTER));
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(UiKit.dp(ctx, 48), UiKit.dp(ctx, 48));
        ip.bottomMargin = UiKit.dp(ctx, 10);
        box.addView(ico, ip);
        TextView t = new TextView(ctx);
        t.setText(title);
        t.setTextSize(15);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextColor(UiKit.TEXT);
        box.addView(t);
        if (desc != null && !desc.isEmpty()) {
            TextView d = new TextView(ctx);
            d.setText(desc);
            d.setTextSize(12.5f);
            d.setTextColor(UiKit.SUB);
            d.setGravity(Gravity.CENTER);
            d.setPadding(0, UiKit.dp(ctx, 4), 0, 0);
            box.addView(d);
        }
        return box;
    }

    public static void confirm(Context ctx, String title, String message, String actionLabel,
                               boolean danger, Runnable onConfirm) {
        Handle h = create(ctx, title, null);
        TextView msg = new TextView(ctx);
        msg.setText(message);
        msg.setTextSize(14.5f);
        msg.setTextColor(UiKit.SUB);
        msg.setLineSpacing(UiKit.dp(ctx, 3), 1f);
        LinearLayout.LayoutParams mp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        mp.bottomMargin = UiKit.dp(ctx, 16);
        h.body.addView(msg, mp);

        LinearLayout row = new LinearLayout(ctx);
        row.setOrientation(LinearLayout.HORIZONTAL);
        TextView cancel = primaryBtn(ctx, "取消", UiKit.SUBTLE, UiKit.TEXT, v -> h.dismiss());
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(0, UiKit.dp(ctx, 46), 1);
        cp.rightMargin = UiKit.dp(ctx, 10);
        row.addView(cancel, cp);
        TextView ok = primaryBtn(ctx, actionLabel, danger ? UiKit.DANGER : UiKit.ACCENT, Color.WHITE, v -> {
            h.dismiss();
            if (onConfirm != null) onConfirm.run();
        });
        row.addView(ok, new LinearLayout.LayoutParams(0, UiKit.dp(ctx, 46), 1));
        h.body.addView(row);
    }
}
