package com.muse.agent;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;

/**
 * Modern full-screen dark voice call screen with hardware-accelerated OrbView & MiniMax TTS playback.
 * Never auto-redirects users to Android App Info settings!
 */
public class CallActivity extends Activity {
    private static final int REQ_MIC = 2001;
    private ApiClient api;
    private OrbView orb;
    private TextView stateTv, captionTv, guideChip;
    private SpeechRecognizer sr;
    private MediaPlayer mp;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean active = true;
    private boolean busyTurn = false;
    private boolean needAppSettings = false;
    private int cid = 1;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        api = new ApiClient(this);
        cid = getIntent().getIntExtra("cid", 1);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setPadding(UiKit.dp(this, 22), UiKit.dp(this, 16), UiKit.dp(this, 22), UiKit.dp(this, 26));
        UiKit.applyEdgeToEdge(this, root, Color.parseColor("#0B0D12"), false);

        // Minimal top row with live badge + close
        FrameLayout top = new FrameLayout(this);
        LinearLayout pill = new LinearLayout(this);
        pill.setOrientation(LinearLayout.HORIZONTAL);
        pill.setGravity(Gravity.CENTER_VERTICAL);
        pill.setBackground(UiKit.round(this, Color.parseColor("#1AFFFFFF"), 18, Color.parseColor("#22FFFFFF"), 1));
        pill.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 6), UiKit.dp(this, 12), UiKit.dp(this, 6));
        View dot = new View(this);
        dot.setBackground(UiKit.round(this, Color.parseColor("#22C55E"), 4, 0, 0));
        LinearLayout.LayoutParams dp = new LinearLayout.LayoutParams(UiKit.dp(this, 7), UiKit.dp(this, 7));
        dp.rightMargin = UiKit.dp(this, 6);
        pill.addView(dot, dp);
        TextView liveTv = new TextView(this);
        liveTv.setText("实时语音");
        liveTv.setTextSize(12);
        liveTv.setTextColor(Color.parseColor("#D1D5DB"));
        pill.addView(liveTv);
        top.addView(pill, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));

        FrameLayout closeTop = new FrameLayout(this);
        closeTop.setBackground(UiKit.darkRipple(this, Color.parseColor("#1FFFFFFF"), 20));
        closeTop.addView(new IconView(this, IconView.Kind.CLOSE, Color.parseColor("#E5E7EB")),
                new FrameLayout.LayoutParams(UiKit.dp(this, 18), UiKit.dp(this, 18), Gravity.CENTER));
        closeTop.setOnClickListener(v -> finish());
        top.addView(closeTop, new FrameLayout.LayoutParams(UiKit.dp(this, 40), UiKit.dp(this, 40), Gravity.END | Gravity.CENTER_VERTICAL));
        root.addView(top, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, UiKit.dp(this, 44)));

        orb = new OrbView(this);
        LinearLayout.LayoutParams op = new LinearLayout.LayoutParams(UiKit.dp(this, 224), UiKit.dp(this, 224));
        op.topMargin = UiKit.dp(this, 36);
        root.addView(orb, op);

        TextView nameTv = new TextView(this);
        nameTv.setText("林泽");
        nameTv.setTextSize(24);
        nameTv.setTypeface(Typeface.DEFAULT_BOLD);
        nameTv.setTextColor(Color.WHITE);
        nameTv.setGravity(Gravity.CENTER);
        root.addView(nameTv);

        stateTv = new TextView(this);
        stateTv.setText("正在准备麦克风…");
        stateTv.setTextSize(13.5f);
        stateTv.setTextColor(Color.parseColor("#A1A8B3"));
        stateTv.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams stp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        stp.topMargin = UiKit.dp(this, 8);
        root.addView(stateTv, stp);

        // Optional inline helper pill (never auto-hijacks the user to App Info!)
        guideChip = new TextView(this);
        guideChip.setVisibility(View.GONE);
        guideChip.setText("查看开启指引");
        guideChip.setTextSize(12.5f);
        guideChip.setTextColor(Color.parseColor("#93C5FD"));
        guideChip.setBackground(UiKit.darkRipple(this, Color.parseColor("#1A3B82F6"), 18));
        guideChip.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 8), UiKit.dp(this, 16), UiKit.dp(this, 8));
        LinearLayout.LayoutParams gcp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        gcp.topMargin = UiKit.dp(this, 12);
        root.addView(guideChip, gcp);
        guideChip.setOnClickListener(v -> {
            if (needAppSettings) openAppPermissions();
            else showSpeechGuide();
        });

        captionTv = new TextView(this);
        captionTv.setText("");
        captionTv.setTextSize(15);
        captionTv.setLineSpacing(UiKit.dp(this, 4), 1f);
        captionTv.setTextColor(Color.parseColor("#F1F5F9"));
        captionTv.setGravity(Gravity.CENTER);
        captionTv.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 12), UiKit.dp(this, 12), UiKit.dp(this, 12));
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1);
        cp.topMargin = UiKit.dp(this, 10);
        root.addView(captionTv, cp);

        // Sleek dark glass fallback input bar
        LinearLayout inputRow = new LinearLayout(this);
        inputRow.setOrientation(LinearLayout.HORIZONTAL);
        inputRow.setGravity(Gravity.CENTER_VERTICAL);
        inputRow.setBackground(UiKit.round(this, Color.parseColor("#18FFFFFF"), 26, Color.parseColor("#2AFFFFFF"), 1));
        inputRow.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 4), UiKit.dp(this, 5), UiKit.dp(this, 4));
        EditText et = new EditText(this);
        et.setHint("说不了？在这里直接打字对他说…");
        et.setHintTextColor(Color.parseColor("#7E8796"));
        et.setTextColor(Color.WHITE);
        et.setTextSize(14);
        et.setBackground(null);
        et.setSingleLine(true);
        et.setImeOptions(EditorInfo.IME_ACTION_SEND);
        inputRow.addView(et, new LinearLayout.LayoutParams(0, UiKit.dp(this, 42), 1));

        FrameLayout sendBtn = new FrameLayout(this);
        sendBtn.setBackground(UiKit.darkRipple(this, UiKit.ACCENT, 20));
        sendBtn.addView(new IconView(this, IconView.Kind.SEND, Color.WHITE),
                new FrameLayout.LayoutParams(UiKit.dp(this, 18), UiKit.dp(this, 18), Gravity.CENTER));
        inputRow.addView(sendBtn, new LinearLayout.LayoutParams(UiKit.dp(this, 38), UiKit.dp(this, 38)));

        LinearLayout.LayoutParams irp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        irp.bottomMargin = UiKit.dp(this, 22);
        root.addView(inputRow, irp);

        sendBtn.setOnClickListener(v -> {
            String t = et.getText().toString().trim();
            if (t.isEmpty()) return;
            et.setText("");
            handleHeard(t);
        });
        et.setOnEditorActionListener((v, actId, ev) -> {
            if (actId == EditorInfo.IME_ACTION_SEND) { sendBtn.performClick(); return true; }
            return false;
        });

        // Modern circular call action controls
        LinearLayout btnRow = new LinearLayout(this);
        btnRow.setOrientation(LinearLayout.HORIZONTAL);
        btnRow.setGravity(Gravity.CENTER);

        View retryCol = makeCallAction(IconView.Kind.MIC, Color.parseColor("#242936"), Color.WHITE, "重说", v -> {
            stopAudio();
            busyTurn = false;
            startListen();
        });
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rp.rightMargin = UiKit.dp(this, 44);
        btnRow.addView(retryCol, rp);

        View hangCol = makeCallAction(IconView.Kind.CLOSE, Color.parseColor("#EF4444"), Color.WHITE, "挂断", v -> finish());
        btnRow.addView(hangCol);
        root.addView(btnRow);

        setContentView(root);
        startListen();
    }

    private View makeCallAction(IconView.Kind kind, int bg, int fg, String label, View.OnClickListener click) {
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setGravity(Gravity.CENTER_HORIZONTAL);
        FrameLayout circle = new FrameLayout(this);
        circle.setBackground(UiKit.darkRipple(this, bg, 32));
        circle.addView(new IconView(this, kind, fg),
                new FrameLayout.LayoutParams(UiKit.dp(this, 26), UiKit.dp(this, 26), Gravity.CENTER));
        circle.setOnClickListener(click);
        col.addView(circle, new LinearLayout.LayoutParams(UiKit.dp(this, 64), UiKit.dp(this, 64)));
        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(12);
        tv.setGravity(Gravity.CENTER);
        tv.setTextColor(Color.parseColor("#CBD5E1"));
        tv.setPadding(0, UiKit.dp(this, 8), 0, 0);
        col.addView(tv, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return col;
    }

    private void showGuidePill(String text, boolean isAppPerm) {
        needAppSettings = isAppPerm;
        guideChip.setText(text);
        guideChip.setVisibility(View.VISIBLE);
    }

    private void startListen() {
        if (!active) return;
        guideChip.setVisibility(View.GONE);
        if (Build.VERSION.SDK_INT >= 23
                && checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) {
            orb.setMode(OrbView.MODE_IDLE);
            stateTv.setText("需要麦克风权限才能语音对话");
            showGuidePill("手动打开权限设置", true);
            requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, REQ_MIC);
            return;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            orb.setMode(OrbView.MODE_IDLE);
            stateTv.setText("这台手机暂未启用语音识别引擎\n可直接用下方文字框对林泽说话（也会语音回复）");
            showGuidePill("如何开启语音识别", false);
            return;
        }
        stopListen();
        orb.setMode(OrbView.MODE_LISTENING);
        stateTv.setText("正在听你说…");
        try {
            sr = SpeechRecognizer.createSpeechRecognizer(this);
            sr.setRecognitionListener(new RecognitionListener() {
                @Override public void onReadyForSpeech(Bundle params) {}
                @Override public void onBeginningOfSpeech() {}
                @Override public void onBufferReceived(byte[] buffer) {}
                @Override public void onEndOfSpeech() {}
                @Override public void onEvent(int eventType, Bundle params) {}
                @Override public void onRmsChanged(float rmsdB) {
                    orb.setLevel(Math.max(0f, Math.min(1f, (rmsdB + 2f) / 14f)));
                }
                @Override public void onPartialResults(Bundle pr) {
                    ArrayList<String> list = pr.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    if (list != null && !list.isEmpty()) captionTv.setText("你：" + list.get(0));
                }
                @Override public void onResults(Bundle r) {
                    ArrayList<String> list = r.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    if (list != null && !list.isEmpty() && !list.get(0).trim().isEmpty()) {
                        handleHeard(list.get(0).trim());
                    } else if (active && !busyTurn) {
                        handler.postDelayed(CallActivity.this::startListen, 350);
                    }
                }
                @Override public void onError(int error) {
                    if (!active || busyTurn) return;
                    if (error == SpeechRecognizer.ERROR_NO_MATCH || error == SpeechRecognizer.ERROR_SPEECH_TIMEOUT) {
                        stateTv.setText("没听到说话，再说一次吧…");
                        handler.postDelayed(CallActivity.this::startListen, 400);
                    } else if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                        // NEVER auto-jump to Android App Info! Keep user inside the call screen.
                        orb.setMode(OrbView.MODE_IDLE);
                        boolean appGranted = Build.VERSION.SDK_INT < 23
                                || checkSelfPermission("android.permission.RECORD_AUDIO") == PackageManager.PERMISSION_GRANTED;
                        if (appGranted) {
                            stateTv.setText("系统语音识别服务没有录音权限\n可直接用下方文字框说话，或点击查看指引");
                            showGuidePill("查看开启指引", false);
                        } else {
                            stateTv.setText("未开启麦克风权限\n可直接用下方文字框说话，或手动前往设置");
                            showGuidePill("去开启麦克风权限", true);
                        }
                    } else {
                        orb.setMode(OrbView.MODE_IDLE);
                        stateTv.setText("系统语音识别暂不可用（" + error + "）\n可直接用下方文字框对林泽说话");
                        showGuidePill("如何开启语音识别", false);
                    }
                }
            });
            Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN");
            intent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
            intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            sr.startListening(intent);
        } catch (Throwable t) {
            orb.setMode(OrbView.MODE_IDLE);
            stateTv.setText("语音服务启动失败，可用下方文字框对林泽说话");
            showGuidePill("查看开启指引", false);
        }
    }

    private void openAppPermissions() {
        try {
            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
            i.setData(Uri.fromParts("package", getPackageName(), null));
            startActivity(i);
        } catch (Exception ignored) {}
    }

    private void handleHeard(String text) {
        if (!active || busyTurn) return;
        busyTurn = true;
        guideChip.setVisibility(View.GONE);
        stopListen();
        orb.setMode(OrbView.MODE_THINKING);
        stateTv.setText("林泽正在思考…");
        captionTv.setText("你：" + text);
        new Thread(() -> {
            String reply;
            try {
                JSONObject body = new JSONObject();
                body.put("text", text);
                body.put("conversation_id", cid);
                ApiClient.Resp r = api.postJson("/api/chat", body, 90000);
                reply = r.json.optString("reply", r.json.optString("error", "……"));
            } catch (Exception e) {
                reply = "请求失败：" + e.getMessage();
            }
            final String fReply = reply;
            runOnUiThread(() -> {
                if (!active) return;
                captionTv.setText(fReply);
                orb.setMode(OrbView.MODE_SPEAKING);
                stateTv.setText("林泽正在说话…");
            });
            playTts(fReply);
        }).start();
    }

    private void playTts(String text) {
        try {
            JSONObject body = new JSONObject();
            body.put("text", text);
            ApiClient.Resp r = api.postBytes("/api/tts", body, 45000);
            if (r.code == 200 && r.bytes != null && r.bytes.length > 0 && active) {
                String ext = (r.contentType != null && r.contentType.contains("wav")) ? ".wav" : ".mp3";
                File f = new File(getCacheDir(), "call_tts" + ext);
                FileOutputStream fos = new FileOutputStream(f);
                fos.write(r.bytes);
                fos.close();
                runOnUiThread(() -> {
                    if (!active) return;
                    try {
                        stopAudio();
                        mp = new MediaPlayer();
                        mp.setDataSource(f.getAbsolutePath());
                        mp.setOnCompletionListener(p -> { busyTurn = false; if (active) startListen(); });
                        mp.setOnErrorListener((p, w, e) -> { busyTurn = false; if (active) startListen(); return true; });
                        mp.prepare();
                        mp.start();
                    } catch (Exception e) {
                        busyTurn = false;
                        if (active) startListen();
                    }
                });
                return;
            }
        } catch (Exception ignored) {}
        runOnUiThread(() -> { busyTurn = false; if (active) handler.postDelayed(this::startListen, 1000); });
    }

    private void showSpeechGuide() {
        Sheet.Handle h = Sheet.create(this, "开启手机语音识别", "小米 / HyperOS 部分系统需手动启用一次", true, false);
        TextView msg = new TextView(this);
        msg.setText("1. 打开系统「设置 → 更多设置 → 语言与输入法 → 语音识别引擎」，选择「小米语音 / 讯飞 / Google」。\n\n"
                + "2. 若引擎列表为空，在应用商店安装「讯飞语记」或「Speech Services by Google」，并允许它的录音权限。\n\n"
                + "3. 返回通话页点「重说」即可实时对话。\n\n"
                + "（不想折腾也可以直接用下方文字框发话，林泽同样会用语音回复你）");
        msg.setTextSize(13.5f);
        msg.setLineSpacing(UiKit.dp(this, 3), 1f);
        msg.setTextColor(Color.parseColor("#CBD5E1"));
        LinearLayout.LayoutParams mp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        mp.bottomMargin = UiKit.dp(this, 16);
        h.body.addView(msg, mp);

        h.body.addView(Sheet.primaryBtn(this, "打开系统输入法设置", UiKit.ACCENT, Color.WHITE, v -> {
            h.dismiss();
            try { startActivity(new Intent(Settings.ACTION_INPUT_METHOD_SETTINGS)); }
            catch (Exception ignored) { startActivity(new Intent(Settings.ACTION_SETTINGS)); }
        }));
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] res) {
        if (req == REQ_MIC && res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED) {
            startListen();
        } else {
            orb.setMode(OrbView.MODE_IDLE);
            stateTv.setText("未获得麦克风权限，可直接用下方文字框对话");
            showGuidePill("去开启麦克风权限", true);
        }
    }

    private void stopListen() {
        if (sr != null) {
            try { sr.stopListening(); } catch (Exception ignored) {}
            try { sr.cancel(); } catch (Exception ignored) {}
            try { sr.destroy(); } catch (Exception ignored) {}
            sr = null;
        }
    }

    private void stopAudio() {
        if (mp != null) {
            try { mp.stop(); } catch (Exception ignored) {}
            try { mp.release(); } catch (Exception ignored) {}
            mp = null;
        }
    }

    @Override
    protected void onDestroy() {
        active = false;
        handler.removeCallbacksAndMessages(null);
        stopListen();
        stopAudio();
        super.onDestroy();
    }
}
