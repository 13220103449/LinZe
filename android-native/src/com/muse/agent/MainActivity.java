package com.muse.agent;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.GridLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;

/**
 * 100% Pure Native Android Client for 林泽 (ZERO WebView).
 * Minimal 3-tab ChatGPT-style navigation: Home(Feed) | Chat(Center) | Apps(2-col grid).
 */
public class MainActivity extends Activity {
    private static final int TAB_HOME = 0;
    private static final int TAB_CHAT = 1;
    private static final int TAB_APPS = 2;

    private ApiClient api;
    private FrameLayout contentHost;
    private View homeView, chatView, appsView;
    private LinearLayout chatStream, homeList;
    private ScrollView chatScroll;
    private EditText chatInput;
    private TextView tabHome, tabChat, tabApps, titleChip;
    private MediaPlayer mp;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private int curTab = TAB_CHAT;
    private int currentCid = 1;
    private int lastMsgId = 0;
    private boolean busy = false;
    private boolean polling = false;
    private JSONArray cachedBots = new JSONArray();
    private JSONArray cachedConvs = new JSONArray();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        api = new ApiClient(this);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        UiKit.applyEdgeToEdge(this, root, UiKit.BG, true);

        contentHost = new FrameLayout(this);
        root.addView(contentHost, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));

        homeView = buildHomeView();
        chatView = buildChatView();
        appsView = buildAppsView();
        contentHost.addView(homeView);
        contentHost.addView(chatView);
        contentHost.addView(appsView);

        root.addView(buildBottomNav());
        setContentView(root);

        switchTab(TAB_CHAT);
        bootstrapAuth();
    }

    private void bootstrapAuth() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/auth/status");
                if (r.ok() && r.json.optBoolean("authenticated", false)) {
                    runOnUiThread(() -> {
                        loadChatState();
                        startPoller();
                    });
                } else {
                    runOnUiThread(() -> {
                        startActivity(new Intent(this, LoginActivity.class));
                        finish();
                    });
                }
            } catch (Exception e) {
                runOnUiThread(() -> {
                    Toast.makeText(this, "暂时连不上服务器，点此重试或检查网络", Toast.LENGTH_LONG).show();
                    if (api.getCookie().isEmpty() && api.getToken().isEmpty()) {
                        startActivity(new Intent(this, LoginActivity.class));
                        finish();
                    }
                });
            }
        }).start();
    }

    // ------------------------------------------------------------------ Views
    private View buildChatView() {
        FrameLayout wrap = new FrameLayout(this);

        chatScroll = new ScrollView(this);
        chatScroll.setClipToPadding(false);
        chatScroll.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 62), UiKit.dp(this, 12), UiKit.dp(this, 16));
        chatStream = new LinearLayout(this);
        chatStream.setOrientation(LinearLayout.VERTICAL);
        chatScroll.addView(chatStream);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.addView(chatScroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        col.addView(buildComposer());
        wrap.addView(col, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // Sleek transparent gradient floating topbar (ChatGPT / Dot style)
        FrameLayout top = new FrameLayout(this);
        GradientDrawable fade = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{UiKit.BG, Color.argb(210, 244, 245, 247), Color.TRANSPARENT});
        top.setBackground(fade);
        top.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 8), UiKit.dp(this, 12), UiKit.dp(this, 10));

        TextView menuBtn = makeCircleBtn("≡", 18);
        menuBtn.setOnClickListener(v -> showConversationDrawer());
        top.addView(menuBtn, new FrameLayout.LayoutParams(
                UiKit.dp(this, 38), UiKit.dp(this, 38), Gravity.START | Gravity.CENTER_VERTICAL));

        titleChip = new TextView(this);
        titleChip.setText("🏀  林泽");
        titleChip.setTextSize(14.5f);
        titleChip.setTypeface(Typeface.DEFAULT_BOLD);
        titleChip.setTextColor(UiKit.TEXT);
        titleChip.setGravity(Gravity.CENTER);
        titleChip.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 7), UiKit.dp(this, 16), UiKit.dp(this, 7));
        titleChip.setBackground(UiKit.round(this, UiKit.PANEL, 20, UiKit.LINE, 1));
        titleChip.setElevation(UiKit.dp(this, 2));
        titleChip.setOnClickListener(v -> showBotsDialog());
        top.addView(titleChip, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));

        TextView callBtn = makeCircleBtn("📞", 16);
        callBtn.setOnClickListener(v -> {
            Intent i = new Intent(this, CallActivity.class);
            i.putExtra("cid", currentCid);
            startActivity(i);
        });
        top.addView(callBtn, new FrameLayout.LayoutParams(
                UiKit.dp(this, 38), UiKit.dp(this, 38), Gravity.END | Gravity.CENTER_VERTICAL));

        wrap.addView(top, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, UiKit.dp(this, 56), Gravity.TOP));
        return wrap;
    }

    private View buildComposer() {
        LinearLayout outer = new LinearLayout(this);
        outer.setOrientation(LinearLayout.HORIZONTAL);
        outer.setGravity(Gravity.CENTER_VERTICAL);
        outer.setBackgroundColor(UiKit.BG);
        outer.setPadding(UiKit.dp(this, 10), UiKit.dp(this, 6), UiKit.dp(this, 10), UiKit.dp(this, 8));

        LinearLayout pill = new LinearLayout(this);
        pill.setOrientation(LinearLayout.HORIZONTAL);
        pill.setGravity(Gravity.CENTER_VERTICAL);
        pill.setBackground(UiKit.round(this, UiKit.PANEL, 26, UiKit.LINE, 1));
        pill.setElevation(UiKit.dp(this, 2));
        pill.setPadding(UiKit.dp(this, 6), UiKit.dp(this, 4), UiKit.dp(this, 6), UiKit.dp(this, 4));

        TextView lockBtn = new TextView(this);
        lockBtn.setText("🔒");
        lockBtn.setTextSize(17);
        lockBtn.setGravity(Gravity.CENTER);
        lockBtn.setOnClickListener(v -> showVaultDialog());
        pill.addView(lockBtn, new LinearLayout.LayoutParams(UiKit.dp(this, 36), UiKit.dp(this, 36)));

        chatInput = new EditText(this);
        chatInput.setHint("向林泽发消息");
        chatInput.setHintTextColor(Color.parseColor("#9CA3AF"));
        chatInput.setTextColor(UiKit.TEXT);
        chatInput.setTextSize(15);
        chatInput.setBackground(null);
        chatInput.setMaxLines(4);
        chatInput.setPadding(UiKit.dp(this, 6), UiKit.dp(this, 8), UiKit.dp(this, 6), UiKit.dp(this, 8));
        chatInput.setImeOptions(EditorInfo.IME_ACTION_SEND);
        pill.addView(chatInput, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));

        TextView sendBtn = new TextView(this);
        sendBtn.setText("↑");
        sendBtn.setTextSize(18);
        sendBtn.setTypeface(Typeface.DEFAULT_BOLD);
        sendBtn.setTextColor(Color.WHITE);
        sendBtn.setGravity(Gravity.CENTER);
        sendBtn.setBackground(UiKit.round(this, UiKit.TEXT, 18, 0, 0));
        sendBtn.setOnClickListener(v -> sendMessage());
        pill.addView(sendBtn, new LinearLayout.LayoutParams(UiKit.dp(this, 36), UiKit.dp(this, 36)));

        chatInput.setOnEditorActionListener((v, actionId, ev) -> {
            if (actionId == EditorInfo.IME_ACTION_SEND) { sendMessage(); return true; }
            return false;
        });

        outer.addView(pill, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return outer;
    }

    private View buildHomeView() {
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(UiKit.BG);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 18), UiKit.dp(this, 16), UiKit.dp(this, 24));

        TextView h = new TextView(this);
        h.setText("主页与动态");
        h.setTextSize(22);
        h.setTypeface(Typeface.DEFAULT_BOLD);
        h.setTextColor(UiKit.TEXT);
        col.addView(h);

        TextView sub = new TextView(this);
        sub.setText("今日简报、提醒与待处理事项");
        sub.setTextSize(13);
        sub.setTextColor(UiKit.SUB);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        sp.bottomMargin = UiKit.dp(this, 14);
        col.addView(sub, sp);

        homeList = new LinearLayout(this);
        homeList.setOrientation(LinearLayout.VERTICAL);
        col.addView(homeList);
        sv.addView(col);
        return sv;
    }

    private View buildAppsView() {
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(UiKit.BG);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 18), UiKit.dp(this, 16), UiKit.dp(this, 24));

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        TextView h = new TextView(this);
        h.setText("功能中心");
        h.setTextSize(22);
        h.setTypeface(Typeface.DEFAULT_BOLD);
        h.setTextColor(UiKit.TEXT);
        header.addView(h, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        TextView setBtn = makeCircleBtn("⚙", 16);
        setBtn.setOnClickListener(v -> showSettingsDialog());
        header.addView(setBtn, new LinearLayout.LayoutParams(UiKit.dp(this, 38), UiKit.dp(this, 38)));
        LinearLayout.LayoutParams hp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hp.bottomMargin = UiKit.dp(this, 14);
        col.addView(header, hp);

        GridLayout grid = new GridLayout(this);
        grid.setColumnCount(2);
        addAppCard(grid, "🤖", "机器人团队", v -> showBotsDialog());
        addAppCard(grid, "👥", "多 Bot 群聊", v -> showGroupsDialog());
        addAppCard(grid, "🧠", "记忆库", v -> showMemoriesDialog());
        addAppCard(grid, "🔒", "安全保险箱", v -> showVaultDialog());
        addAppCard(grid, "📞", "实时语音通话", v -> {
            Intent i = new Intent(this, CallActivity.class);
            i.putExtra("cid", currentCid);
            startActivity(i);
        });
        addAppCard(grid, "🔄", "检查更新", v -> checkUpdateDialog());
        addAppCard(grid, "💬", "会话列表", v -> showConversationDrawer());
        addAppCard(grid, "⚙", "账号与设置", v -> showSettingsDialog());
        col.addView(grid);
        sv.addView(col);
        return sv;
    }

    private void addAppCard(GridLayout grid, String emoji, String title, View.OnClickListener onClick) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.round(this, UiKit.PANEL, 20, UiKit.LINE, 1));
        card.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 18), UiKit.dp(this, 16), UiKit.dp(this, 18));
        card.setElevation(UiKit.dp(this, 1));
        card.setOnClickListener(onClick);

        TextView ico = new TextView(this);
        ico.setText(emoji);
        ico.setTextSize(22);
        ico.setGravity(Gravity.CENTER);
        ico.setBackground(UiKit.round(this, UiKit.BG, 12, 0, 0));
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(UiKit.dp(this, 40), UiKit.dp(this, 40));
        ip.bottomMargin = UiKit.dp(this, 12);
        card.addView(ico, ip);

        TextView tv = new TextView(this);
        tv.setText(title);
        tv.setTextSize(15);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setTextColor(UiKit.TEXT);
        card.addView(tv);

        GridLayout.LayoutParams gp = new GridLayout.LayoutParams();
        gp.width = 0;
        gp.columnSpec = GridLayout.spec(GridLayout.UNDEFINED, 1f);
        int m = UiKit.dp(this, 6);
        gp.setMargins(m, m, m, m);
        grid.addView(card, gp);
    }

    private View buildBottomNav() {
        LinearLayout nav = new LinearLayout(this);
        nav.setOrientation(LinearLayout.HORIZONTAL);
        nav.setGravity(Gravity.CENTER);
        nav.setBackgroundColor(UiKit.PANEL);
        nav.setPadding(UiKit.dp(this, 24), UiKit.dp(this, 6), UiKit.dp(this, 24), UiKit.dp(this, 6));
        nav.setElevation(UiKit.dp(this, 6));

        tabHome = makeNavBtn("⌂", 22);
        tabChat = makeNavBtn("🏀", 21);
        tabApps = makeNavBtn("⊞", 21);
        tabHome.setOnClickListener(v -> switchTab(TAB_HOME));
        tabChat.setOnClickListener(v -> switchTab(TAB_CHAT));
        tabApps.setOnClickListener(v -> switchTab(TAB_APPS));

        nav.addView(wrapNavItem(tabHome, 56, 38));
        nav.addView(wrapNavItem(tabChat, 48, 44));
        nav.addView(wrapNavItem(tabApps, 56, 38));
        return nav;
    }

    private View wrapNavItem(TextView tv, int wDp, int hDp) {
        FrameLayout f = new FrameLayout(this);
        f.addView(tv, new FrameLayout.LayoutParams(UiKit.dp(this, wDp), UiKit.dp(this, hDp), Gravity.CENTER));
        return f;
    }

    private TextView makeNavBtn(String txt, int sp) {
        TextView tv = new TextView(this);
        tv.setText(txt);
        tv.setTextSize(sp);
        tv.setGravity(Gravity.CENTER);
        return tv;
    }

    private TextView makeCircleBtn(String txt, int sp) {
        TextView tv = new TextView(this);
        tv.setText(txt);
        tv.setTextSize(sp);
        tv.setTextColor(UiKit.TEXT);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(UiKit.round(this, UiKit.PANEL, 20, UiKit.LINE, 1));
        tv.setElevation(UiKit.dp(this, 2));
        return tv;
    }

    private void switchTab(int tab) {
        curTab = tab;
        homeView.setVisibility(tab == TAB_HOME ? View.VISIBLE : View.GONE);
        chatView.setVisibility(tab == TAB_CHAT ? View.VISIBLE : View.GONE);
        appsView.setVisibility(tab == TAB_APPS ? View.VISIBLE : View.GONE);

        tabHome.setBackground(tab == TAB_HOME ? UiKit.round(this, Color.parseColor("#ECEEF2"), 20, 0, 0) : null);
        tabHome.setTextColor(tab == TAB_HOME ? UiKit.TEXT : UiKit.SUB);
        tabChat.setBackground(UiKit.round(this, tab == TAB_CHAT ? UiKit.ACCENT : Color.parseColor("#ECEEF2"), 22, 0, 0));
        tabApps.setBackground(tab == TAB_APPS ? UiKit.round(this, Color.parseColor("#ECEEF2"), 20, 0, 0) : null);
        tabApps.setTextColor(tab == TAB_APPS ? UiKit.TEXT : UiKit.SUB);

        if (tab == TAB_HOME) loadHomeOverview();
    }

    // ------------------------------------------------------------------ Data
    private void loadChatState() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/state?cid=" + currentCid);
                if (r.code == 401) {
                    runOnUiThread(() -> { startActivity(new Intent(this, LoginActivity.class)); finish(); });
                    return;
                }
                if (!r.ok()) return;
                cachedBots = r.json.optJSONArray("bots") != null ? r.json.optJSONArray("bots") : new JSONArray();
                cachedConvs = r.json.optJSONArray("conversations") != null ? r.json.optJSONArray("conversations") : new JSONArray();
                JSONArray msgs = r.json.optJSONArray("messages");
                JSONArray pending = r.json.optJSONArray("pending");
                runOnUiThread(() -> {
                    String bn = r.json.optString("bot_name", "林泽");
                    titleChip.setText("🏀  " + bn);
                    chatStream.removeAllViews();
                    lastMsgId = 0;
                    if (msgs != null) {
                        for (int i = 0; i < msgs.length(); i++) {
                            JSONObject m = msgs.optJSONObject(i);
                            if (m != null) appendMessage(m);
                        }
                    }
                    if (pending != null) {
                        for (int i = 0; i < pending.length(); i++) {
                            JSONObject p = pending.optJSONObject(i);
                            if (p != null) appendPendingCard(p);
                        }
                    }
                    scrollChatBottom();
                });
            } catch (Exception ignored) {}
        }).start();
    }

    private void startPoller() {
        if (polling) return;
        polling = true;
        handler.postDelayed(new Runnable() {
            @Override public void run() {
                if (!polling) return;
                if (!busy && curTab == TAB_CHAT) {
                    new Thread(() -> {
                        try {
                            ApiClient.Resp r = api.getJson("/api/poll?after=" + lastMsgId + "&cid=" + currentCid);
                            if (r.ok()) {
                                JSONArray fresh = r.json.optJSONArray("messages");
                                if (fresh != null && fresh.length() > 0) {
                                    runOnUiThread(() -> {
                                        for (int i = 0; i < fresh.length(); i++) {
                                            JSONObject m = fresh.optJSONObject(i);
                                            if (m != null && m.optInt("id", 0) > lastMsgId) appendMessage(m);
                                        }
                                        scrollChatBottom();
                                    });
                                }
                            }
                        } catch (Exception ignored) {}
                    }).start();
                }
                handler.postDelayed(this, 6000);
            }
        }, 6000);
    }

    private void appendMessage(JSONObject m) {
        int id = m.optInt("id", 0);
        if (id > lastMsgId) lastMsgId = id;
        String role = m.optString("role", "assistant");
        String content = m.optString("content", "");
        boolean isMe = "user".equals(role);

        LinearLayout turn = new LinearLayout(this);
        turn.setOrientation(LinearLayout.VERTICAL);
        turn.setGravity(isMe ? Gravity.END : Gravity.START);
        LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tp.bottomMargin = UiKit.dp(this, 10);

        TextView b = new TextView(this);
        b.setText(content);
        b.setTextSize(15);
        b.setTextColor(isMe ? UiKit.TEXT : UiKit.TEXT);
        b.setLineSpacing(UiKit.dp(this, 3), 1f);
        b.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 10), UiKit.dp(this, 14), UiKit.dp(this, 10));
        b.setMaxWidth((int) (getResources().getDisplayMetrics().widthPixels * 0.80f));
        b.setTextIsSelectable(true);
        b.setBackground(UiKit.round(this, isMe ? UiKit.ACCENT_SOFT : UiKit.PANEL, 18,
                isMe ? 0 : UiKit.LINE, isMe ? 0 : 1));
        turn.addView(b);

        if (!isMe && !content.trim().isEmpty()) {
            TextView readBtn = new TextView(this);
            readBtn.setText("▶ 朗读");
            readBtn.setTextSize(11.5f);
            readBtn.setTextColor(UiKit.SUB);
            readBtn.setPadding(UiKit.dp(this, 8), UiKit.dp(this, 4), UiKit.dp(this, 8), UiKit.dp(this, 2));
            readBtn.setOnClickListener(v -> playTts(content, readBtn));
            turn.addView(readBtn);
        }
        chatStream.addView(turn, tp);
    }

    private void appendPendingCard(JSONObject p) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.round(this, Color.parseColor("#FFFBEB"), 16, Color.parseColor("#FCD34D"), 2));
        card.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 12), UiKit.dp(this, 14), UiKit.dp(this, 12));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = UiKit.dp(this, 10);

        TextView t = new TextView(this);
        t.setText("授权请求：" + p.optString("summary", p.optString("tool", "")));
        t.setTextSize(13.5f);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextColor(UiKit.TEXT);
        card.addView(t);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rp.topMargin = UiKit.dp(this, 8);
        Button allow = new Button(this);
        allow.setText("允许");
        allow.setTextColor(Color.WHITE);
        allow.setAllCaps(false);
        allow.setBackground(UiKit.round(this, UiKit.OK, 12, 0, 0));
        Button deny = new Button(this);
        deny.setText("拒绝");
        deny.setTextColor(UiKit.TEXT);
        deny.setAllCaps(false);
        deny.setBackground(UiKit.round(this, UiKit.PANEL, 12, UiKit.LINE, 1));
        LinearLayout.LayoutParams bp1 = new LinearLayout.LayoutParams(0, UiKit.dp(this, 36), 1);
        bp1.rightMargin = UiKit.dp(this, 8);
        row.addView(allow, bp1);
        row.addView(deny, new LinearLayout.LayoutParams(0, UiKit.dp(this, 36), 1));
        card.addView(row, rp);

        int pid = p.optInt("id", 0);
        allow.setOnClickListener(v -> resolvePending(pid, true));
        deny.setOnClickListener(v -> resolvePending(pid, false));
        chatStream.addView(card, lp);
    }

    private void resolvePending(int pid, boolean approve) {
        new Thread(() -> {
            try {
                JSONObject b = new JSONObject();
                b.put("id", pid);
                b.put("approve", approve);
                api.postJson("/api/pending/resolve", b);
                runOnUiThread(this::loadChatState);
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "操作失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void sendMessage() {
        String text = chatInput.getText().toString().trim();
        if (text.isEmpty() || busy) return;
        busy = true;
        chatInput.setText("");
        try {
            JSONObject tmp = new JSONObject();
            tmp.put("id", 0);
            tmp.put("role", "user");
            tmp.put("content", text);
            appendMessage(tmp);
        } catch (Exception ignored) {}
        TextView typing = new TextView(this);
        typing.setText("林泽正在思考…");
        typing.setTextSize(12.5f);
        typing.setTextColor(UiKit.SUB);
        typing.setPadding(UiKit.dp(this, 8), UiKit.dp(this, 2), 0, UiKit.dp(this, 10));
        chatStream.addView(typing);
        scrollChatBottom();

        new Thread(() -> {
            try {
                JSONObject body = new JSONObject();
                body.put("text", text);
                body.put("conversation_id", currentCid);
                ApiClient.Resp r = api.postJson("/api/chat", body, 120000);
                runOnUiThread(() -> {
                    busy = false;
                    chatStream.removeView(typing);
                    if (!r.ok()) {
                        Toast.makeText(this, "发送失败（HTTP " + r.code + "）", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    loadChatState();
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    busy = false;
                    chatStream.removeView(typing);
                    Toast.makeText(this, "网络异常：" + e.getMessage(), Toast.LENGTH_SHORT).show();
                });
            }
        }).start();
    }

    private void playTts(String text, TextView btn) {
        btn.setText("合成中…");
        new Thread(() -> {
            try {
                JSONObject body = new JSONObject();
                body.put("text", text);
                ApiClient.Resp r = api.postBytes("/api/tts", body, 45000);
                if (r.code == 200 && r.bytes != null && r.bytes.length > 0) {
                    String ext = (r.contentType != null && r.contentType.contains("wav")) ? ".wav" : ".mp3";
                    File f = new File(getCacheDir(), "chat_tts" + ext);
                    FileOutputStream fos = new FileOutputStream(f);
                    fos.write(r.bytes);
                    fos.close();
                    runOnUiThread(() -> {
                        try {
                            if (mp != null) { try { mp.stop(); mp.release(); } catch (Exception ignored) {} }
                            mp = new MediaPlayer();
                            mp.setDataSource(f.getAbsolutePath());
                            mp.setOnCompletionListener(p -> btn.setText("▶ 朗读"));
                            mp.setOnErrorListener((p, w, e) -> { btn.setText("▶ 朗读"); return true; });
                            mp.prepare();
                            mp.start();
                            btn.setText("■ 播放中");
                        } catch (Exception e) {
                            btn.setText("▶ 朗读");
                        }
                    });
                } else {
                    runOnUiThread(() -> {
                        btn.setText("▶ 朗读");
                        Toast.makeText(this, "语音合成失败", Toast.LENGTH_SHORT).show();
                    });
                }
            } catch (Exception e) {
                runOnUiThread(() -> {
                    btn.setText("▶ 朗读");
                    Toast.makeText(this, "语音异常：" + e.getMessage(), Toast.LENGTH_SHORT).show();
                });
            }
        }).start();
    }

    private void scrollChatBottom() {
        chatScroll.post(() -> chatScroll.fullScroll(View.FOCUS_DOWN));
    }

    private void loadHomeOverview() {
        homeList.removeAllViews();
        TextView loading = new TextView(this);
        loading.setText("加载中…");
        loading.setTextColor(UiKit.SUB);
        homeList.addView(loading);
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/overview");
                runOnUiThread(() -> {
                    homeList.removeAllViews();
                    if (!r.ok()) { addInfoCard(homeList, "加载失败", "HTTP " + r.code); return; }
                    addInfoCard(homeList, "今日提醒", String.valueOf(r.json.optInt("reminders_count", 0)) + " 条待办");
                    addInfoCard(homeList, "长期记忆", String.valueOf(r.json.optInt("memories_count", 0)) + " 条记忆");
                    addInfoCard(homeList, "待授权任务", String.valueOf(r.json.optInt("pending_count", 0)) + " 项");
                    addInfoCard(homeList, "机器人团队", String.valueOf(cachedBots.length()) + " 个员工 Bot");
                });
            } catch (Exception e) {
                runOnUiThread(() -> { homeList.removeAllViews(); addInfoCard(homeList, "网络异常", e.getMessage()); });
            }
        }).start();
    }

    private void addInfoCard(LinearLayout parent, String title, String body) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.round(this, UiKit.PANEL, 18, UiKit.LINE, 1));
        card.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 14), UiKit.dp(this, 16), UiKit.dp(this, 14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = UiKit.dp(this, 10);
        TextView t = new TextView(this);
        t.setText(title);
        t.setTextSize(13);
        t.setTextColor(UiKit.SUB);
        card.addView(t);
        TextView b = new TextView(this);
        b.setText(body);
        b.setTextSize(16);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setTextColor(UiKit.TEXT);
        card.addView(b);
        parent.addView(card, lp);
    }

    // ------------------------------------------------------------------ Native Dialogs
    private void showConversationDrawer() {
        String[] items = new String[cachedConvs.length() + 1];
        for (int i = 0; i < cachedConvs.length(); i++) {
            JSONObject c = cachedConvs.optJSONObject(i);
            items[i] = c != null ? c.optString("title", "会话") : "会话";
        }
        items[cachedConvs.length()] = "＋ 新建会话";
        new AlertDialog.Builder(this).setTitle("切换会话").setItems(items, (d, idx) -> {
            if (idx == cachedConvs.length()) {
                new Thread(() -> {
                    try {
                        JSONObject b = new JSONObject();
                        b.put("title", "新会话");
                        ApiClient.Resp r = api.postJson("/api/conversations/add", b);
                        if (r.ok()) {
                            currentCid = r.json.optInt("id", currentCid);
                            runOnUiThread(() -> { switchTab(TAB_CHAT); loadChatState(); });
                        }
                    } catch (Exception ignored) {}
                }).start();
            } else {
                JSONObject c = cachedConvs.optJSONObject(idx);
                if (c != null) {
                    currentCid = c.optInt("id", 1);
                    switchTab(TAB_CHAT);
                    loadChatState();
                }
            }
        }).show();
    }

    private void showBotsDialog() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/bots");
                if (!r.ok()) return;
                JSONArray arr = r.json.optJSONArray("bots");
                cachedBots = arr != null ? arr : new JSONArray();
                String[] lines = new String[cachedBots.length()];
                for (int i = 0; i < cachedBots.length(); i++) {
                    JSONObject b = cachedBots.optJSONObject(i);
                    lines[i] = b.optString("name") + " — " + b.optString("duty");
                }
                runOnUiThread(() -> new AlertDialog.Builder(this)
                        .setTitle("机器人团队（" + lines.length + "）")
                        .setItems(lines.length > 0 ? lines : new String[]{"暂无机器人"}, null)
                        .setPositiveButton("确定", null).show());
            } catch (Exception ignored) {}
        }).start();
    }

    private void showGroupsDialog() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/groups");
                JSONArray arr = r.ok() ? r.json.optJSONArray("groups") : new JSONArray();
                int n = arr != null ? arr.length() : 0;
                String[] lines = new String[Math.max(1, n)];
                if (n == 0) lines[0] = "暂无群聊（可在网页端创建后同步）";
                else {
                    for (int i = 0; i < n; i++) {
                        JSONObject g = arr.optJSONObject(i);
                        JSONArray ms = g.optJSONArray("members");
                        lines[i] = g.optString("name") + "（" + (ms != null ? ms.length() : 0) + " 位成员）";
                    }
                }
                runOnUiThread(() -> new AlertDialog.Builder(this)
                        .setTitle("多 Bot 群聊").setItems(lines, null).setPositiveButton("确定", null).show());
            } catch (Exception ignored) {}
        }).start();
    }

    private void showMemoriesDialog() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/memories");
                JSONArray arr = r.ok() ? r.json.optJSONArray("memories") : new JSONArray();
                StringBuilder sb = new StringBuilder();
                if (arr != null) {
                    for (int i = 0; i < Math.min(30, arr.length()); i++) {
                        JSONObject m = arr.optJSONObject(i);
                        if (m != null && !"deleted".equals(m.optString("status"))) {
                            sb.append("• ").append(m.optString("content")).append("\n\n");
                        }
                    }
                }
                String txt = sb.length() > 0 ? sb.toString().trim() : "暂无记忆";
                runOnUiThread(() -> new AlertDialog.Builder(this)
                        .setTitle("记忆库").setMessage(txt).setPositiveButton("关闭", null).show());
            } catch (Exception ignored) {}
        }).start();
    }

    private void showVaultDialog() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(UiKit.dp(this, 20), UiKit.dp(this, 10), UiKit.dp(this, 20), 0);
        EditText nameEt = new EditText(this); nameEt.setHint("名称/用途（如：星巴克后台）");
        EditText userEt = new EditText(this); userEt.setHint("账号/用户名（选填）");
        EditText secEt = new EditText(this); secEt.setHint("密码/密钥（本地加密，不进大模型）");
        secEt.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        box.addView(nameEt); box.addView(userEt); box.addView(secEt);
        new AlertDialog.Builder(this)
                .setTitle("🔒 安全输入框（凭据保险箱）")
                .setView(box)
                .setPositiveButton("加密保存", (d, w) -> new Thread(() -> {
                    try {
                        JSONObject b = new JSONObject();
                        b.put("name", nameEt.getText().toString().trim());
                        b.put("username", userEt.getText().toString().trim());
                        b.put("secret", secEt.getText().toString());
                        b.put("notify_chat", true);
                        b.put("conversation_id", currentCid);
                        ApiClient.Resp r = api.postJson("/api/vault/add", b);
                        runOnUiThread(() -> {
                            Toast.makeText(this, r.ok() ? "已加密保存" : r.json.optString("error", "保存失败"), Toast.LENGTH_SHORT).show();
                            if (r.ok()) loadChatState();
                        });
                    } catch (Exception e) {
                        runOnUiThread(() -> Toast.makeText(this, "保存异常：" + e.getMessage(), Toast.LENGTH_SHORT).show());
                    }
                }).start())
                .setNegativeButton("取消", null).show();
    }

    private void checkUpdateDialog() {
        Toast.makeText(this, "正在检查最新版本…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/version?force=1");
                String cur = "3.0.0";
                String latest = r.json.optString("latest", cur);
                String dl = r.json.optString("android_apk", "");
                String page = r.json.optString("html_url", "https://github.com/13220103449/LinZe/releases");
                boolean newer = !latest.equals(cur) && r.json.optBoolean("has_update", false);
                runOnUiThread(() -> {
                    AlertDialog.Builder b = new AlertDialog.Builder(this)
                            .setTitle("检测更新")
                            .setMessage(newer ? ("发现新版本 v" + latest + "\n" + r.json.optString("title")) : ("当前已是最新版本 v" + cur));
                    if (newer && !dl.isEmpty()) {
                        b.setPositiveButton("下载 APK", (d, w) -> startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(dl))));
                    } else {
                        b.setPositiveButton("打开发布页", (d, w) -> startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(page))));
                    }
                    b.setNegativeButton("关闭", null).show();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "检查失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void showSettingsDialog() {
        String[] items = new String[]{
                "服务器：" + api.getBaseUrl(),
                "当前账号：" + (api.getUsername().isEmpty() ? "已连接" : api.getUsername()),
                "检查更新（当前 v3.0.0 纯原生版）",
                "退出登录"
        };
        new AlertDialog.Builder(this).setTitle("账号与设置").setItems(items, (d, i) -> {
            if (i == 2) checkUpdateDialog();
            else if (i == 3) {
                new Thread(() -> {
                    api.logout();
                    runOnUiThread(() -> { startActivity(new Intent(this, LoginActivity.class)); finish(); });
                }).start();
            }
        }).show();
    }

    @Override
    public void onBackPressed() {
        if (curTab != TAB_CHAT) {
            switchTab(TAB_CHAT);
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("林泽")
                .setMessage("确定退出应用吗？")
                .setPositiveButton("退出", (d, w) -> finish())
                .setNegativeButton("取消", null).show();
    }

    @Override
    protected void onDestroy() {
        polling = false;
        handler.removeCallbacksAndMessages(null);
        if (mp != null) { try { mp.stop(); mp.release(); } catch (Exception ignored) {} }
        super.onDestroy();
    }
}
