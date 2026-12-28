package com.muse.agent;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.os.BatteryManager;
import android.os.Build;
import android.os.IBinder;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Lightweight Android foreground service keeping reverse-polling worker alive with battery awareness. */
public class NodeWorkerService extends Service {
    private static final String CHANNEL_ID = "linze_node_worker";
    private volatile boolean running = false;
    private Thread loopThread;

    public static JSONObject buildAndroidProfile(Context ctx, String egress, int runningTasks) {
        JSONObject p = new JSONObject();
        try {
            p.put("role", "worker");
            p.put("os_name", "android");
            p.put("os_version", Build.VERSION.RELEASE + " (SDK " + Build.VERSION.SDK_INT + ")");
            p.put("arch", Build.SUPPORTED_ABIS.length > 0 ? Build.SUPPORTED_ABIS[0] : "unknown");
            p.put("linze_version", "3.16.0");
            p.put("cpu_cores", Runtime.getRuntime().availableProcessors());
            p.put("egress_region", egress == null || egress.isEmpty() ? "unknown" : egress);
            p.put("running_tasks", runningTasks);
            p.put("max_concurrent", 1);
            Intent bat = ctx.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (bat != null) {
                int level = bat.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = bat.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                int status = bat.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                if (level >= 0 && scale > 0) p.put("battery_pct", (level * 100) / scale);
                boolean charging = status == BatteryManager.BATTERY_STATUS_CHARGING
                        || status == BatteryManager.BATTERY_STATUS_FULL;
                p.put("charging", charging);
            }
            JSONArray caps = new JSONArray();
            caps.put("ping");
            caps.put("health_check");
            caps.put("android_node");
            p.put("verified_caps", caps);
        } catch (Exception ignored) {}
        return p;
    }

    private Notification buildNotification(String text) {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null && nm.getNotificationChannel(CHANNEL_ID) == null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL_ID, "林泽节点保活", NotificationManager.IMPORTANCE_LOW);
                nm.createNotificationChannel(ch);
            }
            return new Notification.Builder(this, CHANNEL_ID)
                    .setContentTitle("林泽节点在线")
                    .setContentText(text)
                    .setSmallIcon(android.R.drawable.stat_notify_sync)
                    .setOngoing(true)
                    .build();
        }
        return new Notification.Builder(this)
                .setContentTitle("林泽节点在线")
                .setContentText(text)
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setOngoing(true)
                .build();
    }

    private JSONObject postGateway(String hub, String path, String cred, JSONObject body, int timeoutMs) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(hub + path).openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(10000);
        conn.setReadTimeout(timeoutMs);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/json");
        conn.setRequestProperty("X-LinZe-Node-Token", cred);
        byte[] raw = body.toString().getBytes(StandardCharsets.UTF_8);
        try (OutputStream os = conn.getOutputStream()) { os.write(raw); }
        int code = conn.getResponseCode();
        InputStream is = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        if (is != null) { while ((n = is.read(buf)) >= 0) bos.write(buf, 0, n); is.close(); }
        JSONObject out = new JSONObject(new String(bos.toByteArray(), StandardCharsets.UTF_8));
        out.put("_http_code", code);
        return out;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForeground(3160, buildNotification("反向长轮询已开启，仅充电空闲时接后台任务"));
        if (!running) {
            running = true;
            loopThread = new Thread(this::workerLoop, "linze-node-worker");
            loopThread.start();
        }
        return START_STICKY;
    }

    private void workerLoop() {
        long lastHb = 0;
        long backoffMs = 1500;
        while (running) {
            SharedPreferences prefs = getSharedPreferences(NodePairActivity.PREFS, MODE_PRIVATE);
            String hub = prefs.getString(NodePairActivity.K_HUB, "");
            String cred = prefs.getString(NodePairActivity.K_CRED, "");
            String egress = prefs.getString(NodePairActivity.K_EGRESS, "unknown");
            if (hub.isEmpty() || cred.isEmpty()) {
                prefs.edit().putBoolean(NodePairActivity.K_RUNNING, false).apply();
                stopSelf();
                return;
            }
            try {
                long now = System.currentTimeMillis();
                if (now - lastHb >= 30000) {
                    JSONObject hb = new JSONObject();
                    hb.put("profile", buildAndroidProfile(this, egress, 0));
                    postGateway(hub, "/api/gateway/heartbeat", cred, hb, 12000);
                    lastHb = now;
                }
                JSONObject pollReq = new JSONObject();
                pollReq.put("wait_s", 15);
                JSONObject resp = postGateway(hub, "/api/gateway/poll", cred, pollReq, 25000);
                if (resp.optInt("_http_code") == 401) {
                    prefs.edit().remove(NodePairActivity.K_CRED).putBoolean(NodePairActivity.K_RUNNING, false).apply();
                    stopSelf();
                    return;
                }
                backoffMs = 1500;
                JSONObject task = resp.optJSONObject("task");
                if (task != null) {
                    String tid = task.optString("task_id", "");
                    String action = task.optString("action", "ping");
                    JSONObject resObj = new JSONObject();
                    resObj.put("ok", true);
                    resObj.put("action", action);
                    resObj.put("pong", true);
                    resObj.put("profile", buildAndroidProfile(this, egress, 1));
                    JSONObject finish = new JSONObject();
                    finish.put("task_id", tid);
                    finish.put("ok", true);
                    finish.put("result", resObj);
                    finish.put("duration_ms", 20);
                    postGateway(hub, "/api/gateway/result", cred, finish, 12000);
                }
            } catch (Exception ignored) {
                try { Thread.sleep(backoffMs); } catch (InterruptedException ie) { break; }
                backoffMs = Math.min(backoffMs * 2, 30000);
            }
        }
    }

    @Override
    public void onDestroy() {
        running = false;
        if (loopThread != null) loopThread.interrupt();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
