package com.muse.agent;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONObject;

/** 100% native login screen supporting username/password and access_token. */
public class LoginActivity extends Activity {
    private ApiClient api;
    private boolean tokenMode = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        api = new ApiClient(this);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        UiKit.applyEdgeToEdge(this, scroll, UiKit.BG, true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER);
        root.setPadding(UiKit.dp(this, 24), UiKit.dp(this, 32), UiKit.dp(this, 24), UiKit.dp(this, 32));
        scroll.addView(root);

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.round(this, UiKit.PANEL, 24, UiKit.LINE, 1));
        card.setPadding(UiKit.dp(this, 22), UiKit.dp(this, 28), UiKit.dp(this, 22), UiKit.dp(this, 24));
        card.setElevation(UiKit.dp(this, 4));
        root.addView(card, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView badge = new TextView(this);
        badge.setText("林");
        badge.setTextSize(26);
        badge.setTextColor(Color.WHITE);
        badge.setTypeface(Typeface.DEFAULT_BOLD);
        badge.setGravity(Gravity.CENTER);
        badge.setBackground(UiKit.round(this, UiKit.ACCENT, 18, 0, 0));
        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(UiKit.dp(this, 56), UiKit.dp(this, 56));
        bp.gravity = Gravity.CENTER_HORIZONTAL;
        bp.bottomMargin = UiKit.dp(this, 12);
        card.addView(badge, bp);

        TextView title = new TextView(this);
        title.setText("登录林泽");
        title.setTextSize(21);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(UiKit.TEXT);
        title.setGravity(Gravity.CENTER);
        card.addView(title);

        TextView sub = new TextView(this);
        sub.setText("原生安卓客户端 · 直连你的私人服务");
        sub.setTextSize(12.5f);
        sub.setTextColor(UiKit.SUB);
        sub.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        sp.topMargin = UiKit.dp(this, 4);
        sp.bottomMargin = UiKit.dp(this, 18);
        card.addView(sub, sp);

        // Mode switcher
        LinearLayout seg = new LinearLayout(this);
        seg.setOrientation(LinearLayout.HORIZONTAL);
        seg.setBackground(UiKit.round(this, UiKit.BG, 14, 0, 0));
        seg.setPadding(UiKit.dp(this, 4), UiKit.dp(this, 4), UiKit.dp(this, 4), UiKit.dp(this, 4));
        Button tabPass = makeSegBtn("账号密码");
        Button tabTok = makeSegBtn("访问令牌");
        seg.addView(tabPass, new LinearLayout.LayoutParams(0, UiKit.dp(this, 36), 1));
        seg.addView(tabTok, new LinearLayout.LayoutParams(0, UiKit.dp(this, 36), 1));
        LinearLayout.LayoutParams segLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        segLp.bottomMargin = UiKit.dp(this, 16);
        card.addView(seg, segLp);

        EditText userEt = makeInput("用户名", false);
        EditText passEt = makeInput("密码", true);
        EditText tokEt = makeInput("输入访问令牌（access_token）", true);
        tokEt.setText(api.getToken());
        View passRow = wrapPasswordToggle(passEt);
        View tokRow = wrapPasswordToggle(tokEt);
        LinearLayout tokBox = new LinearLayout(this);
        tokBox.setOrientation(LinearLayout.VERTICAL);
        tokBox.addView(tokRow);
        TextView pasteChip = new TextView(this);
        pasteChip.setText("从剪贴板一键粘贴令牌");
        pasteChip.setTextSize(12);
        pasteChip.setTextColor(UiKit.ACCENT);
        pasteChip.setPadding(UiKit.dp(this, 6), UiKit.dp(this, 4), UiKit.dp(this, 6), UiKit.dp(this, 4));
        pasteChip.setOnClickListener(v -> {
            android.content.ClipboardManager cm = (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            if (cm != null && cm.hasPrimaryClip() && cm.getPrimaryClip().getItemCount() > 0) {
                CharSequence cs = cm.getPrimaryClip().getItemAt(0).coerceToText(this);
                if (cs != null) tokEt.setText(cs.toString().trim());
            }
        });
        tokBox.addView(pasteChip);
        EditText urlEt = makeInput("服务器地址", false);
        urlEt.setText(api.getBaseUrl());
        urlEt.setVisibility(View.GONE);

        card.addView(userEt, inputLp());
        card.addView(passRow, inputLp());
        card.addView(tokBox, inputLp());

        TextView toggleUrl = new TextView(this);
        toggleUrl.setText("服务器：" + api.getBaseUrl() + "  （点击修改）");
        toggleUrl.setTextSize(11.5f);
        toggleUrl.setTextColor(UiKit.SUB);
        toggleUrl.setPadding(UiKit.dp(this, 4), UiKit.dp(this, 2), 0, UiKit.dp(this, 10));
        toggleUrl.setOnClickListener(v -> urlEt.setVisibility(
                urlEt.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE));
        card.addView(toggleUrl);
        card.addView(urlEt, inputLp());

        TextView errTv = new TextView(this);
        errTv.setTextSize(12.5f);
        errTv.setTextColor(UiKit.DANGER);
        errTv.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams ep = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ep.bottomMargin = UiKit.dp(this, 10);
        card.addView(errTv, ep);

        Button submit = new Button(this);
        submit.setText("登录");
        submit.setTextColor(Color.WHITE);
        submit.setTextSize(15);
        submit.setAllCaps(false);
        submit.setTypeface(Typeface.DEFAULT_BOLD);
        submit.setBackground(UiKit.round(this, UiKit.ACCENT, 26, 0, 0));
        card.addView(submit, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, UiKit.dp(this, 48)));

        Runnable paintMode = () -> {
            tabPass.setBackground(tokenMode ? null : UiKit.round(this, UiKit.PANEL, 10, 0, 0));
            tabTok.setBackground(tokenMode ? UiKit.round(this, UiKit.PANEL, 10, 0, 0) : null);
            tabPass.setTextColor(tokenMode ? UiKit.SUB : UiKit.TEXT);
            tabTok.setTextColor(tokenMode ? UiKit.TEXT : UiKit.SUB);
            userEt.setVisibility(tokenMode ? View.GONE : View.VISIBLE);
            passRow.setVisibility(tokenMode ? View.GONE : View.VISIBLE);
            tokBox.setVisibility(tokenMode ? View.VISIBLE : View.GONE);
            errTv.setText("");
        };
        tabPass.setOnClickListener(v -> { tokenMode = false; paintMode.run(); });
        tabTok.setOnClickListener(v -> { tokenMode = true; paintMode.run(); });
        paintMode.run();

        submit.setOnClickListener(v -> {
            errTv.setText("");
            api.setBaseUrl(urlEt.getText().toString().trim());
            JSONObject body = new JSONObject();
            try {
                if (tokenMode) {
                    String tok = tokEt.getText().toString().trim();
                    if (tok.isEmpty()) { errTv.setText("请输入访问令牌"); return; }
                    body.put("mode", "token");
                    body.put("token", tok);
                } else {
                    String u = userEt.getText().toString().trim();
                    String p = passEt.getText().toString();
                    if (u.isEmpty() || p.isEmpty()) { errTv.setText("请输入用户名和密码"); return; }
                    body.put("mode", "password");
                    body.put("username", u);
                    body.put("password", p);
                }
            } catch (Exception ignored) {}

            submit.setEnabled(false);
            submit.setText("登录中…");
            new Thread(() -> {
                try {
                    ApiClient.Resp r = api.postJson("/api/auth/login", body, 15000);
                    runOnUiThread(() -> {
                        submit.setEnabled(true);
                        submit.setText("登录");
                        if (r.ok() && r.json.optBoolean("ok", false)) {
                            if (tokenMode) api.setToken(tokEt.getText().toString().trim());
                            api.setUsername(r.json.optString("username", "owner"));
                            startActivity(new Intent(LoginActivity.this, MainActivity.class));
                            finish();
                        } else {
                            errTv.setText(r.json.optString("error", "登录失败（HTTP " + r.code + "）"));
                        }
                    });
                } catch (Exception e) {
                    runOnUiThread(() -> {
                        submit.setEnabled(true);
                        submit.setText("登录");
                        errTv.setText("连不上服务器：" + e.getMessage());
                    });
                }
            }).start();
        });

        setContentView(scroll);
    }

    private Button makeSegBtn(String label) {
        Button b = new Button(this);
        b.setText(label);
        b.setTextSize(13);
        b.setAllCaps(false);
        b.setBackground(null);
        b.setStateListAnimator(null);
        return b;
    }

    private EditText makeInput(String hint, boolean password) {
        EditText et = new EditText(this);
        et.setHint(hint);
        et.setSingleLine(true);
        et.setTextSize(14.5f);
        et.setTextColor(UiKit.TEXT);
        et.setHintTextColor(Color.parseColor("#9CA3AF"));
        et.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 12), UiKit.dp(this, 14), UiKit.dp(this, 12));
        et.setBackground(UiKit.round(this, UiKit.BG, 14, UiKit.LINE, 1));
        if (password) {
            et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        }
        return et;
    }

    private View wrapPasswordToggle(EditText et) {
        FrameLayout f = new FrameLayout(this);
        et.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 12), UiKit.dp(this, 44), UiKit.dp(this, 12));
        f.addView(et, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        FrameLayout eyeWrap = new FrameLayout(this);
        IconView eye = new IconView(this, IconView.Kind.EYE, UiKit.SUB);
        eyeWrap.addView(eye, new FrameLayout.LayoutParams(UiKit.dp(this, 19), UiKit.dp(this, 19), Gravity.CENTER));
        FrameLayout.LayoutParams ep = new FrameLayout.LayoutParams(UiKit.dp(this, 38), UiKit.dp(this, 38), Gravity.END | Gravity.CENTER_VERTICAL);
        ep.rightMargin = UiKit.dp(this, 4);
        final boolean[] shown = {false};
        eyeWrap.setOnClickListener(v -> {
            shown[0] = !shown[0];
            int sel = et.getSelectionEnd();
            et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    | (shown[0] ? InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD : InputType.TYPE_TEXT_VARIATION_PASSWORD));
            if (sel >= 0) et.setSelection(Math.min(sel, et.getText().length()));
            eyeWrap.removeAllViews();
            eyeWrap.addView(new IconView(this, shown[0] ? IconView.Kind.EYE_OFF : IconView.Kind.EYE, UiKit.SUB),
                    new FrameLayout.LayoutParams(UiKit.dp(this, 19), UiKit.dp(this, 19), Gravity.CENTER));
        });
        f.addView(eyeWrap, ep);
        return f;
    }

    private LinearLayout.LayoutParams inputLp() {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = UiKit.dp(this, 10);
        return lp;
    }
}
