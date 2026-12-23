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
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;

/** True native full-screen voice call activity with hardware-accelerated OrbView & MiniMax TTS playback. */
public class CallActivity extends Activity {
    private static final int REQ_MIC = 2001;
    private ApiClient api;
    private OrbView orb;
    private TextView stateTv, captionTv;
    private SpeechRecognizer sr;
    private MediaPlayer mp;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean active = true;
    private boolean busyTurn = false;
    private int cid = 1;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        api = new ApiClient(this);
        cid = getIntent().getIntExtra("cid", 1);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setPadding(UiKit.dp(this, 24), UiKit.dp(this, 36), UiKit.dp(this, 24), UiKit.dp(this, 28));
        UiKit.applyEdgeToEdge(this, root, Color.parseColor("#0C0E12"), false);

        orb = new OrbView(this);
        LinearLayout.LayoutParams op = new LinearLayout.LayoutParams(UiKit.dp(this, 210), UiKit.dp(this, 210));
        op.topMargin = UiKit.dp(this, 30);
        root.addView(orb, op);

        TextView nameTv = new TextView(this);
        nameTv.setText("林泽");
        nameTv.setTextSize(23);
        nameTv.setTypeface(Typeface.DEFAULT_BOLD);
        nameTv.setTextColor(Color.WHITE);
        nameTv.setGravity(Gravity.CENTER);
        root.addView(nameTv);

        stateTv = new TextView(this);
        stateTv.setText("正在准备麦克风…");
        stateTv.setTextSize(13.5f);
        stateTv.setTextColor(Color.parseColor("#B3FFFFFF"));
        stateTv.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams stp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        stp.topMargin = UiKit.dp(this, 6);
        root.addView(stateTv, stp);

        captionTv = new TextView(this);
        captionTv.setText("");
        captionTv.setTextSize(14.5f);
        captionTv.setTextColor(Color.parseColor("#E6FFFFFF"));
        captionTv.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1);
        cp.topMargin = UiKit.dp(this, 18);
        root.addView(captionTv, cp);

        // Fallback text input inside call screen
        LinearLayout inputRow = new LinearLayout(this);
        inputRow.setOrientation(LinearLayout.HORIZONTAL);
        inputRow.setGravity(Gravity.CENTER_VERTICAL);
        inputRow.setBackground(UiKit.round(this, Color.parseColor("#1FFFFFFF"), 24, Color.parseColor("#33FFFFFF"), 1));
        inputRow.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 4), UiKit.dp(this, 6), UiKit.dp(this, 4));
        EditText et = new EditText(this);
        et.setHint("说不了？直接在这里打字对他说…");
        et.setHintTextColor(Color.parseColor("#88FFFFFF"));
        et.setTextColor(Color.WHITE);
        et.setTextSize(13.5f);
        et.setBackground(null);
        et.setSingleLine(true);
        et.setImeOptions(EditorInfo.IME_ACTION_SEND);
        inputRow.addView(et, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        Button sendBtn = new Button(this);
        sendBtn.setText("发送");
        sendBtn.setTextColor(Color.WHITE);
        sendBtn.setAllCaps(false);
        sendBtn.setBackground(UiKit.round(this, UiKit.ACCENT, 18, 0, 0));
        inputRow.addView(sendBtn, new LinearLayout.LayoutParams(UiKit.dp(this, 64), UiKit.dp(this, 36)));
        LinearLayout.LayoutParams irp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        irp.bottomMargin = UiKit.dp(this, 16);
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

        LinearLayout btnRow = new LinearLayout(this);
        btnRow.setOrientation(LinearLayout.HORIZONTAL);
        btnRow.setGravity(Gravity.CENTER);
        Button retryBtn = new Button(this);
        retryBtn.setText("打断 / 重说");
        retryBtn.setTextColor(Color.WHITE);
        retryBtn.setAllCaps(false);
        retryBtn.setBackground(UiKit.round(this, Color.parseColor("#2BFFFFFF"), 24, 0, 0));
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(UiKit.dp(this, 132), UiKit.dp(this, 48));
        rp.rightMargin = UiKit.dp(this, 14);
        btnRow.addView(retryBtn, rp);

        Button hangBtn = new Button(this);
        hangBtn.setText("挂断");
        hangBtn.setTextColor(Color.WHITE);
        hangBtn.setAllCaps(false);
        hangBtn.setBackground(UiKit.round(this, UiKit.DANGER, 24, 0, 0));
        btnRow.addView(hangBtn, new LinearLayout.LayoutParams(UiKit.dp(this, 132), UiKit.dp(this, 48)));
        root.addView(btnRow);

        retryBtn.setOnClickListener(v -> {
            stopAudio();
            busyTurn = false;
            startListen();
        });
        hangBtn.setOnClickListener(v -> finish());

        setContentView(root);
        startListen();
    }

    private void startListen() {
        if (!active) return;
        if (Build.VERSION.SDK_INT >= 23
                && checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) {
            stateTv.setText("请在弹窗里点「允许」麦克风权限");
            requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, REQ_MIC);
            return;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            stateTv.setText("未检测到系统语音识别引擎\n（点下方「打断 / 重说」查看开启/安装指引，或用下方文字框输入）");
            stateTv.setOnClickListener(v -> showSpeechGuide());
            showSpeechGuide();
            return;
        }
        stopListen();
        orb.setMode(OrbView.MODE_LISTENING);
        stateTv.setText("正在听你说…");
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
                    stateTv.setText("缺少麦克风权限，正在跳转设置…");
                    Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
                    i.setData(Uri.fromParts("package", getPackageName(), null));
                    startActivity(i);
                } else {
                    stateTv.setText("系统语音识别暂不可用(" + error + ")，可用下方文字框对他说");
                }
            }
        });
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN");
        intent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        sr.startListening(intent);
    }

    private void handleHeard(String text) {
        if (!active || busyTurn) return;
        busyTurn = true;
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
        new android.app.AlertDialog.Builder(this)
                .setTitle("如何开启手机语音识别")
                .setMessage("Android 11+ 部分精简/国产系统需要启用或安装一次语音识别引擎：\n\n"
                        + "1. 小米 / HyperOS：设置 → 更多设置 → 语言与输入法 → 语音识别引擎，选「小米语音 / 讯飞 / Google」；\n"
                        + "2. 若列表为空：在应用商店搜索安装「讯飞语记」或「Speech Services by Google」；\n"
                        + "3. 回到本页面点「打断 / 重说」即可实时说话。\n\n"
                        + "（也可以直接用下方文字框给林泽发话，同样会有语音回复！）")
                .setPositiveButton("打开系统输入设置", (d, w) -> {
                    try { startActivity(new Intent(Settings.ACTION_INPUT_METHOD_SETTINGS)); }
                    catch (Exception ignored) { startActivity(new Intent(Settings.ACTION_SETTINGS)); }
                })
                .setNegativeButton("知道了", null)
                .show();
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] res) {
        if (req == REQ_MIC && res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED) {
            startListen();
        } else {
            stateTv.setText("未获得麦克风权限，可在上方打字对话");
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
