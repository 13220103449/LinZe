package com.muse.agent;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.view.View;

/** Hardware-accelerated native voice orb reacting smoothly to live microphone rmsdB. */
public class OrbView extends View {
    public static final int MODE_LISTENING = 0;
    public static final int MODE_THINKING = 1;
    public static final int MODE_SPEAKING = 2;
    public static final int MODE_IDLE = 3;

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint haloPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private float targetLevel = 0f;
    private float smoothLevel = 0f;
    private float phase = 0f;
    private int mode = MODE_LISTENING;

    public OrbView(Context ctx) {
        super(ctx);
        textPaint.setTextAlign(Paint.Align.CENTER);
        textPaint.setTextSize(UiKit.dp(ctx, 42));
    }

    public void setMode(int mode) {
        this.mode = mode;
        invalidate();
    }

    public void setLevel(float lv) {
        this.targetLevel = Math.max(0f, Math.min(1f, lv));
        invalidate();
    }

    @Override
    protected void onDraw(Canvas c) {
        super.onDraw(c);
        float w = getWidth(), h = getHeight();
        float cx = w / 2f, cy = h / 2f;
        float baseR = Math.min(w, h) * 0.27f;

        phase += 0.08f;
        smoothLevel += (targetLevel - smoothLevel) * 0.25f;
        float pulse;
        int c1, c2, c3, halo;
        if (mode == MODE_THINKING) {
            pulse = 1f + 0.09f * (float) Math.sin(phase * 1.4f);
            c1 = Color.parseColor("#C4B5FD");
            c2 = Color.parseColor("#6366F1");
            c3 = Color.parseColor("#1E1B4B");
            halo = Color.argb(95, 139, 92, 246);
        } else if (mode == MODE_SPEAKING) {
            pulse = 1.04f + 0.14f * (float) Math.abs(Math.sin(phase * 2.2f));
            c1 = Color.parseColor("#6EE7B7");
            c2 = Color.parseColor("#0EA5E9");
            c3 = Color.parseColor("#1E3A8A");
            halo = Color.argb(105, 16, 185, 129);
        } else if (mode == MODE_IDLE) {
            pulse = 1f + 0.025f * (float) Math.sin(phase * 0.6f);
            c1 = Color.parseColor("#94A3B8");
            c2 = Color.parseColor("#334155");
            c3 = Color.parseColor("#0F172A");
            halo = Color.argb(42, 100, 116, 139);
        } else {
            pulse = 1f + smoothLevel * 0.36f + 0.03f * (float) Math.sin(phase);
            c1 = Color.parseColor("#7DD3FC");
            c2 = Color.parseColor("#2563EB");
            c3 = Color.parseColor("#1E1B4B");
            halo = Color.argb((int) (70 + smoothLevel * 110), 56, 189, 248);
        }

        float haloR = baseR * (pulse + 0.55f);
        haloPaint.setShader(new RadialGradient(cx, cy, haloR, halo, Color.TRANSPARENT, Shader.TileMode.CLAMP));
        c.drawCircle(cx, cy, haloR, haloPaint);

        float orbR = baseR * pulse;
        paint.setShader(new RadialGradient(cx - orbR * 0.3f, cy - orbR * 0.32f, orbR * 1.4f,
                new int[]{c1, c2, c3}, new float[]{0f, 0.55f, 1f}, Shader.TileMode.CLAMP));
        c.drawCircle(cx, cy, orbR, paint);

        // Sleek minimal white 4-point spark emblem
        android.graphics.Path sp = new android.graphics.Path();
        float sr = orbR * 0.36f;
        float k = sr * 0.14f;
        sp.moveTo(cx, cy - sr);
        sp.quadTo(cx + k, cy - k, cx + sr, cy);
        sp.quadTo(cx + k, cy + k, cx, cy + sr);
        sp.quadTo(cx - k, cy + k, cx - sr, cy);
        sp.quadTo(cx - k, cy - k, cx, cy - sr);
        textPaint.setColor(Color.argb(235, 255, 255, 255));
        textPaint.setStyle(Paint.Style.FILL);
        c.drawPath(sp, textPaint);

        postInvalidateDelayed(33);
    }
}
