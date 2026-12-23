package com.muse.agent;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.view.View;

/** Crisp anti-aliased vector icons drawn on Canvas (zero external deps, sharp at every DPI). */
public class IconView extends View {
    public enum Kind {
        HOME, HOME_FILLED, APPS, APPS_FILLED, MENU, PHONE, PLUS, SEND,
        LOCK, IMAGE, CAMERA, FILE, CLOSE, CHEVRON, TRASH, BOT, GROUP,
        BRAIN, REFRESH, SETTINGS, LOGOUT, CHAT, PLAY, STOP, SERVER,
        SHIELD, CHECK, MIC, EYE, EYE_OFF, SPARK, CALENDAR
    }

    private final Kind kind;
    private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
    private int color;
    private float strokeDp = 1.9f;

    public IconView(Context ctx, Kind kind, int color) {
        super(ctx);
        this.kind = kind;
        this.color = color;
        p.setColor(color);
        p.setStrokeCap(Paint.Cap.ROUND);
        p.setStrokeJoin(Paint.Join.ROUND);
    }

    public IconView setIconColor(int c) {
        this.color = c;
        p.setColor(c);
        invalidate();
        return this;
    }

    public IconView setStrokeWidthDp(float w) {
        this.strokeDp = w;
        invalidate();
        return this;
    }

