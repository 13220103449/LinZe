package com.muse.agent;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

/** Native Android node pairing screen (supports linze://pair?... deep link or manual hub + invite). */
public class NodePairActivity extends Activity {
    public static final String PREFS = "linze_node_worker_prefs";
    public static final String K_HUB = "hub_url";
    public static final String K_DEVICE_ID = "device_id";
    public static final String K_CRED = "node_credential";
    public static final String K_NAME = "node_name";
    public static final String K_EGRESS = "egress_region";
    public static final String K_RUNNING = "service_running";

    private EditText uriEt, hubEt, inviteEt, egressEt;
    private TextView statusTv;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(UiKit.BG);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = UiKit.dp(this, 18);
        root.setPadding(pad, pad, pad, pad);
        UiKit.applyEdgeToEdge(this, root, UiKit.BG, true);
        sv.addView(root);

        LinearLayout top = new LinearLayout(this);
        top.setGravity(Gravity.CENTER_VERTICAL);
        Button back = new Button(this);
        back.setText("返回");
        back.setTextColor(UiKit.TEXT);
        back.setBackground(UiKit.ripple(this, UiKit.PANEL, 12, UiKit.LINE, 1));
        back.setOnClickListener(v -> finish());
        top.addView(back);

        TextView title = new TextView(this);
        title.setText("节点配对与后台保活");
        title.setTextSize(19);
        title.setTextColor(UiKit.TEXT);
        title.setPadding(UiKit.dp(this, 12), 0, 0, 0);
        top.addView(title);
        root.addView(top);

        statusTv = new TextView(this);
        statusTv.setTextSize(13);
        statusTv.setTextColor(UiKit.SUB);
        statusTv.setBackground(UiKit.round(this, UiKit.PANEL, 14, UiKit.LINE, 1));
        int sp = UiKit.dp(this, 12);
        statusTv.setPadding(sp, sp, sp, sp);
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(-1, -2);
        slp.topMargin = UiKit.dp(this, 14);
        root.addView(statusTv, slp);

        TextView tip = new TextView(this);
        tip.setText("粘贴网页端「+ 添加节点」生成的 linze://pair?... 配对链接，或直接填入主节点地址与单次邀请码。手机仅以反向连接汇报心跳与电量（仅充电空闲时接后台任务），不含管理员密钥。");
        tip.setTextSize(12);
        tip.setTextColor(UiKit.MUTED);
        tip.setPadding(0, UiKit.dp(this, 10), 0, UiKit.dp(this, 8));
        root.addView(tip);

        uriEt = Sheet.input(this, "粘贴 linze://pair?... 配对链接（可选）", false, true);
        root.addView(uriEt);

        TextView parseBtn = Sheet.primaryBtn(this, "解析配对链接", UiKit.SUBTLE, UiKit.TEXT, v -> parsePairUri(uriEt.getText().toString().trim()));
        root.addView(parseBtn);

        hubEt = Sheet.input(this, "主节点地址，例如 https://linze.dhmip.cn", false, true);
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String savedHub = prefs.getString(K_HUB, new ApiClient(this).getBaseUrl());
        hubEt.setText(savedHub);
        root.addView(hubEt);

        inviteEt = Sheet.input(this, "单次邀请码 lz_join_...", false, true);
        root.addView(inviteEt);

        egressEt = Sheet.input(this, "出口地区（cn / us / jp / sg / hk / eu / unknown）", false, true);
        egressEt.setText(prefs.getString(K_EGRESS, "unknown"));
        root.addView(egressEt);

        TextView pairBtn = Sheet.primaryBtn(this, "配对并启动后台保活", UiKit.ACCENT, Color.WHITE, v -> doPair());
        root.addView(pairBtn);

        TextView toggleBtn = Sheet.primaryBtn(this, "启停后台保活服务", UiKit.OK_SOFT, UiKit.OK, v -> toggleService());
        root.addView(toggleBtn);

        TextView clearBtn = Sheet.primaryBtn(this, "清除本机节点凭据", UiKit.DANGER_SOFT, UiKit.DANGER, v -> {
            stopService(new Intent(this, NodeWorkerService.class));
            prefs.edit().remove(K_CRED).putBoolean(K_RUNNING, false).apply();
            refreshStatus();
            Toast.makeText(this, "已停用并清除节点凭据", Toast.LENGTH_SHORT).show();
        });
        root.addView(clearBtn);

