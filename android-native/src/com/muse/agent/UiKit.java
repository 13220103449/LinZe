package com.muse.agent;

import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;

/** Shared native design tokens and edge-to-edge WindowInsets helper. */
public class UiKit {
    public static final int BG = Color.parseColor("#F4F5F7");
    public static final int PANEL = Color.parseColor("#FFFFFF");
    public static final int LINE = Color.parseColor("#E5E7EB");
    public static final int TEXT = Color.parseColor("#111214");
    public static final int SUB = Color.parseColor("#6B7280");
    public static final int ACCENT = Color.parseColor("#2563EB");
    public static final int ACCENT_SOFT = Color.parseColor("#DBEAFE");
    public static final int OK = Color.parseColor("#16A34A");
    public static final int DANGER = Color.parseColor("#DC2626");

    public static int dp(Context ctx, int v) {
        return Math.round(v * ctx.getResources().getDisplayMetrics().density);
    }

    public static GradientDrawable round(Context ctx, int fill, int radiusDp, int strokeColor, int strokePx) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(dp(ctx, radiusDp));
        if (strokePx > 0) d.setStroke(strokePx, strokeColor);
        return d;
    }

    public static void applyEdgeToEdge(Activity act, View root, int bgColor, boolean lightBars) {
        Window w = act.getWindow();
        w.setStatusBarColor(bgColor);
        w.setNavigationBarColor(bgColor);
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
