package com.muse.agent;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.text.InputType;
import android.view.WindowInsets;
import java.util.ArrayList;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

public class MainActivity extends Activity {
    private static final String PREFS = "muse_prefs";
    private static final String KEY_URL = "server_url";
    private static final String KEY_TOKEN = "access_token";
    private static final String KEY_LAST_MSG = "last_notified_id";
    private static final String CHANNEL_ID = "linze_messages";
    private static final int FILE_CHOOSER = 1001;

    private SharedPreferences prefs;
    private FrameLayout root;
    private WebView webView;
    private LinearLayout setupView;
    private TextView offlineBanner;
    private ValueCallback<Uri[]> fileCallback;
    private final Handler pollHandler = new Handler(Looper.getMainLooper());
    private boolean polling = false;
    private boolean reconnecting = false;
    private SpeechRecognizer speechRecognizer;
    private static final int REQ_RECORD_AUDIO = 1003;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);

        createNotificationChannel();
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1002);
            }
        }

        root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);
        root.setFitsSystemWindows(true);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int top = 0, bottom = 0, left = 0, right = 0;
            if (Build.VERSION.SDK_INT >= 30) {
                Insets bars = insets.getInsets(
                        WindowInsets.Type.systemBars()
                                | WindowInsets.Type.displayCutout()
                                | WindowInsets.Type.ime());
                top = bars.top;
                bottom = bars.bottom;
                left = bars.left;
                right = bars.right;
            } else {
                top = insets.getSystemWindowInsetTop();
                bottom = insets.getSystemWindowInsetBottom();
                left = insets.getSystemWindowInsetLeft();
                right = insets.getSystemWindowInsetRight();
            }
            v.setPadding(left, top, right, bottom);
            return insets;
        });
        setContentView(root);

        applySystemBars(false);

        boolean forceSetup = getIntent() != null && getIntent().getBooleanExtra("open_setup", false);
        String savedUrl = prefs.getString(KEY_URL, "");
        if (!forceSetup && savedUrl != null && !savedUrl.trim().isEmpty()) {
            openWeb(savedUrl, prefs.getString(KEY_TOKEN, ""));
        } else {
            showSetup(false);
        }
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID, "林泽消息与提醒", NotificationManager.IMPORTANCE_DEFAULT);
            ch.setDescription("定时提醒与主动问候通知");
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null) nm.createNotificationChannel(ch);
        }
    }

    private void showNativeNotification(String title, String body, int id) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm == null) return;
        Intent i = new Intent(this, MainActivity.class);
        i.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0);
        PendingIntent pi = PendingIntent.getActivity(this, id, i, flags);
        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        b.setContentTitle(title)
                .setContentText(body)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setContentIntent(pi)
                .setAutoCancel(true);
        nm.notify(id, b.build());
    }

    private void startNotificationPoller(final String baseUrl, final String token) {
        if (polling) return;
        polling = true;
        pollHandler.postDelayed(new Runnable() {
            @Override
            public void run() {
                if (!polling) return;
                new Thread(() -> {
                    try {
                        int lastId = prefs.getInt(KEY_LAST_MSG, 0);
                        String u = (baseUrl.endsWith("/") ? baseUrl : baseUrl + "/") + "api/poll?after=" + lastId;
                        HttpURLConnection conn = (HttpURLConnection) new URL(u).openConnection();
                        conn.setConnectTimeout(4000);
                        conn.setReadTimeout(4000);
                        if (token != null && !token.isEmpty()) {
                            conn.setRequestProperty("X-Muse-Token", token);
                        }
                        if (conn.getResponseCode() == 200) {
                            BufferedReader br = new BufferedReader(new InputStreamReader(conn.getInputStream(), "UTF-8"));
                            StringBuilder sb = new StringBuilder();
                            String line;
                            while ((line = br.readLine()) != null) sb.append(line);
                            br.close();
                            JSONObject obj = new JSONObject(sb.toString());
                            JSONArray msgs = obj.optJSONArray("messages");
                            if (msgs != null) {
                                int maxId = lastId;
                                for (int i = 0; i < msgs.length(); i++) {
                                    JSONObject m = msgs.getJSONObject(i);
                                    int id = m.optInt("id", 0);
                                    if (id > maxId) maxId = id;
                                    if (lastId > 0 && m.optBoolean("proactive", false)
                                            && "assistant".equals(m.optString("role"))) {
                                        showNativeNotification("林泽", m.optString("content", ""), id);
                                    }
                                }
                                if (maxId > lastId) prefs.edit().putInt(KEY_LAST_MSG, maxId).apply();
                            }
                        }
                        conn.disconnect();
                    } catch (Exception ignored) {
                    }
                }).start();
                pollHandler.postDelayed(this, 30000);
            }
        }, 5000);
    }

    private void showOfflineAndRetry(final String baseUrl, final String token) {
        if (reconnecting) return;
        reconnecting = true;
        runOnUiThread(() -> {
            if (offlineBanner == null) {
                offlineBanner = new TextView(this);
                offlineBanner.setText("网络已断开，正在自动重连林泽…（点此切换地址）");
                offlineBanner.setTextSize(12.5f);
                offlineBanner.setTextColor(Color.WHITE);
                offlineBanner.setGravity(Gravity.CENTER);
                offlineBanner.setBackgroundColor(Color.parseColor("#DC2626"));
                offlineBanner.setPadding(dp(12), dp(8), dp(12), dp(8));
                offlineBanner.setOnClickListener(v -> { reconnecting = false; showSetup(true); });
            }
            if (offlineBanner.getParent() == null) {
                FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP);
                root.addView(offlineBanner, lp);
            }
            offlineBanner.setVisibility(View.VISIBLE);
        });
        pollHandler.postDelayed(new Runnable() {
            @Override
            public void run() {
                if (!reconnecting) return;
                new Thread(() -> {
                    boolean ok = false;
                    try {
                        String u = (baseUrl.endsWith("/") ? baseUrl : baseUrl + "/") + "api/ping";
                        HttpURLConnection conn = (HttpURLConnection) new URL(u).openConnection();
                        conn.setConnectTimeout(3000);
                        conn.setReadTimeout(3000);
                        ok = conn.getResponseCode() == 200;
                        conn.disconnect();
                    } catch (Exception ignored) { }
                    if (ok) {
                        runOnUiThread(() -> {
                            reconnecting = false;
                            hideOfflineBanner();
                            String target = baseUrl.endsWith("/") ? baseUrl : baseUrl + "/";
                            if (token != null && !token.isEmpty()) target += "?token=" + Uri.encode(token);
                            if (webView != null) webView.loadUrl(target);
                        });
                    } else {
                        pollHandler.postDelayed(this, 5000);
                    }
                }).start();
            }
        }, 3000);
    }

    private void hideOfflineBanner() {
        runOnUiThread(() -> {
            if (offlineBanner != null) offlineBanner.setVisibility(View.GONE);
        });
    }

    private void emitSpeech(String text, boolean isFinal, String error) {
        if (webView == null) return;
        final String js = "window.__onNativeSpeech&&window.__onNativeSpeech("
                + JSONObject.quote(text == null ? "" : text) + ","
                + (isFinal ? "true" : "false") + ","
                + JSONObject.quote(error == null ? "" : error) + ")";
        runOnUiThread(() -> {
            if (webView != null) webView.evaluateJavascript(js, null);
        });
    }

    private void startNativeSpeech() {
        runOnUiThread(() -> {
            if (Build.VERSION.SDK_INT >= 23
                    && checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, REQ_RECORD_AUDIO);
                emitSpeech("", false, "需要麦克风权限，请在弹窗点击「允许」后重试");
                return;
            }
            if (!SpeechRecognizer.isRecognitionAvailable(this)) {
                emitSpeech("", false, "本机未找到系统语音识别服务");
                return;
            }
            stopNativeSpeech();
            speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this);
            speechRecognizer.setRecognitionListener(new RecognitionListener() {
                @Override public void onReadyForSpeech(Bundle params) {}
                @Override public void onBeginningOfSpeech() {}
                @Override public void onRmsChanged(float rmsdB) {
                    if (webView == null) return;
                    // Map typical speech rmsdB (-2..12) to 0..1 for reactive voice orb
                    float lv = Math.max(0f, Math.min(1f, (rmsdB + 2f) / 14f));
                    final String js = "window.__onCallVolume&&window.__onCallVolume(" + lv + ")";
                    runOnUiThread(() -> {
                        if (webView != null) webView.evaluateJavascript(js, null);
                    });
                }
                @Override public void onBufferReceived(byte[] buffer) {}
                @Override public void onEndOfSpeech() {}
                @Override public void onEvent(int eventType, Bundle params) {}

                @Override
                public void onError(int error) {
                    String msg;
                    switch (error) {
                        case SpeechRecognizer.ERROR_AUDIO: msg = "录音设备异常"; break;
                        case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS: msg = "缺少麦克风权限"; break;
                        case SpeechRecognizer.ERROR_NETWORK:
                        case SpeechRecognizer.ERROR_NETWORK_TIMEOUT: msg = "系统语音识别网络超时"; break;
                        case SpeechRecognizer.ERROR_NO_MATCH:
                        case SpeechRecognizer.ERROR_SPEECH_TIMEOUT: msg = "no-speech"; break;
                        default: msg = "语音识别错误(" + error + ")"; break;
                    }
                    emitSpeech("", false, msg);
                }

                @Override
                public void onPartialResults(Bundle partialResults) {
                    ArrayList<String> list = partialResults.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    if (list != null && !list.isEmpty() && !list.get(0).trim().isEmpty()) {
                        emitSpeech(list.get(0).trim(), false, "");
                    }
                }

                @Override
                public void onResults(Bundle results) {
                    ArrayList<String> list = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    if (list != null && !list.isEmpty() && !list.get(0).trim().isEmpty()) {
                        emitSpeech(list.get(0).trim(), true, "");
                    } else {
                        emitSpeech("", false, "no-speech");
                    }
                }
            });
            Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN");
            intent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
            intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            speechRecognizer.startListening(intent);
        });
    }

    private void stopNativeSpeech() {
        runOnUiThread(() -> {
            if (speechRecognizer != null) {
                try { speechRecognizer.stopListening(); } catch (Exception ignored) {}
                try { speechRecognizer.cancel(); } catch (Exception ignored) {}
                try { speechRecognizer.destroy(); } catch (Exception ignored) {}
                speechRecognizer = null;
            }
        });
    }

    @Override
    protected void onDestroy() {
        polling = false;
        pollHandler.removeCallbacksAndMessages(null);
        stopNativeSpeech();
        super.onDestroy();
    }

    private void applySystemBars(final boolean dark) {
        runOnUiThread(() -> {
            Window w = getWindow();
            int bg = dark ? Color.parseColor("#111214") : Color.WHITE;
            w.setStatusBarColor(bg);
            w.setNavigationBarColor(bg);
            root.setBackgroundColor(bg);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                View decor = w.getDecorView();
                int flags = decor.getSystemUiVisibility();
                if (dark) {
                    flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                } else {
                    flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                }
                decor.setSystemUiVisibility(flags);
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                View decor = w.getDecorView();
                int flags = decor.getSystemUiVisibility();
                if (dark) {
                    flags &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                } else {
                    flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                }
                decor.setSystemUiVisibility(flags);
            }
        });
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable rounded(int color, int radiusDp, int strokeColor, int strokePx) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(radiusDp));
        if (strokePx > 0) d.setStroke(strokePx, strokeColor);
        return d;
    }

    private void showSetup(boolean isError) {
        root.removeAllViews();
        setupView = new LinearLayout(this);
        setupView.setOrientation(LinearLayout.VERTICAL);
        setupView.setGravity(Gravity.CENTER_HORIZONTAL);
        setupView.setPadding(dp(28), dp(72), dp(28), dp(28));
        setupView.setBackgroundColor(Color.WHITE);

        TextView badge = new TextView(this);
        badge.setText("林");
        badge.setTextSize(32);
        badge.setTextColor(Color.WHITE);
        badge.setTypeface(Typeface.DEFAULT_BOLD);
        badge.setGravity(Gravity.CENTER);
        badge.setBackground(rounded(Color.parseColor("#0074E8"), 36, 0, 0));
        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(dp(72), dp(72));
        bp.bottomMargin = dp(18);
        setupView.addView(badge, bp);

        TextView title = new TextView(this);
        title.setText("连接你的林泽");
        title.setTextSize(22);
        title.setGravity(Gravity.CENTER);
        title.setTextColor(Color.parseColor("#111112"));
        title.setTypeface(Typeface.DEFAULT_BOLD);
        setupView.addView(title);

        TextView sub = new TextView(this);
        sub.setText(isError
                ? "连不上服务端了，确认电脑上的林泽服务正在运行，并且设备在同一个 Wi‑Fi 或 Tailscale 内网。"
                : "输入电脑上林泽服务端的局域网或 Tailscale 地址（例如 http://192.168.31.131:8765）");
        sub.setTextSize(13.5f);
        sub.setTextColor(Color.parseColor(isError ? "#DC2626" : "#6B7280"));
        sub.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        sp.topMargin = dp(8);
        sp.bottomMargin = dp(24);
        setupView.addView(sub, sp);

        EditText urlInput = new EditText(this);
        urlInput.setHint("http://192.168.1.x:8765");
        urlInput.setText(prefs.getString(KEY_URL, "http://"));
        urlInput.setSingleLine(true);
        urlInput.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        urlInput.setTextColor(Color.parseColor("#111112"));
        urlInput.setHintTextColor(Color.parseColor("#9CA3AF"));
        urlInput.setPadding(dp(16), dp(14), dp(16), dp(14));
        urlInput.setBackground(rounded(Color.parseColor("#F3F4F6"), 16, Color.parseColor("#E5E7EB"), 2));
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        ip.bottomMargin = dp(12);
        setupView.addView(urlInput, ip);

        EditText tokenInput = new EditText(this);
        tokenInput.setHint("访问令牌 access_token（可选）");
        tokenInput.setText(prefs.getString(KEY_TOKEN, ""));
        tokenInput.setSingleLine(true);
        tokenInput.setTextColor(Color.parseColor("#111112"));
        tokenInput.setHintTextColor(Color.parseColor("#9CA3AF"));
        tokenInput.setPadding(dp(16), dp(14), dp(16), dp(14));
        tokenInput.setBackground(rounded(Color.parseColor("#F3F4F6"), 16, Color.parseColor("#E5E7EB"), 2));
        LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tp.bottomMargin = dp(20);
        setupView.addView(tokenInput, tp);

        Button go = new Button(this);
        go.setText("进入聊天");
        go.setTextSize(15);
        go.setAllCaps(false);
        go.setTextColor(Color.WHITE);
        go.setTypeface(Typeface.DEFAULT_BOLD);
        go.setBackground(rounded(Color.parseColor("#0074E8"), 28, 0, 0));
        LinearLayout.LayoutParams gp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(50));
        setupView.addView(go, gp);

        go.setOnClickListener(v -> {
            String raw = urlInput.getText().toString().trim();
            if (!raw.startsWith("http://") && !raw.startsWith("https://")) {
                raw = "http://" + raw;
            }
            if (raw.length() < 10) {
                Toast.makeText(this, "请输入正确的服务地址", Toast.LENGTH_SHORT).show();
                return;
            }
            String tok = tokenInput.getText().toString().trim();
            prefs.edit().putString(KEY_URL, raw).putString(KEY_TOKEN, tok).apply();
            openWeb(raw, tok);
        });

        root.addView(setupView);
    }

    private void openWeb(String baseUrl, String token) {
        root.removeAllViews();
        if (webView == null) {
            webView = new WebView(this);
            WebSettings s = webView.getSettings();
            s.setJavaScriptEnabled(true);
            s.setDomStorageEnabled(true);
            s.setDatabaseEnabled(true);
            s.setAllowFileAccess(false);
            s.setUseWideViewPort(true);
            s.setLoadWithOverviewMode(true);
            s.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
            s.setCacheMode(WebSettings.LOAD_DEFAULT);
            s.setUserAgentString(s.getUserAgentString() + " MuseAndroid/1.0");

            webView.addJavascriptInterface(new Object() {
                @JavascriptInterface
                public void setTheme(boolean dark) {
                    applySystemBars(dark);
                }

                @JavascriptInterface
                public void openServerSetup() {
                    runOnUiThread(() -> showSetup(false));
                }

                @JavascriptInterface
                public boolean hasNativeSpeech() {
                    try {
                        return SpeechRecognizer.isRecognitionAvailable(MainActivity.this);
                    } catch (Exception e) {
                        return false;
                    }
                }

                @JavascriptInterface
                public void startSpeech() {
                    startNativeSpeech();
                }

                @JavascriptInterface
                public void stopSpeech() {
                    stopNativeSpeech();
                }

                @JavascriptInterface
                public void requestMicPermission() {
                    runOnUiThread(() -> {
                        if (Build.VERSION.SDK_INT >= 23
                                && checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) {
                            requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, REQ_RECORD_AUDIO);
                        } else {
                            // Open App settings so user can toggle Mic permission directly
                            Intent i = new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
                            i.setData(Uri.fromParts("package", getPackageName(), null));
                            startActivity(i);
                        }
                    });
                }
            }, "MuseNative");

            webView.setWebViewClient(new WebViewClient() {
                @Override
                public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                    Uri u = req.getUrl();
                    String curHost = Uri.parse(baseUrl).getHost();
                    if (u.getHost() != null && curHost != null && !u.getHost().equals(curHost)) {
                        startActivity(new Intent(Intent.ACTION_VIEW, u));
                        return true;
                    }
                    return false;
                }

                @Override
                public void onPageFinished(WebView view, String url) {
                    reconnecting = false;
                    hideOfflineBanner();
                }

                @Override
                public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                    if (req.isForMainFrame()) {
                        showOfflineAndRetry(baseUrl, token);
                    }
                }
            });

            webView.setWebChromeClient(new WebChromeClient() {
                @Override
                public void onPermissionRequest(PermissionRequest request) {
                    runOnUiThread(() -> {
                        if (Build.VERSION.SDK_INT >= 23
                                && checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) {
                            requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, REQ_RECORD_AUDIO);
                        }
                        request.grant(request.getResources());
                    });
                }

                @Override
                public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> cb, FileChooserParams params) {
                    fileCallback = cb;
                    Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("*/*");
                    startActivityForResult(Intent.createChooser(i, "选择文件"), FILE_CHOOSER);
                    return true;
                }
            });
        }

        String target = baseUrl.endsWith("/") ? baseUrl : baseUrl + "/";
        if (token != null && !token.isEmpty()) {
            target += "?token=" + Uri.encode(token);
        }
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        webView.loadUrl(target);
        startNotificationPoller(baseUrl, token);
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        if (req == FILE_CHOOSER && fileCallback != null) {
            Uri[] out = (res == RESULT_OK && data != null && data.getData() != null)
                    ? new Uri[]{data.getData()} : null;
            fileCallback.onReceiveValue(out);
            fileCallback = null;
        }
        super.onActivityResult(req, res, data);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.getParent() != null) {
            webView.evaluateJavascript(
                    "(function(){if(window.__handleBack)return !!window.__handleBack();return false;})()",
                    value -> {
                        if (!"true".equals(value)) {
                            if (webView.canGoBack()) {
                                webView.goBack();
                            } else {
                                new AlertDialog.Builder(this)
                                        .setTitle("林泽")
                                        .setItems(new String[]{"切换服务器地址", "刷新页面", "退出应用"}, (d, which) -> {
                                            if (which == 0) showSetup(false);
                                            else if (which == 1) webView.reload();
                                            else finish();
                                        })
                                        .show();
                            }
                        }
                    });
        } else {
            super.onBackPressed();
        }
    }
}