        setContentView(sv);
        handleIntentUri(getIntent());
        refreshStatus();
    }

    private void handleIntentUri(Intent intent) {
        if (intent == null || intent.getData() == null) return;
        String raw = intent.getData().toString();
        uriEt.setText(raw);
        parsePairUri(raw);
    }

    private void parsePairUri(String raw) {
        if (raw == null || !raw.startsWith("linze://pair")) {
            Toast.makeText(this, "不是有效的 linze://pair 链接", Toast.LENGTH_SHORT).show();
            return;
        }
        Uri u = Uri.parse(raw);
        String h = u.getQueryParameter("hub");
        String inv = u.getQueryParameter("invite");
        String eg = u.getQueryParameter("egress");
        if (h != null && !h.isEmpty()) hubEt.setText(h);
        if (inv != null && !inv.isEmpty()) inviteEt.setText(inv);
        if (eg != null && !eg.isEmpty()) egressEt.setText(eg);
        Toast.makeText(this, "已解析配对参数", Toast.LENGTH_SHORT).show();
    }

    private void refreshStatus() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String cred = prefs.getString(K_CRED, "");
        String name = prefs.getString(K_NAME, "未配对");
        boolean running = prefs.getBoolean(K_RUNNING, false);
        String devId = prefs.getString(K_DEVICE_ID, "");
        if (cred.isEmpty()) {
            statusTv.setText("状态：未配对\n设备ID：" + (devId.isEmpty() ? "配对时自动生成" : devId));
        } else {
            statusTv.setText("状态：" + (running ? "🟢 后台保活运行中" : "🟡 已配对未运行")
                    + "\n节点名：" + name
                    + "\n主节点：" + prefs.getString(K_HUB, "")
                    + "\n设备ID：" + devId);
        }
    }

    private void toggleService() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        if (prefs.getString(K_CRED, "").isEmpty()) {
            Toast.makeText(this, "请先完成配对", Toast.LENGTH_SHORT).show();
            return;
        }
        boolean running = prefs.getBoolean(K_RUNNING, false);
        Intent svc = new Intent(this, NodeWorkerService.class);
        if (running) {
            stopService(svc);
            prefs.edit().putBoolean(K_RUNNING, false).apply();
        } else {
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
            else startService(svc);
            prefs.edit().putBoolean(K_RUNNING, true).apply();
        }
        refreshStatus();
    }

    private void doPair() {
        String hub = hubEt.getText().toString().trim().replaceAll("/+$", "");
        String invite = inviteEt.getText().toString().trim();
        String egress = egressEt.getText().toString().trim();
        if (egress.isEmpty()) egress = "unknown";
        if (hub.isEmpty() || invite.isEmpty()) {
            Toast.makeText(this, "请填写主节点地址与邀请码", Toast.LENGTH_SHORT).show();
            return;
        }
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String devId = prefs.getString(K_DEVICE_ID, "");
        if (devId.isEmpty()) {
            devId = "and_" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);
            prefs.edit().putString(K_DEVICE_ID, devId).apply();
        }
        final String fDevId = devId;
        final String fEgress = egress;
        statusTv.setText("正在向主节点发起反向配对…");
        new Thread(() -> {
            try {
                JSONObject prof = NodeWorkerService.buildAndroidProfile(this, fEgress, 0);
                JSONObject body = new JSONObject();
                body.put("invite_token", invite);
                body.put("device_id", fDevId);
                body.put("conn_mode", "reverse_poll");
                body.put("profile", prof);
                HttpURLConnection conn = (HttpURLConnection) new URL(hub + "/api/gateway/register").openConnection();
                conn.setRequestMethod("POST");
                conn.setConnectTimeout(12000);
                conn.setReadTimeout(15000);
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json");
                byte[] out = body.toString().getBytes(StandardCharsets.UTF_8);
                try (OutputStream os = conn.getOutputStream()) { os.write(out); }
                int code = conn.getResponseCode();
                InputStream is = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                int n;
                if (is != null) { while ((n = is.read(buf)) >= 0) bos.write(buf, 0, n); is.close(); }
                JSONObject res = new JSONObject(new String(bos.toByteArray(), StandardCharsets.UTF_8));
                if (code == 200 && res.optBoolean("ok")) {
                    prefs.edit()
                            .putString(K_HUB, hub)
                            .putString(K_CRED, res.optString("node_credential", ""))
                            .putString(K_NAME, res.optString("name", "Android 节点"))
                            .putString(K_EGRESS, fEgress)
                            .putBoolean(K_RUNNING, true)
                            .apply();
                    runOnUiThread(() -> {
                        Intent svc = new Intent(this, NodeWorkerService.class);
                        if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
                        else startService(svc);
                        refreshStatus();
                        Toast.makeText(this, "配对成功并已启动后台保活", Toast.LENGTH_LONG).show();
                    });
                } else {
                    String err = res.optString("error", "HTTP " + code);
                    runOnUiThread(() -> statusTv.setText("配对失败：" + err));
                }
            } catch (Exception e) {
                runOnUiThread(() -> statusTv.setText("配对异常：" + e.getMessage()));
            }
        }).start();
    }
}