    @Override
    protected void onDraw(Canvas c) {
        float w = getWidth(), h = getHeight();
        float s = Math.min(w, h);
        float d = getResources().getDisplayMetrics().density;
        float u = s / 24f;
        float ox = (w - s) / 2f;
        float oy = (h - s) / 2f;
        p.setStrokeWidth(Math.max(1.5f, strokeDp * d * (s / (24f * d))));
        p.setColor(color);

        c.save();
        c.translate(ox, oy);
        switch (kind) {
            case HOME:
            case HOME_FILLED: {
                Path path = new Path();
                path.moveTo(3 * u, 10.8f * u);
                path.lineTo(12 * u, 3.6f * u);
                path.lineTo(21 * u, 10.8f * u);
                path.lineTo(21 * u, 19.2f * u);
                path.quadTo(21 * u, 21 * u, 19.2f * u, 21 * u);
                path.lineTo(4.8f * u, 21 * u);
                path.quadTo(3 * u, 21 * u, 3 * u, 19.2f * u);
                path.close();
                if (kind == Kind.HOME_FILLED) {
                    p.setStyle(Paint.Style.FILL);
                    c.drawPath(path, p);
                    p.setColor(Color.WHITE);
                    c.drawRoundRect(9.5f * u, 14f * u, 14.5f * u, 21 * u, 1.5f * u, 1.5f * u, p);
                } else {
                    p.setStyle(Paint.Style.STROKE);
                    c.drawPath(path, p);
                    c.drawLine(9.5f * u, 21 * u, 9.5f * u, 14.5f * u, p);
                    c.drawLine(14.5f * u, 21 * u, 14.5f * u, 14.5f * u, p);
                    c.drawLine(9.5f * u, 14.5f * u, 14.5f * u, 14.5f * u, p);
                }
                break;
            }
            case APPS:
            case APPS_FILLED: {
                p.setStyle(kind == Kind.APPS_FILLED ? Paint.Style.FILL : Paint.Style.STROKE);
                float r = 2.4f * u;
                c.drawRoundRect(3.2f * u, 3.2f * u, 10.2f * u, 10.2f * u, r, r, p);
                c.drawRoundRect(13.8f * u, 3.2f * u, 20.8f * u, 10.2f * u, r, r, p);
                c.drawRoundRect(3.2f * u, 13.8f * u, 10.2f * u, 20.8f * u, r, r, p);
                c.drawRoundRect(13.8f * u, 13.8f * u, 20.8f * u, 20.8f * u, r, r, p);
                break;
            }
            case MENU: {
                // Sleek ChatGPT / Dot staggered two-line menu
                p.setStyle(Paint.Style.STROKE);
                c.drawLine(4 * u, 8.5f * u, 20 * u, 8.5f * u, p);
                c.drawLine(4 * u, 15.5f * u, 14 * u, 15.5f * u, p);
                break;
            }
            case PHONE: {
                p.setStyle(Paint.Style.STROKE);
                Path path = new Path();
                path.moveTo(6.6f * u, 4.2f * u);
                path.lineTo(9.4f * u, 4.2f * u);
                path.lineTo(10.8f * u, 8.2f * u);
                path.lineTo(8.8f * u, 9.8f * u);
                path.quadTo(10.8f * u, 13.8f * u, 14.2f * u, 15.2f * u);
                path.lineTo(15.8f * u, 13.2f * u);
                path.lineTo(19.8f * u, 14.6f * u);
                path.lineTo(19.8f * u, 17.4f * u);
                path.quadTo(19.8f * u, 19.8f * u, 17.2f * u, 19.8f * u);
                path.quadTo(9.2f * u, 19.2f * u, 4.8f * u, 14.8f * u);
                path.quadTo(4.2f * u, 10.6f * u, 4.2f * u, 6.8f * u);
                path.quadTo(4.2f * u, 4.2f * u, 6.6f * u, 4.2f * u);
                path.close();
                c.drawPath(path, p);
                break;
            }
            case PLUS: {
                p.setStyle(Paint.Style.STROKE);
                c.drawLine(12 * u, 5 * u, 12 * u, 19 * u, p);
                c.drawLine(5 * u, 12 * u, 19 * u, 12 * u, p);
                break;
            }
            case SEND: {
                p.setStyle(Paint.Style.STROKE);
                c.drawLine(12 * u, 18.5f * u, 12 * u, 5.5f * u, p);
                Path arr = new Path();
                arr.moveTo(6.5f * u, 11 * u);
                arr.lineTo(12 * u, 5.5f * u);
                arr.lineTo(17.5f * u, 11 * u);
                c.drawPath(arr, p);
                break;
            }
            case CLOSE: {
                p.setStyle(Paint.Style.STROKE);
                c.drawLine(6.5f * u, 6.5f * u, 17.5f * u, 17.5f * u, p);
                c.drawLine(17.5f * u, 6.5f * u, 6.5f * u, 17.5f * u, p);
                break;
            }
            case CHEVRON: {
                p.setStyle(Paint.Style.STROKE);
                Path path = new Path();
                path.moveTo(9.5f * u, 6.5f * u);
                path.lineTo(15.5f * u, 12 * u);
                path.lineTo(9.5f * u, 17.5f * u);
                c.drawPath(path, p);
                break;
            }
            case CHECK: {
                p.setStyle(Paint.Style.STROKE);
                Path path = new Path();
                path.moveTo(5 * u, 12.5f * u);
                path.lineTo(9.8f * u, 17.3f * u);
                path.lineTo(19 * u, 7.2f * u);
                c.drawPath(path, p);
                break;
            }
            case LOCK: {
                p.setStyle(Paint.Style.STROKE);
                c.drawRoundRect(5.2f * u, 10.6f * u, 18.8f * u, 20.5f * u, 2.5f * u, 2.5f * u, p);
                RectF arc = new RectF(8 * u, 4.2f * u, 16 * u, 13.5f * u);
                c.drawArc(arc, 180, 180, false, p);
                p.setStyle(Paint.Style.FILL);
                c.drawCircle(12 * u, 15.5f * u, 1.35f * u, p);
                break;
            }
            case IMAGE: {
                p.setStyle(Paint.Style.STROKE);
                c.drawRoundRect(3.5f * u, 4.5f * u, 20.5f * u, 19.5f * u, 2.5f * u, 2.5f * u, p);
                p.setStyle(Paint.Style.FILL);
                c.drawCircle(8.5f * u, 9.5f * u, 1.4f * u, p);
                p.setStyle(Paint.Style.STROKE);
                Path m = new Path();
                m.moveTo(4 * u, 17.5f * u);
                m.lineTo(9.5f * u, 12.5f * u);
                m.lineTo(13.5f * u, 16 * u);
                m.lineTo(16.5f * u, 13.5f * u);
                m.lineTo(20 * u, 17 * u);
                c.drawPath(m, p);
                break;
            }
            case CAMERA: {
                p.setStyle(Paint.Style.STROKE);
                Path b = new Path();
                b.moveTo(3.5f * u, 8.5f * u);
                b.lineTo(7.5f * u, 8.5f * u);
                b.lineTo(9.2f * u, 5.5f * u);
                b.lineTo(14.8f * u, 5.5f * u);
                b.lineTo(16.5f * u, 8.5f * u);
                b.lineTo(20.5f * u, 8.5f * u);
                b.lineTo(20.5f * u, 18.8f * u);
                b.lineTo(3.5f * u, 18.8f * u);
                b.close();
                c.drawPath(b, p);
                c.drawCircle(12 * u, 13.4f * u, 3.2f * u, p);
                break;
            }
            case FILE: {
                p.setStyle(Paint.Style.STROKE);
                Path f = new Path();
                f.moveTo(6 * u, 3.5f * u);
                f.lineTo(14.5f * u, 3.5f * u);
                f.lineTo(18.5f * u, 7.5f * u);
                f.lineTo(18.5f * u, 20.5f * u);
                f.lineTo(6 * u, 20.5f * u);
                f.close();
                c.drawPath(f, p);
                c.drawLine(9 * u, 12.5f * u, 15.5f * u, 12.5f * u, p);
                c.drawLine(9 * u, 16 * u, 13.5f * u, 16 * u, p);
                break;
            }
            case TRASH: {
                p.setStyle(Paint.Style.STROKE);
                c.drawLine(4.5f * u, 7 * u, 19.5f * u, 7 * u, p);
                c.drawRoundRect(6.5f * u, 7 * u, 17.5f * u, 20.2f * u, 2 * u, 2 * u, p);
                c.drawLine(9.5f * u, 4.2f * u, 14.5f * u, 4.2f * u, p);
                c.drawLine(10.2f * u, 11 * u, 10.2f * u, 16.5f * u, p);
                c.drawLine(13.8f * u, 11 * u, 13.8f * u, 16.5f * u, p);
                break;
            }
            case BOT: {
                p.setStyle(Paint.Style.STROKE);
                c.drawRoundRect(4.5f * u, 7.5f * u, 19.5f * u, 19 * u, 3.5f * u, 3.5f * u, p);
                c.drawLine(12 * u, 7.5f * u, 12 * u, 4 * u, p);
                p.setStyle(Paint.Style.FILL);
                c.drawCircle(12 * u, 3.5f * u, 1.3f * u, p);
                c.drawCircle(9.2f * u, 13 * u, 1.35f * u, p);
                c.drawCircle(14.8f * u, 13 * u, 1.35f * u, p);
                break;
            }
            case GROUP: {
                p.setStyle(Paint.Style.STROKE);
                c.drawCircle(9.2f * u, 8.8f * u, 3.2f * u, p);
                c.drawArc(new RectF(3.2f * u, 13.8f * u, 15.2f * u, 23 * u), 180, 180, false, p);
                c.drawCircle(16.2f * u, 9.6f * u, 2.3f * u, p);
                c.drawArc(new RectF(13.2f * u, 14.2f * u, 21.2f * u, 22 * u), 210, 130, false, p);
                break;
            }
            case BRAIN: {
                p.setStyle(Paint.Style.STROKE);
                c.drawArc(new RectF(4.2f * u, 4.8f * u, 12.6f * u, 19.2f * u), 70, 220, false, p);
                c.drawArc(new RectF(11.4f * u, 4.8f * u, 19.8f * u, 19.2f * u), -110, 220, false, p);
                c.drawLine(12 * u, 5.2f * u, 12 * u, 18.8f * u, p);
                c.drawLine(7.5f * u, 10.5f * u, 10.5f * u, 10.5f * u, p);
                c.drawLine(13.5f * u, 13.5f * u, 16.5f * u, 13.5f * u, p);
                break;
            }
            case REFRESH: {
                p.setStyle(Paint.Style.STROKE);
                c.drawArc(new RectF(4.8f * u, 4.8f * u, 19.2f * u, 19.2f * u), -60, 290, false, p);
                Path a = new Path();
                a.moveTo(15.2f * u, 4.2f * u);
                a.lineTo(19 * u, 6.8f * u);
                a.lineTo(15.5f * u, 9.5f * u);
                c.drawPath(a, p);
                break;
            }
            case SETTINGS: {
                p.setStyle(Paint.Style.STROKE);
                c.drawCircle(12 * u, 12 * u, 3.2f * u, p);
                c.drawCircle(12 * u, 12 * u, 7.2f * u, p);
                for (int i = 0; i < 8; i++) {
                    double rad = i * Math.PI / 4.0;
                    c.drawLine((float) (12 + 7.2 * Math.cos(rad)) * u, (float) (12 + 7.2 * Math.sin(rad)) * u,
                            (float) (12 + 9.4 * Math.cos(rad)) * u, (float) (12 + 9.4 * Math.sin(rad)) * u, p);
                }
                break;
            }
            case LOGOUT: {
                p.setStyle(Paint.Style.STROKE);
                Path b = new Path();
                b.moveTo(10.5f * u, 4.5f * u);
                b.lineTo(5.5f * u, 4.5f * u);
                b.lineTo(5.5f * u, 19.5f * u);
                b.lineTo(10.5f * u, 19.5f * u);
                c.drawPath(b, p);
                c.drawLine(10.5f * u, 12 * u, 19.5f * u, 12 * u, p);
                Path a = new Path();
                a.moveTo(15.8f * u, 8.2f * u);
                a.lineTo(19.6f * u, 12 * u);
                a.lineTo(15.8f * u, 15.8f * u);
                c.drawPath(a, p);
                break;
            }
            case CHAT: {
                p.setStyle(Paint.Style.STROKE);
                Path b = new Path();
                b.moveTo(4.2f * u, 6.2f * u);
                b.quadTo(4.2f * u, 4.2f * u, 6.2f * u, 4.2f * u);
                b.lineTo(17.8f * u, 4.2f * u);
                b.quadTo(19.8f * u, 4.2f * u, 19.8f * u, 6.2f * u);
                b.lineTo(19.8f * u, 14.8f * u);
                b.quadTo(19.8f * u, 16.8f * u, 17.8f * u, 16.8f * u);
                b.lineTo(10 * u, 16.8f * u);
                b.lineTo(5.5f * u, 20.2f * u);
                b.lineTo(5.5f * u, 16.8f * u);
                b.quadTo(4.2f * u, 16.8f * u, 4.2f * u, 14.8f * u);
                b.close();
                c.drawPath(b, p);
                break;
            }
            case PLAY: {
                p.setStyle(Paint.Style.FILL);
                Path tri = new Path();
                tri.moveTo(7.5f * u, 5.5f * u);
                tri.lineTo(18.5f * u, 12 * u);
                tri.lineTo(7.5f * u, 18.5f * u);
                tri.close();
                c.drawPath(tri, p);
                break;
            }
            case STOP: {
                p.setStyle(Paint.Style.FILL);
                c.drawRoundRect(6.5f * u, 6.5f * u, 17.5f * u, 17.5f * u, 2 * u, 2 * u, p);
                break;
            }
            case SERVER: {
                p.setStyle(Paint.Style.STROKE);
                c.drawRoundRect(4 * u, 4.8f * u, 20 * u, 10.6f * u, 2 * u, 2 * u, p);
                c.drawRoundRect(4 * u, 13.4f * u, 20 * u, 19.2f * u, 2 * u, 2 * u, p);
                p.setStyle(Paint.Style.FILL);
                c.drawCircle(7.5f * u, 7.7f * u, 1 * u, p);
                c.drawCircle(7.5f * u, 16.3f * u, 1 * u, p);
                break;
            }
            case SHIELD: {
                p.setStyle(Paint.Style.STROKE);
                Path sPath = new Path();
                sPath.moveTo(12 * u, 3.8f * u);
                sPath.lineTo(19 * u, 6.6f * u);
                sPath.lineTo(19 * u, 12.2f * u);
                sPath.quadTo(19 * u, 17.2f * u, 12 * u, 20.5f * u);
                sPath.quadTo(5 * u, 17.2f * u, 5 * u, 12.2f * u);
                sPath.lineTo(5 * u, 6.6f * u);
                sPath.close();
                c.drawPath(sPath, p);
                break;
            }
            case MIC: {
                p.setStyle(Paint.Style.STROKE);
                c.drawRoundRect(8.8f * u, 3.5f * u, 15.2f * u, 13.5f * u, 3.2f * u, 3.2f * u, p);
                c.drawArc(new RectF(5.6f * u, 8.2f * u, 18.4f * u, 17.2f * u), 0, 180, false, p);
                c.drawLine(12 * u, 17.2f * u, 12 * u, 20.8f * u, p);
                c.drawLine(8.8f * u, 20.8f * u, 15.2f * u, 20.8f * u, p);
                break;
            }
            case EYE: {
                p.setStyle(Paint.Style.STROKE);
                Path e = new Path();
                e.moveTo(3 * u, 12 * u);
                e.quadTo(12 * u, 4.5f * u, 21 * u, 12 * u);
                e.quadTo(12 * u, 19.5f * u, 3 * u, 12 * u);
                c.drawPath(e, p);
                c.drawCircle(12 * u, 12 * u, 2.8f * u, p);
                break;
            }
            case EYE_OFF: {
                p.setStyle(Paint.Style.STROKE);
                Path e = new Path();
                e.moveTo(3 * u, 12 * u);
                e.quadTo(12 * u, 4.5f * u, 21 * u, 12 * u);
                e.quadTo(12 * u, 19.5f * u, 3 * u, 12 * u);
                c.drawPath(e, p);
                c.drawLine(4.5f * u, 4.5f * u, 19.5f * u, 19.5f * u, p);
                break;
            }
            case SPARK: {
                p.setStyle(Paint.Style.FILL);
                Path sp = new Path();
                sp.moveTo(12 * u, 3 * u);
                sp.quadTo(12.6f * u, 11.4f * u, 21 * u, 12 * u);
                sp.quadTo(12.6f * u, 12.6f * u, 12 * u, 21 * u);
                sp.quadTo(11.4f * u, 12.6f * u, 3 * u, 12 * u);
                sp.quadTo(11.4f * u, 11.4f * u, 12 * u, 3 * u);
                c.drawPath(sp, p);
                break;
            }
            case CALENDAR: {
                p.setStyle(Paint.Style.STROKE);
                c.drawRoundRect(4 * u, 5.5f * u, 20 * u, 19.8f * u, 2.4f * u, 2.4f * u, p);
                c.drawLine(4 * u, 10 * u, 20 * u, 10 * u, p);
                c.drawLine(8.5f * u, 3.5f * u, 8.5f * u, 7.2f * u, p);
                c.drawLine(15.5f * u, 3.5f * u, 15.5f * u, 7.2f * u, p);
                break;
            }
        }
        c.restore();
    }
}
