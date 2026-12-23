package com.muse.agent;

import android.app.Activity;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;

/** Modern 2026 native design tokens, rounded/ripple helpers, and edge-to-edge WindowInsets. */
public class UiKit {
    public static final int BG = Color.parseColor("#F7F8FA");
    public static final int PANEL = Color.parseColor("#FFFFFF");
    public static final int SUBTLE = Color.parseColor("#F1F3F6");
    public static final int LINE = Color.parseColor("#E6EAF0");
    public static final int TEXT = Color.parseColor("#0F172A");
    public static final int SUB = Color.parseColor("#64748B");
    public static final int MUTED = Color.parseColor("#94A3B8");

    public static final int ACCENT = Color.parseColor("#2563EB");
    public static final int ACCENT_DARK = Color.parseColor("#1D4ED8");
    public static final int ACCENT_SOFT = Color.parseColor("#EFF6FF");
    public static final int DARK_SURFACE = Color.parseColor("#111318");
    public static final int DARK_CARD = Color.parseColor("#1E222B");
    public static final int OK = Color.parseColor("#16A34A");
    public static final int OK_SOFT = Color.parseColor("#DCFCE7");
    public static final int WARN = Color.parseColor("#D97706");
    public static final int WARN_SOFT = Color.parseColor("#FEF3C7");
    public static final int DANGER = Color.parseColor("#DC2626");
    public static final int DANGER_SOFT = Color.parseColor("#FEE2E2");
    public static final int PURPLE = Color.parseColor("#7C3AED");
    public static final int PURPLE_SOFT = Color.parseColor("#F3E8FF");
    public static final int TEAL = Color.parseColor("#0D9488");
    public static final int TEAL_SOFT = Color.parseColor("#CCFBF1");
    public static final int ROSE = Color.parseColor("#E11D48");
    public static final int ROSE_SOFT = Color.parseColor("#FFE4E6");
    public static final int CODE_BG = Color.parseColor("#0F172A");
    public static final int CODE_TEXT = Color.parseColor("#E2E8F0");

    public static int dp(Context ctx, float v) {
        return Math.round(v * ctx.getResources().getDisplayMetrics().density);
    }

    public static GradientDrawable round(Context ctx, int fill, float radiusDp, int strokeColor, int strokePx) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(dp(ctx, radiusDp));
        if (strokePx > 0) d.setStroke(strokePx, strokeColor);
        return d;
    }

    public static GradientDrawable roundCorners(Context ctx, int fill, float tl, float tr, float br, float bl,
                                                int strokeColor, int strokePx) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadii(new float[]{
                dp(ctx, tl), dp(ctx, tl),
                dp(ctx, tr), dp(ctx, tr),
                dp(ctx, br), dp(ctx, br),
                dp(ctx, bl), dp(ctx, bl)
        });
        if (strokePx > 0) d.setStroke(strokePx, strokeColor);
        return d;
    }

    public static GradientDrawable gradient(Context ctx, int c1, int c2, float radiusDp,
                                            GradientDrawable.Orientation orient) {
        GradientDrawable d = new GradientDrawable(orient, new int[]{c1, c2});
        d.setCornerRadius(dp(ctx, radiusDp));
        return d;
    }

    public static RippleDrawable ripple(Context ctx, int fill, float radiusDp, int strokeColor, int strokePx) {
        GradientDrawable bg = round(ctx, fill, radiusDp, strokeColor, strokePx);
        GradientDrawable mask = round(ctx, Color.WHITE, radiusDp, 0, 0);
        return new RippleDrawable(ColorStateList.valueOf(Color.parseColor("#180F172A")), bg, mask);
    }

    public static RippleDrawable darkRipple(Context ctx, int fill, float radiusDp) {
        GradientDrawable bg = round(ctx, fill, radiusDp, 0, 0);
        GradientDrawable mask = round(ctx, Color.WHITE, radiusDp, 0, 0);
        return new RippleDrawable(ColorStateList.valueOf(Color.parseColor("#33FFFFFF")), bg, mask);
    }

    public static void applyEdgeToEdge(Activity act, View root, int bgColor, boolean lightBars) {
        Window w = act.getWindow();
        w.setStatusBarColor(bgColor);
        w.setNavigationBarColor(lightBars ? PANEL : bgColor);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            View decor = w.getDecorView();
            int f = decor.getSystemUiVisibility();
            if (lightBars) f |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
            else f &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                if (lightBars) f |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                else f &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            }
            decor.setSystemUiVisibility(f);
        }
        root.setBackgroundColor(bgColor);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int top, bottom, left, right;
            if (Build.VERSION.SDK_INT >= 30) {
                Insets b = insets.getInsets(
                        WindowInsets.Type.systemBars()
                                | WindowInsets.Type.displayCutout()
                                | WindowInsets.Type.ime());
                top = b.top; bottom = b.bottom; left = b.left; right = b.right;
            } else {
                top = insets.getSystemWindowInsetTop();
                bottom = insets.getSystemWindowInsetBottom();
                left = insets.getSystemWindowInsetLeft();
                right = insets.getSystemWindowInsetRight();
            }
            v.setPadding(left, top, right, bottom);
            return insets;
        });
    }
}
