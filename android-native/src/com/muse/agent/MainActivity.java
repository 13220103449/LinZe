package com.muse.agent;

import android.app.Activity;
import android.app.Dialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.text.Editable;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.TextWatcher;
import android.text.style.BackgroundColorSpan;
import android.text.style.ForegroundColorSpan;
import android.text.style.StyleSpan;
import android.text.style.TypefaceSpan;
import android.util.Base64;
import android.util.LruCache;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.GridLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Pure Native Android Client for 林泽 v3.2.0 (ZERO WebView, ZERO 1998 AlertDialogs).
 * Modern ChatGPT / Dot-inspired UI with crisp Canvas vector icons, rounded bottom sheets,
 * compact right-aligned chat bubbles, and + image/camera/file attachment uploads.
 */
public class MainActivity extends Activity {
    private static final int TAB_HOME = 0;
    private static final int TAB_CHAT = 1;
    private static final int TAB_APPS = 2;

    private static final int REQ_PICK_IMAGE = 3001;
    private static final int REQ_PICK_FILE = 3002;
    private static final int REQ_CAMERA = 3003;
    private static final int MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

    private static class PendingAttachment {
        final String name;
        final String serverPath;
        final Bitmap thumb;
        PendingAttachment(String name, String serverPath, Bitmap thumb) {
            this.name = name; this.serverPath = serverPath; this.thumb = thumb;
        }
    }

    private ApiClient api;
    private View homeView, chatView, appsView;
    private LinearLayout chatStream, homeList, attachStrip;
    private HorizontalScrollView attachScroll;
    private ScrollView chatScroll;
    private EditText chatInput;
    private FrameLayout sendBtnWrap;
    private IconView homeIcon, appsIcon;
    private TextView homeLbl, appsLbl, titleNameTv;
    private FrameLayout homeNavWrap, chatNavOrb, appsNavWrap;
    private MediaPlayer mp;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final List<PendingAttachment> pendingAttach = new ArrayList<>();
    private final java.util.Set<Integer> shownClarifyIds = new java.util.HashSet<>();

    private int curTab = TAB_CHAT;
    private int currentCid = 1;
    private int lastMsgId = 0;
    private boolean busy = false;
    private boolean uploading = false;
    private boolean polling = false;
    private String botName = "林泽";
    private JSONArray cachedBots = new JSONArray();
    private JSONArray cachedConvs = new JSONArray();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        api = new ApiClient(this);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        UiKit.applyEdgeToEdge(this, root, UiKit.BG, true);

        FrameLayout contentHost = new FrameLayout(this);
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
                    Toast.makeText(this, "暂时连不上服务器，请检查网络", Toast.LENGTH_LONG).show();
                    if (api.getCookie().isEmpty() && api.getToken().isEmpty()) {
                        startActivity(new Intent(this, LoginActivity.class));
                        finish();
                    }
                });
            }
        }).start();
    }

    // ------------------------------------------------------------------ Chat View
    private View buildChatView() {
        FrameLayout wrap = new FrameLayout(this);
        wrap.setBackgroundColor(UiKit.PANEL);

        chatScroll = new ScrollView(this);
        chatScroll.setClipToPadding(false);
        chatScroll.setVerticalScrollBarEnabled(false);
        chatScroll.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 68), UiKit.dp(this, 16), UiKit.dp(this, 18));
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

        // Floating frosted-gradient top bar (ChatGPT / Dot style)
        FrameLayout top = new FrameLayout(this);
        GradientDrawable fade = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{UiKit.PANEL, Color.argb(235, 255, 255, 255), Color.TRANSPARENT});
        top.setBackground(fade);
        top.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 8), UiKit.dp(this, 14), UiKit.dp(this, 12));

        View menuBtn = makeCircleIconBtn(IconView.Kind.MENU, UiKit.TEXT, v -> showConversationSheet());
        top.addView(menuBtn, new FrameLayout.LayoutParams(
                UiKit.dp(this, 42), UiKit.dp(this, 42), Gravity.START | Gravity.CENTER_VERTICAL));

        // Centered sleek avatar capsule
        LinearLayout chip = new LinearLayout(this);
        chip.setOrientation(LinearLayout.HORIZONTAL);
        chip.setGravity(Gravity.CENTER_VERTICAL);
        chip.setBackground(UiKit.ripple(this, UiKit.PANEL, 22, UiKit.LINE, 1));
        chip.setElevation(UiKit.dp(this, 2.5f));
        chip.setPadding(UiKit.dp(this, 6), UiKit.dp(this, 5), UiKit.dp(this, 14), UiKit.dp(this, 5));
        chip.setOnClickListener(v -> showBotsSheet());

        FrameLayout avatar = new FrameLayout(this);
        avatar.setBackground(UiKit.gradient(this, Color.parseColor("#3B82F6"), Color.parseColor("#1D4ED8"),
                14, GradientDrawable.Orientation.TL_BR));
        avatar.addView(new IconView(this, IconView.Kind.SPARK, Color.WHITE),
                new FrameLayout.LayoutParams(UiKit.dp(this, 14), UiKit.dp(this, 14), Gravity.CENTER));
        LinearLayout.LayoutParams avp = new LinearLayout.LayoutParams(UiKit.dp(this, 28), UiKit.dp(this, 28));
        avp.rightMargin = UiKit.dp(this, 8);
        chip.addView(avatar, avp);

        titleNameTv = new TextView(this);
        titleNameTv.setText(botName);
        titleNameTv.setTextSize(15);
        titleNameTv.setTypeface(Typeface.DEFAULT_BOLD);
        titleNameTv.setTextColor(UiKit.TEXT);
        chip.addView(titleNameTv);

        top.addView(chip, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, UiKit.dp(this, 38), Gravity.CENTER));

        View callBtn = makeCircleIconBtn(IconView.Kind.PHONE, UiKit.TEXT, v -> {
            Intent i = new Intent(this, CallActivity.class);
            i.putExtra("cid", currentCid);
            startActivity(i);
        });
        top.addView(callBtn, new FrameLayout.LayoutParams(
                UiKit.dp(this, 42), UiKit.dp(this, 42), Gravity.END | Gravity.CENTER_VERTICAL));

        wrap.addView(top, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, UiKit.dp(this, 64), Gravity.TOP));
        return wrap;
    }

    private View makeCircleIconBtn(IconView.Kind kind, int color, View.OnClickListener click) {
        FrameLayout f = new FrameLayout(this);
        f.setBackground(UiKit.ripple(this, UiKit.PANEL, 22, UiKit.LINE, 1));
        f.setElevation(UiKit.dp(this, 2.5f));
        f.addView(new IconView(this, kind, color),
                new FrameLayout.LayoutParams(UiKit.dp(this, 20), UiKit.dp(this, 20), Gravity.CENTER));
        f.setOnClickListener(click);
        return f;
    }

    private View buildComposer() {
        LinearLayout wrap = new LinearLayout(this);
        wrap.setOrientation(LinearLayout.VERTICAL);
        wrap.setBackgroundColor(UiKit.PANEL);
        wrap.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 4), UiKit.dp(this, 12), UiKit.dp(this, 10));

        // Attachment preview chips strip
        attachScroll = new HorizontalScrollView(this);
        attachScroll.setHorizontalScrollBarEnabled(false);
        attachScroll.setVisibility(View.GONE);
        attachStrip = new LinearLayout(this);
        attachStrip.setOrientation(LinearLayout.HORIZONTAL);
        attachStrip.setPadding(UiKit.dp(this, 4), UiKit.dp(this, 2), UiKit.dp(this, 4), UiKit.dp(this, 8));
        attachScroll.addView(attachStrip);
        wrap.addView(attachScroll);

        // Floating pill: [+]  向林泽发消息  [↑]
        LinearLayout pill = new LinearLayout(this);
        pill.setOrientation(LinearLayout.HORIZONTAL);
        pill.setGravity(Gravity.CENTER_VERTICAL);
        pill.setBackground(UiKit.round(this, UiKit.SUBTLE, 27, UiKit.LINE, 1));
        pill.setPadding(UiKit.dp(this, 6), UiKit.dp(this, 5), UiKit.dp(this, 6), UiKit.dp(this, 5));

        FrameLayout plusBtn = new FrameLayout(this);
        plusBtn.setBackground(UiKit.ripple(this, UiKit.PANEL, 20, UiKit.LINE, 1));
        plusBtn.addView(new IconView(this, IconView.Kind.PLUS, UiKit.TEXT),
                new FrameLayout.LayoutParams(UiKit.dp(this, 19), UiKit.dp(this, 19), Gravity.CENTER));
        plusBtn.setOnClickListener(v -> showAttachSheet());
        LinearLayout.LayoutParams pp = new LinearLayout.LayoutParams(UiKit.dp(this, 38), UiKit.dp(this, 38));
        pp.rightMargin = UiKit.dp(this, 4);
        pill.addView(plusBtn, pp);

        chatInput = new EditText(this);
        chatInput.setHint("向林泽发消息");
        chatInput.setHintTextColor(UiKit.MUTED);
        chatInput.setTextColor(UiKit.TEXT);
        chatInput.setTextSize(15.5f);
        chatInput.setBackground(null);
        chatInput.setMaxLines(4);
        chatInput.setPadding(UiKit.dp(this, 8), UiKit.dp(this, 8), UiKit.dp(this, 8), UiKit.dp(this, 8));
        chatInput.setImeOptions(EditorInfo.IME_ACTION_SEND);
        pill.addView(chatInput, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));

        sendBtnWrap = new FrameLayout(this);
        sendBtnWrap.addView(new IconView(this, IconView.Kind.SEND, Color.WHITE),
                new FrameLayout.LayoutParams(UiKit.dp(this, 18), UiKit.dp(this, 18), Gravity.CENTER));
        sendBtnWrap.setOnClickListener(v -> sendMessage());
        pill.addView(sendBtnWrap, new LinearLayout.LayoutParams(UiKit.dp(this, 38), UiKit.dp(this, 38)));

        updateSendBtnState();
        chatInput.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) {}
            @Override public void afterTextChanged(Editable s) { updateSendBtnState(); }
        });
        chatInput.setOnEditorActionListener((v, actionId, ev) -> {
            if (actionId == EditorInfo.IME_ACTION_SEND) { sendMessage(); return true; }
            return false;
        });

        wrap.addView(pill, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return wrap;
    }

    private void updateSendBtnState() {
        boolean ready = !uploading && (!chatInput.getText().toString().trim().isEmpty() || !pendingAttach.isEmpty());
        sendBtnWrap.setBackground(ready
                ? UiKit.darkRipple(this, UiKit.TEXT, 20)
                : UiKit.round(this, Color.parseColor("#CBD5E1"), 20, 0, 0));
    }

    private void refreshAttachStrip() {
        attachStrip.removeAllViews();
        if (pendingAttach.isEmpty()) {
            attachScroll.setVisibility(View.GONE);
            updateSendBtnState();
            return;
        }
        attachScroll.setVisibility(View.VISIBLE);
        for (int i = 0; i < pendingAttach.size(); i++) {
            final int idx = i;
            PendingAttachment pa = pendingAttach.get(i);
            LinearLayout chip = new LinearLayout(this);
            chip.setOrientation(LinearLayout.HORIZONTAL);
            chip.setGravity(Gravity.CENTER_VERTICAL);
            chip.setBackground(UiKit.round(this, UiKit.ACCENT_SOFT, 14, Color.parseColor("#BFDBFE"), 1));
            chip.setPadding(UiKit.dp(this, 6), UiKit.dp(this, 5), UiKit.dp(this, 8), UiKit.dp(this, 5));

            if (pa.thumb != null) {
                ImageView iv = new ImageView(this);
                iv.setImageBitmap(pa.thumb);
                iv.setScaleType(ImageView.ScaleType.CENTER_CROP);
                iv.setClipToOutline(true);
                iv.setBackground(UiKit.round(this, UiKit.LINE, 8, 0, 0));
                LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(UiKit.dp(this, 30), UiKit.dp(this, 30));
                tp.rightMargin = UiKit.dp(this, 6);
                chip.addView(iv, tp);
            } else {
                IconView fi = new IconView(this, IconView.Kind.FILE, UiKit.ACCENT);
                LinearLayout.LayoutParams fp = new LinearLayout.LayoutParams(UiKit.dp(this, 18), UiKit.dp(this, 18));
                fp.rightMargin = UiKit.dp(this, 6);
                chip.addView(fi, fp);
            }

            TextView nm = new TextView(this);
            nm.setText(pa.name.length() > 16 ? pa.name.substring(0, 14) + "…" : pa.name);
            nm.setTextSize(12);
            nm.setTextColor(UiKit.TEXT);
            chip.addView(nm);

            FrameLayout rm = new FrameLayout(this);
            rm.addView(new IconView(this, IconView.Kind.CLOSE, UiKit.SUB),
                    new FrameLayout.LayoutParams(UiKit.dp(this, 12), UiKit.dp(this, 12), Gravity.CENTER));
            rm.setOnClickListener(v -> {
                pendingAttach.remove(idx);
                refreshAttachStrip();
            });
            LinearLayout.LayoutParams rmp = new LinearLayout.LayoutParams(UiKit.dp(this, 22), UiKit.dp(this, 22));
            rmp.leftMargin = UiKit.dp(this, 4);
            chip.addView(rm, rmp);

            LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            cp.rightMargin = UiKit.dp(this, 8);
            attachStrip.addView(chip, cp);
        }
        updateSendBtnState();
    }

    // ------------------------------------------------------------------ Home View
    private View buildHomeView() {
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(UiKit.BG);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(UiKit.dp(this, 18), UiKit.dp(this, 18), UiKit.dp(this, 18), UiKit.dp(this, 24));

        TextView h = new TextView(this);
        h.setText("你好，欢迎回来");
        h.setTextSize(24);
        h.setTypeface(Typeface.DEFAULT_BOLD);
        h.setTextColor(UiKit.TEXT);
        col.addView(h);

        TextView sub = new TextView(this);
        sub.setText("林泽正在本地为你待命 · 点击卡片快速管理");
        sub.setTextSize(13.5f);
        sub.setTextColor(UiKit.SUB);
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        sp.topMargin = UiKit.dp(this, 3);
        sp.bottomMargin = UiKit.dp(this, 18);
        col.addView(sub, sp);

        homeList = new LinearLayout(this);
        homeList.setOrientation(LinearLayout.VERTICAL);
        col.addView(homeList);
        sv.addView(col);
        return sv;
    }

    // ------------------------------------------------------------------ Apps Grid View
    private View buildAppsView() {
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(UiKit.BG);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 18), UiKit.dp(this, 16), UiKit.dp(this, 24));

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(UiKit.dp(this, 4), 0, UiKit.dp(this, 4), 0);

        LinearLayout titleWrap = new LinearLayout(this);
        titleWrap.setOrientation(LinearLayout.VERTICAL);
        TextView h = new TextView(this);
        h.setText("功能中心");
        h.setTextSize(24);
        h.setTypeface(Typeface.DEFAULT_BOLD);
        h.setTextColor(UiKit.TEXT);
        titleWrap.addView(h);
        TextView hs = new TextView(this);
        hs.setText("全部能力均已原生接入");
        hs.setTextSize(12.5f);
        hs.setTextColor(UiKit.SUB);
        titleWrap.addView(hs);
        header.addView(titleWrap, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));

        View setBtn = makeCircleIconBtn(IconView.Kind.SETTINGS, UiKit.TEXT, v -> showSettingsSheet());
        header.addView(setBtn, new LinearLayout.LayoutParams(UiKit.dp(this, 40), UiKit.dp(this, 40)));

        LinearLayout.LayoutParams hp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hp.bottomMargin = UiKit.dp(this, 14);
        col.addView(header, hp);

        GridLayout grid = new GridLayout(this);
        grid.setColumnCount(2);
        addAppCard(grid, IconView.Kind.BOT, UiKit.ACCENT_SOFT, UiKit.ACCENT,
                "机器人团队", "创建与派发任务", v -> showBotsSheet());
        addAppCard(grid, IconView.Kind.GROUP, UiKit.PURPLE_SOFT, UiKit.PURPLE,
                "多 Bot 群聊", "多智能体协同讨论", v -> showGroupsSheet());
        addAppCard(grid, IconView.Kind.BRAIN, UiKit.ROSE_SOFT, UiKit.ROSE,
                "记忆库", "长期偏好与事实", v -> showMemoriesSheet());
        addAppCard(grid, IconView.Kind.LOCK, UiKit.WARN_SOFT, UiKit.WARN,
                "安全保险箱", "加密存储账号密钥", v -> showVaultSheet());
        addAppCard(grid, IconView.Kind.PHONE, UiKit.OK_SOFT, UiKit.OK,
                "实时语音通话", "声波光球与语音回复", v -> {
                    Intent i = new Intent(this, CallActivity.class);
                    i.putExtra("cid", currentCid);
                    startActivity(i);
                });
        addAppCard(grid, IconView.Kind.CHAT, UiKit.TEAL_SOFT, UiKit.TEAL,
                "会话列表", "切换或新建对话", v -> showConversationSheet());
        addAppCard(grid, IconView.Kind.CALENDAR, Color.parseColor("#E0F2FE"), Color.parseColor("#0284C7"),
                "后台任务", "队列、取消与重试", v -> showJobsSheet());
        addAppCard(grid, IconView.Kind.SERVER, UiKit.OK_SOFT, UiKit.OK,
                "跨 Agent 交接", "扫描与后台接管", v -> showHandoverSheet());
        addAppCard(grid, IconView.Kind.REFRESH, Color.parseColor("#E0E7FF"), Color.parseColor("#4F46E5"),
                "检查更新", "当前 v" + getAppVersion(), v -> checkUpdateSheet());
        addAppCard(grid, IconView.Kind.SETTINGS, UiKit.SUBTLE, UiKit.TEXT,
                "账号与设置", "地址、密码与退出", v -> showSettingsSheet());

        col.addView(grid);
        sv.addView(col);
        return sv;
    }

    private void addAppCard(GridLayout grid, IconView.Kind icon, int tintBg, int tintFg,
                            String title, String sub, View.OnClickListener onClick) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.ripple(this, UiKit.PANEL, 22, UiKit.LINE, 1));
        card.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 16), UiKit.dp(this, 16), UiKit.dp(this, 16));
        card.setElevation(UiKit.dp(this, 1.5f));
        card.setOnClickListener(onClick);

        FrameLayout icoBox = new FrameLayout(this);
        icoBox.setBackground(UiKit.round(this, tintBg, 14, 0, 0));
        icoBox.addView(new IconView(this, icon, tintFg),
                new FrameLayout.LayoutParams(UiKit.dp(this, 22), UiKit.dp(this, 22), Gravity.CENTER));
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(UiKit.dp(this, 44), UiKit.dp(this, 44));
        ip.bottomMargin = UiKit.dp(this, 14);
        card.addView(icoBox, ip);

        TextView tv = new TextView(this);
        tv.setText(title);
        tv.setTextSize(15.5f);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setTextColor(UiKit.TEXT);
        card.addView(tv);

        TextView stv = new TextView(this);
        stv.setText(sub);
        stv.setTextSize(12);
        stv.setTextColor(UiKit.SUB);
        stv.setPadding(0, UiKit.dp(this, 3), 0, 0);
        card.addView(stv);

        GridLayout.LayoutParams gp = new GridLayout.LayoutParams();
        gp.width = 0;
        gp.columnSpec = GridLayout.spec(GridLayout.UNDEFINED, 1f);
        int m = UiKit.dp(this, 6);
        gp.setMargins(m, m, m, m);
        grid.addView(card, gp);
    }

    // ------------------------------------------------------------------ Bottom Nav
    private View buildBottomNav() {
        LinearLayout container = new LinearLayout(this);
        container.setOrientation(LinearLayout.VERTICAL);
        container.setBackgroundColor(UiKit.PANEL);

        View divider = new View(this);
        divider.setBackgroundColor(Color.parseColor("#ECEFF4"));
        container.addView(divider, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 1));

        LinearLayout nav = new LinearLayout(this);
        nav.setOrientation(LinearLayout.HORIZONTAL);
        nav.setGravity(Gravity.CENTER_VERTICAL);
        nav.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 6), UiKit.dp(this, 12), UiKit.dp(this, 8));

        // Home tab
        homeNavWrap = new FrameLayout(this);
        LinearLayout hCol = new LinearLayout(this);
        hCol.setOrientation(LinearLayout.VERTICAL);
        hCol.setGravity(Gravity.CENTER);
        homeIcon = new IconView(this, IconView.Kind.HOME, UiKit.SUB);
        hCol.addView(homeIcon, new LinearLayout.LayoutParams(UiKit.dp(this, 22), UiKit.dp(this, 22)));
        homeLbl = new TextView(this);
        homeLbl.setText("主页");
        homeLbl.setTextSize(11);
        homeLbl.setGravity(Gravity.CENTER);
        homeLbl.setPadding(0, UiKit.dp(this, 2), 0, 0);
        hCol.addView(homeLbl, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        homeNavWrap.addView(hCol, new FrameLayout.LayoutParams(
                UiKit.dp(this, 72), UiKit.dp(this, 48), Gravity.CENTER));
        homeNavWrap.setOnClickListener(v -> switchTab(TAB_HOME));

        // Center Chat orb button (sleek blue gradient badge with spark icon)
        FrameLayout centerWrap = new FrameLayout(this);
        chatNavOrb = new FrameLayout(this);
        chatNavOrb.addView(new IconView(this, IconView.Kind.SPARK, Color.WHITE),
                new FrameLayout.LayoutParams(UiKit.dp(this, 24), UiKit.dp(this, 24), Gravity.CENTER));
        chatNavOrb.setOnClickListener(v -> switchTab(TAB_CHAT));
        centerWrap.addView(chatNavOrb, new FrameLayout.LayoutParams(
                UiKit.dp(this, 48), UiKit.dp(this, 48), Gravity.CENTER));

        // Apps tab
        appsNavWrap = new FrameLayout(this);
        LinearLayout aCol = new LinearLayout(this);
        aCol.setOrientation(LinearLayout.VERTICAL);
        aCol.setGravity(Gravity.CENTER);
        appsIcon = new IconView(this, IconView.Kind.APPS, UiKit.SUB);
        aCol.addView(appsIcon, new LinearLayout.LayoutParams(UiKit.dp(this, 22), UiKit.dp(this, 22)));
        appsLbl = new TextView(this);
        appsLbl.setText("功能");
        appsLbl.setTextSize(11);
        appsLbl.setGravity(Gravity.CENTER);
        appsLbl.setPadding(0, UiKit.dp(this, 2), 0, 0);
        aCol.addView(appsLbl, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        appsNavWrap.addView(aCol, new FrameLayout.LayoutParams(
                UiKit.dp(this, 72), UiKit.dp(this, 48), Gravity.CENTER));
        appsNavWrap.setOnClickListener(v -> switchTab(TAB_APPS));

        nav.addView(homeNavWrap, new LinearLayout.LayoutParams(0, UiKit.dp(this, 54), 1f));
        nav.addView(centerWrap, new LinearLayout.LayoutParams(0, UiKit.dp(this, 54), 1f));
        nav.addView(appsNavWrap, new LinearLayout.LayoutParams(0, UiKit.dp(this, 54), 1f));
        container.addView(nav);
        return container;
    }

    private void switchTab(int tab) {
        curTab = tab;
        homeView.setVisibility(tab == TAB_HOME ? View.VISIBLE : View.GONE);
        chatView.setVisibility(tab == TAB_CHAT ? View.VISIBLE : View.GONE);
        appsView.setVisibility(tab == TAB_APPS ? View.VISIBLE : View.GONE);

        boolean isH = tab == TAB_HOME;
        boolean isC = tab == TAB_CHAT;
        boolean isA = tab == TAB_APPS;

        View hInner = ((ViewGroup) homeNavWrap).getChildAt(0);
        hInner.setBackground(isH ? UiKit.round(this, UiKit.ACCENT_SOFT, 18, 0, 0) : null);
        homeIcon.setIconColor(isH ? UiKit.ACCENT : UiKit.SUB);
        homeLbl.setTextColor(isH ? UiKit.ACCENT : UiKit.SUB);
        homeLbl.setTypeface(isH ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);

        chatNavOrb.setBackground(isC
                ? UiKit.gradient(this, Color.parseColor("#3B82F6"), Color.parseColor("#1D4ED8"),
                        24, GradientDrawable.Orientation.TL_BR)
                : UiKit.round(this, Color.parseColor("#E2E8F0"), 24, 0, 0));
        chatNavOrb.setElevation(UiKit.dp(this, isC ? 5 : 0));

        View aInner = ((ViewGroup) appsNavWrap).getChildAt(0);
        aInner.setBackground(isA ? UiKit.round(this, UiKit.ACCENT_SOFT, 18, 0, 0) : null);
        appsIcon.setIconColor(isA ? UiKit.ACCENT : UiKit.SUB);
        appsLbl.setTextColor(isA ? UiKit.ACCENT : UiKit.SUB);
        appsLbl.setTypeface(isA ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);

        if (isH) loadHomeOverview();
    }

    // ------------------------------------------------------------------ Data & Messages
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
                JSONArray clarif = r.json.optJSONArray("clarifications");
                runOnUiThread(() -> {
                    botName = r.json.optString("bot_name", "林泽");
                    titleNameTv.setText(botName);
                    chatStream.removeAllViews();
                    lastMsgId = 0;
                    shownClarifyIds.clear();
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
                    if (clarif != null) {
                        for (int i = 0; i < clarif.length(); i++) {
                            JSONObject c = clarif.optJSONObject(i);
                            if (c != null) appendClarifyCard(c);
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
                                JSONArray clarif = r.json.optJSONArray("clarifications");
                                if ((fresh != null && fresh.length() > 0) || (clarif != null && clarif.length() > 0)) {
                                    runOnUiThread(() -> {
                                        boolean added = false;
                                        if (fresh != null) {
                                            for (int i = 0; i < fresh.length(); i++) {
                                                JSONObject m = fresh.optJSONObject(i);
                                                if (m != null && m.optInt("id", 0) > lastMsgId) {
                                                    appendMessage(m);
                                                    added = true;
                                                }
                                            }
                                        }
                                        if (clarif != null) {
                                            for (int i = 0; i < clarif.length(); i++) {
                                                JSONObject c = clarif.optJSONObject(i);
                                                if (c != null && !shownClarifyIds.contains(c.optInt("id", 0))) {
                                                    appendClarifyCard(c);
                                                    added = true;
                                                }
                                            }
                                        }
                                        if (added) scrollChatBottom();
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
        tp.bottomMargin = UiKit.dp(this, isMe ? 14 : 18);

        int screenW = getResources().getDisplayMetrics().widthPixels;
        if (isMe) {
            // Render [已上传附件：uploads/...] as real rounded image thumbnails or file chips (matching ChatGPT/Web!)
            Pattern attPat = Pattern.compile("\\[已上传附件[：:]\\s*([^\\]\\s]+)\\s*\\]\\s*");
            Matcher mat = attPat.matcher(content == null ? "" : content);
            List<String> attPaths = new ArrayList<>();
            StringBuffer cleanSb = new StringBuffer();
            while (mat.find()) {
                attPaths.add(mat.group(1));
                mat.appendReplacement(cleanSb, "");
            }
            mat.appendTail(cleanSb);
            String cleanText = cleanSb.toString().trim();

            if (!attPaths.isEmpty()) {
                LinearLayout mediaCol = new LinearLayout(this);
                mediaCol.setOrientation(LinearLayout.VERTICAL);
                mediaCol.setGravity(Gravity.END);
                for (String ap : attPaths) {
                    if (isImageAttachmentPath(ap)) {
                        ImageView iv = new ImageView(this);
                        iv.setScaleType(ImageView.ScaleType.CENTER_CROP);
                        iv.setClipToOutline(true);
                        iv.setBackground(UiKit.round(this, UiKit.SUBTLE, 14, UiKit.LINE, 1));
                        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(
                                UiKit.dp(this, 210), UiKit.dp(this, 165));
                        ip.gravity = Gravity.END;
                        ip.bottomMargin = UiKit.dp(this, 6);
                        mediaCol.addView(iv, ip);
                        loadRemoteThumbnail(ap, iv);
                    } else {
                        String fname = ap.contains("/") ? ap.substring(ap.lastIndexOf('/') + 1) : ap;
                        TextView chip = new TextView(this);
                        chip.setText("📎 " + fname);
                        chip.setTextSize(12.5f);
                        chip.setTextColor(UiKit.TEXT);
                        chip.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 7), UiKit.dp(this, 12), UiKit.dp(this, 7));
                        chip.setBackground(UiKit.round(this, UiKit.PANEL, 12, UiKit.LINE, 1));
                        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                        cp.gravity = Gravity.END;
                        cp.bottomMargin = UiKit.dp(this, 6);
                        mediaCol.addView(chip, cp);
                    }
                }
                turn.addView(mediaCol);
            }

            if (!cleanText.isEmpty()) {
                // Crisp compact right-aligned royal-blue user pill!
                TextView b = new TextView(this);
                b.setText(cleanText);
                b.setTextSize(15.5f);
                b.setTextColor(Color.WHITE);
                b.setLineSpacing(UiKit.dp(this, 2.5f), 1f);
                b.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 10), UiKit.dp(this, 16), UiKit.dp(this, 10));
                b.setMaxWidth((int) (screenW * 0.78f));
                b.setTextIsSelectable(true);
                b.setBackground(UiKit.roundCorners(this, UiKit.ACCENT, 20, 20, 6, 20, 0, 0));
                LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                bp.gravity = Gravity.END;
                turn.addView(b, bp);
            }
        } else {
            // Clean ChatGPT-style borderless AI prose + sleek dark code blocks
            String clean = content == null ? "" : content.trim().replaceAll("\n{3,}", "\n\n");
            TextView b = new TextView(this);
            b.setText(formatMd(clean));
            b.setTextSize(15.5f);
            b.setTextColor(UiKit.TEXT);
            b.setLineSpacing(UiKit.dp(this, 3.5f), 1f);
            b.setMaxWidth((int) (screenW * 0.92f));
            b.setTextIsSelectable(true);
            b.setPadding(UiKit.dp(this, 2), UiKit.dp(this, 2), UiKit.dp(this, 4), UiKit.dp(this, 2));
            LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            bp.gravity = Gravity.START;
            turn.addView(b, bp);

            if (!clean.isEmpty()) {
                LinearLayout readChip = new LinearLayout(this);
                readChip.setOrientation(LinearLayout.HORIZONTAL);
                readChip.setGravity(Gravity.CENTER_VERTICAL);
                readChip.setBackground(UiKit.ripple(this, UiKit.SUBTLE, 14, 0, 0));
                readChip.setPadding(UiKit.dp(this, 9), UiKit.dp(this, 4), UiKit.dp(this, 10), UiKit.dp(this, 4));
                IconView pIco = new IconView(this, IconView.Kind.PLAY, UiKit.SUB);
                LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(UiKit.dp(this, 11), UiKit.dp(this, 11));
                ip.rightMargin = UiKit.dp(this, 4);
                readChip.addView(pIco, ip);
                TextView readLbl = new TextView(this);
                readLbl.setText("朗读");
                readLbl.setTextSize(11.5f);
                readLbl.setTextColor(UiKit.SUB);
                readChip.addView(readLbl);
                readChip.setOnClickListener(v -> playTts(clean, readChip, readLbl));
                LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                rp.topMargin = UiKit.dp(this, 7);
                turn.addView(readChip, rp);
            }
        }
        chatStream.addView(turn, tp);
    }

    private void appendPendingCard(JSONObject p) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.round(this, UiKit.WARN_SOFT, 18, Color.parseColor("#FCD34D"), 1));
        card.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 14), UiKit.dp(this, 16), UiKit.dp(this, 14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = UiKit.dp(this, 12);

        TextView t = new TextView(this);
        t.setText("授权请求 · " + p.optString("summary", p.optString("tool", "")));
        t.setTextSize(14);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setTextColor(UiKit.TEXT);
        card.addView(t);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rp.topMargin = UiKit.dp(this, 10);
        int pid = p.optInt("id", 0);
        TextView allow = Sheet.primaryBtn(this, "允许", UiKit.OK, Color.WHITE, v -> resolvePending(pid, true, false));
        TextView always = Sheet.primaryBtn(this, "始终允许", UiKit.ACCENT_SOFT, UiKit.ACCENT, v -> resolvePending(pid, true, true));
        TextView deny = Sheet.primaryBtn(this, "拒绝", UiKit.PANEL, UiKit.TEXT, v -> resolvePending(pid, false, false));
        LinearLayout.LayoutParams bp1 = new LinearLayout.LayoutParams(0, UiKit.dp(this, 40), 1);
        bp1.rightMargin = UiKit.dp(this, 6);
        LinearLayout.LayoutParams bp2 = new LinearLayout.LayoutParams(0, UiKit.dp(this, 40), 1.15f);
        bp2.rightMargin = UiKit.dp(this, 6);
        row.addView(allow, bp1);
        row.addView(always, bp2);
        row.addView(deny, new LinearLayout.LayoutParams(0, UiKit.dp(this, 40), 0.85f));
        card.addView(row, rp);
        chatStream.addView(card, lp);
    }

    private void resolvePending(int pid, boolean approve, boolean alwaysAllow) {
        new Thread(() -> {
            try {
                JSONObject b = new JSONObject();
                b.put("id", pid);
                b.put("approve", approve);
                b.put("always_allow", alwaysAllow);
                ApiClient.Resp r = api.postJson("/api/pending/resolve", b);
                runOnUiThread(() -> {
                    String note = r.json != null ? r.json.optString("always_allow_note", "") : "";
                    if (!note.isEmpty()) Toast.makeText(this, note, Toast.LENGTH_SHORT).show();
                    loadChatState();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "操作失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void appendClarifyCard(JSONObject c) {
        int cid = c.optInt("id", 0);
        if (cid <= 0 || shownClarifyIds.contains(cid)) return;
        shownClarifyIds.add(cid);
        JSONArray qs = c.optJSONArray("questions");
        if (qs == null || qs.length() == 0) return;

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.round(this, UiKit.ACCENT_SOFT, 16, UiKit.ACCENT, 1));
        card.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 12), UiKit.dp(this, 14), UiKit.dp(this, 12));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = UiKit.dp(this, 12);

        TextView head = new TextView(this);
        head.setText("需要你拍板 #" + cid);
        head.setTextSize(13.5f);
        head.setTypeface(Typeface.DEFAULT_BOLD);
        head.setTextColor(UiKit.ACCENT);
        card.addView(head);

        final java.util.Map<String, java.util.List<String>> picked = new java.util.HashMap<>();
        final java.util.Map<String, EditText> otherInputs = new java.util.HashMap<>();
        final java.util.Map<String, Boolean> multiFlags = new java.util.HashMap<>();

        for (int i = 0; i < qs.length(); i++) {
            JSONObject q = qs.optJSONObject(i);
            if (q == null) continue;
            final String qid = q.optString("qid", "q" + i);
            final boolean multi = q.optBoolean("multi_select", false);
            multiFlags.put(qid, multi);
            picked.put(qid, new ArrayList<>());

            TextView qt = new TextView(this);
            qt.setText((i + 1) + ". " + q.optString("question", "") + (multi ? "（可多选）" : ""));
            qt.setTextSize(13.5f);
            qt.setTypeface(Typeface.DEFAULT_BOLD);
            qt.setTextColor(UiKit.TEXT);
            qt.setPadding(0, UiKit.dp(this, 8), 0, UiKit.dp(this, 4));
            card.addView(qt);

            JSONArray choices = q.optJSONArray("choices");
            final List<TextView> optionViews = new ArrayList<>();
            if (choices != null) {
                for (int oi = 0; oi < choices.length(); oi++) {
                    final String opt = choices.optString(oi, "");
                    final TextView tv = new TextView(this);
                    tv.setText(opt);
                    tv.setTextSize(13);
                    tv.setTextColor(UiKit.TEXT);
                    tv.setBackground(UiKit.round(this, UiKit.PANEL, 10, UiKit.LINE, 1));
                    tv.setPadding(UiKit.dp(this, 10), UiKit.dp(this, 8), UiKit.dp(this, 10), UiKit.dp(this, 8));
                    LinearLayout.LayoutParams op = new LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                    op.bottomMargin = UiKit.dp(this, 5);
                    tv.setOnClickListener(v -> {
                        List<String> sel = picked.get(qid);
                        if (multi) {
                            if (sel.contains(opt)) sel.remove(opt);
                            else sel.add(opt);
                        } else {
                            sel.clear();
                            sel.add(opt);
                        }
                        for (TextView ov : optionViews) {
                            boolean on = sel.contains(ov.getText().toString());
                            ov.setBackground(UiKit.round(this, on ? UiKit.ACCENT : UiKit.PANEL, 10, on ? UiKit.ACCENT : UiKit.LINE, 1));
                            ov.setTextColor(on ? Color.WHITE : UiKit.TEXT);
                        }
                    });
                    optionViews.add(tv);
                    card.addView(tv, op);
                }
            }
            EditText otherEt = Sheet.input(this, (choices != null && choices.length() > 0) ? "其他（可选，手动输入）" : "请输入你的回答", false, true);
            otherInputs.put(qid, otherEt);
            card.addView(otherEt);
        }

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        TextView submit = Sheet.primaryBtn(this, "提交回答", UiKit.ACCENT, Color.WHITE, v -> {
            JSONObject answers = new JSONObject();
            try {
                for (String qid : picked.keySet()) {
                    boolean multi = Boolean.TRUE.equals(multiFlags.get(qid));
                    List<String> sel = picked.get(qid);
                    String other = otherInputs.get(qid).getText().toString().trim();
                    if (multi) {
                        JSONArray arr = new JSONArray();
                        for (String s : sel) arr.put(s);
                        if (!other.isEmpty()) arr.put(other);
                        if (arr.length() > 0) answers.put(qid, arr);
                    } else {
                        String val = !other.isEmpty() ? other : (sel.isEmpty() ? "" : sel.get(0));
                        if (!val.isEmpty()) answers.put(qid, val);
                    }
                }
            } catch (Exception ignored) {}
            resolveClarify(cid, answers, false);
        });
        TextView skip = Sheet.primaryBtn(this, "跳过", UiKit.PANEL, UiKit.TEXT, v -> resolveClarify(cid, new JSONObject(), true));
        LinearLayout.LayoutParams b1 = new LinearLayout.LayoutParams(0, UiKit.dp(this, 40), 1.3f);
        b1.rightMargin = UiKit.dp(this, 8);
        row.addView(submit, b1);
        row.addView(skip, new LinearLayout.LayoutParams(0, UiKit.dp(this, 40), 0.7f));
        card.addView(row);
        chatStream.addView(card, lp);
    }

    private void resolveClarify(int clarId, JSONObject answers, boolean cancelled) {
        new Thread(() -> {
            try {
                JSONObject b = new JSONObject();
                b.put("id", clarId);
                b.put("answers", answers);
                b.put("cancelled", cancelled);
                api.postJson("/api/clarify/resolve", b);
                runOnUiThread(this::loadChatState);
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "提交失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void sendMessage() {
        String raw = chatInput.getText().toString().trim();
        if ((raw.isEmpty() && pendingAttach.isEmpty()) || busy || uploading) return;

        StringBuilder sb = new StringBuilder();
        for (PendingAttachment pa : pendingAttach) {
            sb.append("[已上传附件：").append(pa.serverPath).append("] ");
        }
        if (!raw.isEmpty()) sb.append(raw);
        final String text = sb.toString().trim();

        busy = true;
        chatInput.setText("");
        pendingAttach.clear();
        refreshAttachStrip();

        try {
            JSONObject tmp = new JSONObject();
            tmp.put("id", 0);
            tmp.put("role", "user");
            tmp.put("content", text);
            appendMessage(tmp);
        } catch (Exception ignored) {}
        TextView typing = new TextView(this);
        typing.setText("林泽正在思考…");
        typing.setTextSize(13);
        typing.setTextColor(UiKit.MUTED);
        typing.setPadding(UiKit.dp(this, 4), UiKit.dp(this, 2), 0, UiKit.dp(this, 10));
        chatStream.addView(typing);
        scrollChatBottom();

        new Thread(() -> {
            try {
                JSONObject body = new JSONObject();
                body.put("text", text);
                body.put("conversation_id", currentCid);
                body.put("client_msg_id", java.util.UUID.randomUUID().toString());
                ApiClient.Resp r = api.postJson("/api/chat", body, 120000);
                runOnUiThread(() -> {
                    busy = false;
                    chatStream.removeView(typing);
                    if (!r.ok()) {
                        Toast.makeText(this, "发送失败（HTTP " + r.code + "）", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    String err = r.json != null ? r.json.optString("error", "") : "";
                    String errCode = r.json != null ? r.json.optString("error_code", "") : "";
                    if (!err.isEmpty()) {
                        Toast.makeText(this, friendlyErr(errCode, err), Toast.LENGTH_LONG).show();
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

    private void playTts(String text, LinearLayout chip, TextView lbl) {
        lbl.setText("合成中…");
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
                            mp.setOnCompletionListener(p -> setChipIcon(chip, lbl, IconView.Kind.PLAY, "朗读"));
                            mp.setOnErrorListener((p, w, e) -> { setChipIcon(chip, lbl, IconView.Kind.PLAY, "朗读"); return true; });
                            mp.prepare();
                            mp.start();
                            setChipIcon(chip, lbl, IconView.Kind.STOP, "播放中");
                        } catch (Exception e) {
                            setChipIcon(chip, lbl, IconView.Kind.PLAY, "朗读");
                        }
                    });
                } else {
                    runOnUiThread(() -> {
                        setChipIcon(chip, lbl, IconView.Kind.PLAY, "朗读");
                        Toast.makeText(this, "语音合成失败", Toast.LENGTH_SHORT).show();
                    });
                }
            } catch (Exception e) {
                runOnUiThread(() -> {
                    setChipIcon(chip, lbl, IconView.Kind.PLAY, "朗读");
                    Toast.makeText(this, "语音异常：" + e.getMessage(), Toast.LENGTH_SHORT).show();
                });
            }
        }).start();
    }

    private void setChipIcon(LinearLayout chip, TextView lbl, IconView.Kind kind, String text) {
        if (chip.getChildCount() > 0 && chip.getChildAt(0) instanceof IconView) {
            chip.removeViewAt(0);
            IconView iv = new IconView(this, kind, UiKit.SUB);
            LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(UiKit.dp(this, 11), UiKit.dp(this, 11));
            ip.rightMargin = UiKit.dp(this, 4);
            chip.addView(iv, 0, ip);
        }
        lbl.setText(text);
    }

    private void scrollChatBottom() {
        chatScroll.post(() -> chatScroll.fullScroll(View.FOCUS_DOWN));
    }

    // ------------------------------------------------------------------ Attachments (+ Button)
    private void showAttachSheet() {
        Sheet.Handle h = Sheet.create(this, "添加到对话", "支持图片、拍照与文档（单个最大 10 MB）");
        h.body.addView(Sheet.row(this, IconView.Kind.IMAGE, UiKit.ACCENT_SOFT, UiKit.ACCENT,
                "相册图片", "从手机相册选择图片并上传", true, v -> {
                    h.dismiss();
                    Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                    i.setType("image/*");
                    startActivityForResult(Intent.createChooser(i, "选择图片"), REQ_PICK_IMAGE);
                }));
        h.body.addView(Sheet.row(this, IconView.Kind.CAMERA, UiKit.OK_SOFT, UiKit.OK,
                "拍照发送", "调用相机拍一张照片发送给林泽", true, v -> {
                    h.dismiss();
                    try {
                        startActivityForResult(new Intent(MediaStore.ACTION_IMAGE_CAPTURE), REQ_CAMERA);
                    } catch (Exception e) {
                        Toast.makeText(this, "无法打开相机：" + e.getMessage(), Toast.LENGTH_SHORT).show();
                    }
                }));
        h.body.addView(Sheet.row(this, IconView.Kind.FILE, UiKit.PURPLE_SOFT, UiKit.PURPLE,
                "文件附件", "PDF、表格、文档或代码文件", true, v -> {
                    h.dismiss();
                    Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("*/*");
                    startActivityForResult(i, REQ_PICK_FILE);
                }));
        h.body.addView(Sheet.row(this, IconView.Kind.LOCK, UiKit.WARN_SOFT, UiKit.WARN,
                "加密发送凭据", "存入安全保险箱，不进入大模型或聊天记录", true, v -> {
                    h.dismiss();
                    showAddVaultSheet();
                }));
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (res != RESULT_OK || data == null) return;
        if (req == REQ_CAMERA) {
            Bundle extras = data.getExtras();
            if (extras != null && extras.get("data") instanceof Bitmap) {
                Bitmap bmp = (Bitmap) extras.get("data");
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                bmp.compress(Bitmap.CompressFormat.JPEG, 90, bos);
                uploadBytes("camera_" + System.currentTimeMillis() + ".jpg", bos.toByteArray(), makeThumb(bmp));
            }
            return;
        }
        Uri uri = data.getData();
        if (uri == null) return;
        String name = queryDisplayName(uri, req == REQ_PICK_IMAGE ? "image.jpg" : "file.bin");
        new Thread(() -> {
            try {
                InputStream is = getContentResolver().openInputStream(uri);
                if (is == null) return;
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n, total = 0;
                while ((n = is.read(buf)) >= 0) {
                    total += n;
                    if (total > MAX_UPLOAD_BYTES) {
                        is.close();
                        runOnUiThread(() -> Toast.makeText(this, "附件不能超过 10 MB", Toast.LENGTH_SHORT).show());
                        return;
                    }
                    bos.write(buf, 0, n);
                }
                is.close();
                byte[] bytes = bos.toByteArray();
                Bitmap thumb = null;
                if (req == REQ_PICK_IMAGE) {
                    Bitmap raw = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
                    if (raw != null) thumb = makeThumb(raw);
                }
                final Bitmap fThumb = thumb;
                runOnUiThread(() -> uploadBytes(name, bytes, fThumb));
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "读取附件失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private Bitmap makeThumb(Bitmap src) {
        int s = Math.min(src.getWidth(), src.getHeight());
        Bitmap sq = Bitmap.createBitmap(src, (src.getWidth() - s) / 2, (src.getHeight() - s) / 2, s, s);
        return Bitmap.createScaledBitmap(sq, 96, 96, true);
    }

    private String queryDisplayName(Uri uri, String fallback) {
        try {
            Cursor c = getContentResolver().query(uri, null, null, null, null);
            if (c != null) {
                int idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (idx >= 0 && c.moveToFirst()) {
                    String s = c.getString(idx);
                    c.close();
                    if (s != null && !s.trim().isEmpty()) return s.trim();
                }
                c.close();
            }
        } catch (Exception ignored) {}
        return fallback;
    }

    private void uploadBytes(String name, byte[] bytes, Bitmap thumb) {
        uploading = true;
        updateSendBtnState();
        Toast.makeText(this, "正在上传 " + name + "…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            try {
                String b64 = Base64.encodeToString(bytes, Base64.NO_WRAP);
                JSONObject body = new JSONObject();
                body.put("name", name);
                body.put("content_b64", b64);
                ApiClient.Resp r = api.postJson("/api/upload", body, 60000);
                runOnUiThread(() -> {
                    uploading = false;
                    if (r.ok() && r.json.optBoolean("ok", false)) {
                        String path = r.json.optString("path", "uploads/" + name);
                        String outName = r.json.optString("name", name);
                        pendingAttach.add(new PendingAttachment(outName, path, thumb));
                        refreshAttachStrip();
                        Toast.makeText(this, "已添加：" + outName, Toast.LENGTH_SHORT).show();
                    } else {
                        updateSendBtnState();
                        Toast.makeText(this, r.json.optString("error", "上传失败（HTTP " + r.code + "）"), Toast.LENGTH_SHORT).show();
                    }
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    uploading = false;
                    updateSendBtnState();
                    Toast.makeText(this, "上传异常：" + e.getMessage(), Toast.LENGTH_SHORT).show();
                });
            }
        }).start();
    }

    // ------------------------------------------------------------------ Home Overview
    private void loadHomeOverview() {
        homeList.removeAllViews();
        TextView loading = new TextView(this);
        loading.setText("正在同步状态…");
        loading.setTextColor(UiKit.SUB);
        homeList.addView(loading);
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/overview");
                runOnUiThread(() -> {
                    homeList.removeAllViews();
                    if (!r.ok()) {
                        homeList.addView(Sheet.emptyState(this, IconView.Kind.SERVER, "暂时无法加载", "HTTP " + r.code));
                        return;
                    }
                    GridLayout stats = new GridLayout(this);
                    stats.setColumnCount(2);
                    addStatCard(stats, IconView.Kind.CALENDAR, UiKit.ACCENT_SOFT, UiKit.ACCENT,
                            "今日提醒", r.json.optInt("reminders_count", 0) + " 条待办");
                    addStatCard(stats, IconView.Kind.BRAIN, UiKit.ROSE_SOFT, UiKit.ROSE,
                            "长期记忆", r.json.optInt("memories_count", 0) + " 条记忆");
                    addStatCard(stats, IconView.Kind.SHIELD, UiKit.WARN_SOFT, UiKit.WARN,
                            "待授权任务", r.json.optInt("pending_count", 0) + " 项等待");
                    addStatCard(stats, IconView.Kind.BOT, UiKit.OK_SOFT, UiKit.OK,
                            "机器人团队", cachedBots.length() + " 位员工");
                    homeList.addView(stats);

                    TextView sec = Sheet.label(this, "快捷入口");
                    sec.setPadding(UiKit.dp(this, 4), UiKit.dp(this, 18), 0, UiKit.dp(this, 8));
                    homeList.addView(sec);
                    homeList.addView(Sheet.row(this, IconView.Kind.CHAT, UiKit.ACCENT_SOFT, UiKit.ACCENT,
                            "继续与林泽对话", "回到最近会话", true, v -> switchTab(TAB_CHAT)));
                    homeList.addView(Sheet.row(this, IconView.Kind.PHONE, UiKit.OK_SOFT, UiKit.OK,
                            "发起实时语音通话", "声波光球与实时回复", true, v -> {
                                Intent i = new Intent(this, CallActivity.class);
                                i.putExtra("cid", currentCid);
                                startActivity(i);
                            }));
                    homeList.addView(Sheet.row(this, IconView.Kind.GROUP, UiKit.PURPLE_SOFT, UiKit.PURPLE,
                            "多 Bot 群聊", "拉多个助手协同讨论", true, v -> showGroupsSheet()));
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    homeList.removeAllViews();
                    homeList.addView(Sheet.emptyState(this, IconView.Kind.SERVER, "网络异常", e.getMessage()));
                });
            }
        }).start();
    }

    private void addStatCard(GridLayout grid, IconView.Kind icon, int tintBg, int tintFg, String title, String value) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(UiKit.round(this, UiKit.PANEL, 20, UiKit.LINE, 1));
        card.setPadding(UiKit.dp(this, 16), UiKit.dp(this, 16), UiKit.dp(this, 16), UiKit.dp(this, 16));
        card.setElevation(UiKit.dp(this, 1));
        FrameLayout icoBox = new FrameLayout(this);
        icoBox.setBackground(UiKit.round(this, tintBg, 12, 0, 0));
        icoBox.addView(new IconView(this, icon, tintFg),
                new FrameLayout.LayoutParams(UiKit.dp(this, 20), UiKit.dp(this, 20), Gravity.CENTER));
        LinearLayout.LayoutParams ip = new LinearLayout.LayoutParams(UiKit.dp(this, 38), UiKit.dp(this, 38));
        ip.bottomMargin = UiKit.dp(this, 10);
        card.addView(icoBox, ip);
        TextView val = new TextView(this);
        val.setText(value);
        val.setTextSize(17);
        val.setTypeface(Typeface.DEFAULT_BOLD);
        val.setTextColor(UiKit.TEXT);
        card.addView(val);
        TextView t = new TextView(this);
        t.setText(title);
        t.setTextSize(12);
        t.setTextColor(UiKit.SUB);
        t.setPadding(0, UiKit.dp(this, 2), 0, 0);
        card.addView(t);

        GridLayout.LayoutParams gp = new GridLayout.LayoutParams();
        gp.width = 0;
        gp.columnSpec = GridLayout.spec(GridLayout.UNDEFINED, 1f);
        int m = UiKit.dp(this, 5);
        gp.setMargins(m, m, m, m);
        grid.addView(card, gp);
    }

    // ------------------------------------------------------------------ Markdown
    private CharSequence formatMd(String raw) {
        if (raw == null) return "";
        SpannableStringBuilder sb = new SpannableStringBuilder();
        String[] blocks = raw.split("```");
        for (int i = 0; i < blocks.length; i++) {
            String part = blocks[i];
            if (i % 2 == 1) {
                int nl = part.indexOf('\n');
                String code = nl >= 0 ? part.substring(nl + 1).trim() : part.trim();
                int st = sb.length();
                sb.append(" ").append(code).append(" ");
                sb.setSpan(new TypefaceSpan("monospace"), st, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                sb.setSpan(new BackgroundColorSpan(UiKit.CODE_BG), st, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                sb.setSpan(new ForegroundColorSpan(UiKit.CODE_TEXT), st, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            } else {
                int idx = 0;
                while (idx < part.length()) {
                    if (part.startsWith("**", idx)) {
                        int end = part.indexOf("**", idx + 2);
                        if (end > idx + 2) {
                            int st = sb.length();
                            sb.append(part, idx + 2, end);
                            sb.setSpan(new StyleSpan(Typeface.BOLD), st, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                            idx = end + 2;
                            continue;
                        }
                    } else if (part.charAt(idx) == '`') {
                        int end = part.indexOf('`', idx + 1);
                        if (end > idx + 1) {
                            int st = sb.length();
                            sb.append(part, idx + 1, end);
                            sb.setSpan(new TypefaceSpan("monospace"), st, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                            sb.setSpan(new BackgroundColorSpan(Color.parseColor("#EEF2F7")), st, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                            sb.setSpan(new ForegroundColorSpan(Color.parseColor("#0F172A")), st, sb.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
                            idx = end + 1;
                            continue;
                        }
                    }
                    sb.append(part.charAt(idx++));
                }
            }
        }
        return sb;
    }

    // ------------------------------------------------------------------ Modern Bottom Sheets
    private void showConversationSheet() {
        Sheet.Handle h = Sheet.create(this, "切换会话", "共 " + cachedConvs.length() + " 个对话");
        if (cachedConvs.length() == 0) {
            h.body.addView(Sheet.emptyState(this, IconView.Kind.CHAT, "还没有会话", "点下方按钮开启新对话"));
        } else {
            for (int i = 0; i < cachedConvs.length(); i++) {
                JSONObject c = cachedConvs.optJSONObject(i);
                if (c == null) continue;
                int id = c.optInt("id", 1);
                boolean active = id == currentCid;
                h.body.addView(Sheet.row(this,
                        active ? IconView.Kind.CHECK : IconView.Kind.CHAT,
                        active ? UiKit.ACCENT_SOFT : UiKit.SUBTLE,
                        active ? UiKit.ACCENT : UiKit.SUB,
                        c.optString("title", "会话"),
                        active ? "当前正在查看" : "点击切换",
                        !active, v -> {
                            h.dismiss();
                            currentCid = id;
                            switchTab(TAB_CHAT);
                            loadChatState();
                        }));
            }
        }
        h.body.addView(Sheet.primaryBtn(this, "压缩归档当前会话（省 Token）", UiKit.ACCENT_SOFT, UiKit.ACCENT, v -> {
            h.dismiss();
            Toast.makeText(this, "正在压缩归档更早消息…", Toast.LENGTH_SHORT).show();
            new Thread(() -> {
                try {
                    JSONObject b = new JSONObject();
                    b.put("conversation_id", currentCid);
                    b.put("keep_recent", 10);
                    ApiClient.Resp r = api.postJson("/api/conversations/compact", b, 90000);
                    runOnUiThread(() -> Toast.makeText(this,
                            r.ok() ? ("已压缩 " + r.json.optInt("compressed", 0) + " 条消息") : r.json.optString("error", "暂不需要压缩"),
                            Toast.LENGTH_LONG).show());
                } catch (Exception e) {
                    runOnUiThread(() -> Toast.makeText(this, "压缩失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
                }
            }).start();
        }));
        h.body.addView(Sheet.primaryBtn(this, "+  新建会话", UiKit.TEXT, Color.WHITE, v -> {
            h.dismiss();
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
        }));
    }

    private void showBotsSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/bots");
                if (!r.ok()) return;
                JSONArray arr = r.json.optJSONArray("bots");
                cachedBots = arr != null ? arr : new JSONArray();
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "机器人团队", "共 " + cachedBots.length() + " 位员工 Bot");
                    if (cachedBots.length() == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.BOT, "还没有员工 Bot", "新建一个专职助手帮你分担任务"));
                    } else {
                        for (int i = 0; i < cachedBots.length(); i++) {
                            JSONObject b = cachedBots.optJSONObject(i);
                            if (b == null) continue;
                            h.body.addView(Sheet.row(this, IconView.Kind.BOT, UiKit.ACCENT_SOFT, UiKit.ACCENT,
                                    b.optString("name", "Bot"), b.optString("duty", "暂无职责描述"),
                                    true, v -> { h.dismiss(); showBotActionSheet(b); }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "+  新建员工 Bot", UiKit.ACCENT, Color.WHITE, v -> {
                        h.dismiss();
                        showCreateBotSheet();
                    }));
                });
            } catch (Exception ignored) {}
        }).start();
    }

    private void showCreateBotSheet() {
        Sheet.Handle h = Sheet.create(this, "新建员工 Bot", "为你的不同工作场景创建专属助手");
        h.body.addView(Sheet.label(this, "Bot 名称"));
        EditText nameEt = Sheet.input(this, "例如：财务助手", false, true);
        h.body.addView(nameEt);
        h.body.addView(Sheet.label(this, "职责描述"));
        EditText dutyEt = Sheet.input(this, "例如：整理月度账单和预算", false, false);
        h.body.addView(dutyEt);
        h.body.addView(Sheet.label(this, "触发关键词（选填）"));
        EditText kwEt = Sheet.input(this, "逗号分隔，例如：账单,预算", false, true);
        h.body.addView(kwEt);
        h.body.addView(Sheet.primaryBtn(this, "创建 Bot", UiKit.ACCENT, Color.WHITE, v -> {
            String nm = nameEt.getText().toString().trim();
            if (nm.isEmpty()) { Toast.makeText(this, "请填写名称", Toast.LENGTH_SHORT).show(); return; }
            h.dismiss();
            new Thread(() -> {
                try {
                    JSONObject b = new JSONObject();
                    b.put("name", nm);
                    b.put("duty", dutyEt.getText().toString().trim());
                    b.put("keywords", kwEt.getText().toString().trim());
                    ApiClient.Resp r = api.postJson("/api/bots/add", b);
                    runOnUiThread(() -> {
                        Toast.makeText(this, r.ok() ? "创建成功" : r.json.optString("error", "创建失败"), Toast.LENGTH_SHORT).show();
                        if (r.ok()) showBotsSheet();
                    });
                } catch (Exception e) {
                    runOnUiThread(() -> Toast.makeText(this, "失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
                }
            }).start();
        }));
    }

    private void showBotActionSheet(JSONObject bot) {
        int bid = bot.optInt("id", 0);
        String name = bot.optString("name", "Bot");
        Sheet.Handle h = Sheet.create(this, name, bot.optString("duty", "暂无职责描述"));
        h.body.addView(Sheet.label(this, "派发新任务"));
        EditText taskEt = Sheet.input(this, "告诉「" + name + "」需要做什么…", false, false);
        h.body.addView(taskEt);
        h.body.addView(Sheet.primaryBtn(this, "立即派单执行", UiKit.ACCENT, Color.WHITE, v -> {
            String task = taskEt.getText().toString().trim();
            if (task.isEmpty()) return;
            h.dismiss();
            Toast.makeText(this, "已派单给「" + name + "」，正在执行…", Toast.LENGTH_SHORT).show();
            new Thread(() -> {
                try {
                    JSONObject b = new JSONObject();
                    b.put("id", bid);
                    b.put("task", task);
                    ApiClient.Resp r = api.postJson("/api/bots/dispatch", b, 120000);
                    runOnUiThread(() -> {
                        Sheet.Handle rh = Sheet.create(this, name + " · 执行结果", null);
                        TextView resTv = new TextView(this);
                        resTv.setText(formatMd(r.json.optString("reply", r.json.optString("error", "已完成"))));
                        resTv.setTextSize(14.5f);
                        resTv.setLineSpacing(UiKit.dp(this, 3), 1f);
                        resTv.setTextColor(UiKit.TEXT);
                        resTv.setTextIsSelectable(true);
                        LinearLayout.LayoutParams rp = new LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                        rp.bottomMargin = UiKit.dp(this, 14);
                        rh.body.addView(resTv, rp);
                        rh.body.addView(Sheet.primaryBtn(this, "知道了", UiKit.TEXT, Color.WHITE, x -> rh.dismiss()));
                    });
                } catch (Exception e) {
                    runOnUiThread(() -> Toast.makeText(this, "派单失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
                }
            }).start();
        }));
        h.body.addView(Sheet.primaryBtn(this, "删除 Bot", UiKit.DANGER_SOFT, UiKit.DANGER, v -> {
            h.dismiss();
            Sheet.confirm(this, "删除「" + name + "」", "删除后该 Bot 不会再被调度。", "确认删除", true, () -> new Thread(() -> {
                try {
                    JSONObject b = new JSONObject(); b.put("id", bid);
                    api.postJson("/api/bots/delete", b);
                    runOnUiThread(() -> { Toast.makeText(this, "已删除", Toast.LENGTH_SHORT).show(); showBotsSheet(); });
                } catch (Exception ignored) {}
            }).start());
        }));
    }

    private void showGroupsSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/groups");
                JSONArray arr = r.ok() ? r.json.optJSONArray("groups") : new JSONArray();
                int n = arr != null ? arr.length() : 0;
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "多 Bot 群聊", "共 " + n + " 个讨论群 · 支持自动拉人/退群");
                    if (n == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.GROUP, "还没有群聊", "把多个专职 Bot 拉到一起讨论方案"));
                    } else {
                        for (int i = 0; i < n; i++) {
                            JSONObject g = arr.optJSONObject(i);
                            if (g == null) continue;
                            JSONArray ms = g.optJSONArray("members");
                            h.body.addView(Sheet.row(this, IconView.Kind.GROUP, UiKit.PURPLE_SOFT, UiKit.PURPLE,
                                    g.optString("name", "群聊"),
                                    (ms != null ? ms.length() : 0) + " 位成员", true, v -> {
                                        h.dismiss();
                                        showGroupChatSheet(g);
                                    }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "+  新建多 Bot 群聊", UiKit.PURPLE, Color.WHITE, v -> {
                        h.dismiss();
                        showCreateGroupSheet();
                    }));
                });
            } catch (Exception ignored) {}
        }).start();
    }

    private void showCreateGroupSheet() {
        if (cachedBots.length() == 0) {
            Toast.makeText(this, "请先创建至少 1 个机器人", Toast.LENGTH_SHORT).show();
            return;
        }
        Sheet.Handle h = Sheet.create(this, "新建多 Bot 群聊", "选择初始成员并命名群聊");
        h.body.addView(Sheet.label(this, "群聊名称"));
        EditText gName = Sheet.input(this, "例如：星巴克小程序开发群", false, true);
        h.body.addView(gName);
        h.body.addView(Sheet.label(this, "选择初始成员"));

        boolean[] checked = new boolean[cachedBots.length()];
        for (int i = 0; i < cachedBots.length(); i++) {
            final int idx = i;
            checked[i] = i < 2;
            JSONObject b = cachedBots.optJSONObject(i);
            LinearLayout chipRow = new LinearLayout(this);
            chipRow.setOrientation(LinearLayout.HORIZONTAL);
            chipRow.setGravity(Gravity.CENTER_VERTICAL);
            chipRow.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 12), UiKit.dp(this, 14), UiKit.dp(this, 12));
            Runnable paint = () -> chipRow.setBackground(UiKit.round(this,
                    checked[idx] ? UiKit.PURPLE_SOFT : UiKit.SUBTLE, 14,
                    checked[idx] ? UiKit.PURPLE : UiKit.LINE, checked[idx] ? 2 : 1));
            paint.run();
            TextView nm = new TextView(this);
            nm.setText(b.optString("name", "Bot"));
            nm.setTextSize(14.5f);
            nm.setTypeface(Typeface.DEFAULT_BOLD);
            nm.setTextColor(UiKit.TEXT);
            chipRow.addView(nm, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            IconView ck = new IconView(this, IconView.Kind.CHECK, UiKit.PURPLE);
            ck.setVisibility(checked[idx] ? View.VISIBLE : View.INVISIBLE);
            chipRow.addView(ck, new LinearLayout.LayoutParams(UiKit.dp(this, 18), UiKit.dp(this, 18)));
            chipRow.setOnClickListener(v -> {
                checked[idx] = !checked[idx];
                ck.setVisibility(checked[idx] ? View.VISIBLE : View.INVISIBLE);
                paint.run();
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = UiKit.dp(this, 8);
            h.body.addView(chipRow, lp);
        }

        h.body.addView(Sheet.primaryBtn(this, "创建群聊", UiKit.PURPLE, Color.WHITE, v -> {
            String gn = gName.getText().toString().trim();
            if (gn.isEmpty()) gn = "Bot 讨论群";
            JSONArray ids = new JSONArray();
            for (int i = 0; i < cachedBots.length(); i++) {
                if (checked[i]) ids.put(cachedBots.optJSONObject(i).optInt("id"));
            }
            final String fgn = gn;
            h.dismiss();
            new Thread(() -> {
                try {
                    JSONObject b = new JSONObject();
                    b.put("name", fgn);
                    b.put("member_ids", ids);
                    ApiClient.Resp r = api.postJson("/api/groups/create", b);
                    runOnUiThread(() -> {
                        Toast.makeText(this, r.ok() ? "群聊已创建" : r.json.optString("error", "创建失败"), Toast.LENGTH_SHORT).show();
                        if (r.ok()) showGroupsSheet();
                    });
                } catch (Exception ignored) {}
            }).start();
        }));
    }

    private void showGroupChatSheet(JSONObject g) {
        if (g == null) return;
        int gid = g.optInt("id", 0);
        String gname = g.optString("name", "群聊");
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/groups/messages?id=" + gid);
                JSONArray msgs = r.ok() ? r.json.optJSONArray("messages") : new JSONArray();
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, gname, "群内 Bot 可自主拉人或退群", false, true);
                    if (msgs == null || msgs.length() == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.CHAT, "还没有讨论记录", "在下方发一句话开启协作"));
                    } else {
                        for (int i = Math.max(0, msgs.length() - 16); i < msgs.length(); i++) {
                            JSONObject m = msgs.optJSONObject(i);
                            if (m == null) continue;
                            LinearLayout card = new LinearLayout(this);
                            card.setOrientation(LinearLayout.VERTICAL);
                            card.setBackground(UiKit.round(this, UiKit.SUBTLE, 14, 0, 0));
                            card.setPadding(UiKit.dp(this, 12), UiKit.dp(this, 9), UiKit.dp(this, 12), UiKit.dp(this, 9));
                            TextView sn = new TextView(this);
                            sn.setText(m.optString("sender_name", "成员"));
                            sn.setTextSize(12);
                            sn.setTypeface(Typeface.DEFAULT_BOLD);
                            sn.setTextColor(UiKit.PURPLE);
                            card.addView(sn);
                            TextView ct = new TextView(this);
                            ct.setText(formatMd(m.optString("content", "")));
                            ct.setTextSize(14);
                            ct.setTextColor(UiKit.TEXT);
                            ct.setPadding(0, UiKit.dp(this, 2), 0, 0);
                            card.addView(ct);
                            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                            lp.bottomMargin = UiKit.dp(this, 8);
                            h.body.addView(card, lp);
                        }
                    }
                    EditText et = Sheet.input(this, "在群里发言…", false, false);
                    h.body.addView(et);
                    h.body.addView(Sheet.primaryBtn(this, "发送讨论", UiKit.PURPLE, Color.WHITE, v -> {
                        String txt = et.getText().toString().trim();
                        if (txt.isEmpty()) return;
                        h.dismiss();
                        Toast.makeText(this, "群成员正在讨论…", Toast.LENGTH_SHORT).show();
                        new Thread(() -> {
                            try {
                                JSONObject b = new JSONObject(); b.put("id", gid); b.put("text", txt);
                                api.postJson("/api/groups/send", b, 120000);
                                runOnUiThread(() -> showGroupChatSheet(g));
                            } catch (Exception ignored) {}
                        }).start();
                    }));
                    h.body.addView(Sheet.primaryBtn(this, "删除群聊", UiKit.DANGER_SOFT, UiKit.DANGER, v -> {
                        h.dismiss();
                        Sheet.confirm(this, "删除群聊", "确认删除「" + gname + "」？", "删除", true, () -> new Thread(() -> {
                            try {
                                JSONObject b = new JSONObject(); b.put("id", gid);
                                api.postJson("/api/groups/delete", b);
                                runOnUiThread(this::showGroupsSheet);
                            } catch (Exception ignored) {}
                        }).start());
                    }));
                });
            } catch (Exception ignored) {}
        }).start();
    }

    private void showMemoriesSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/memories");
                JSONArray arr = r.ok() ? r.json.optJSONArray("memories") : new JSONArray();
                JSONArray live = new JSONArray();
                if (arr != null) {
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject m = arr.optJSONObject(i);
                        if (m != null && !"deleted".equals(m.optString("status"))) live.put(m);
                    }
                }
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "记忆库", "共 " + live.length() + " 条长期记忆", false, live.length() > 3);
                    if (live.length() == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.BRAIN, "还没有记忆", "添加你的偏好与习惯，林泽会一直记住"));
                    } else {
                        for (int i = 0; i < live.length(); i++) {
                            JSONObject m = live.optJSONObject(i);
                            if (m == null) continue;
                            int mid = m.optInt("id", 0);
                            String content = m.optString("content", "");
                            h.body.addView(Sheet.row(this, IconView.Kind.BRAIN, UiKit.ROSE_SOFT, UiKit.ROSE,
                                    content.length() > 36 ? content.substring(0, 36) + "…" : content,
                                    m.optString("category", "fact"), true, v -> {
                                        h.dismiss();
                                        Sheet.Handle dh = Sheet.create(this, "记忆详情", null);
                                        TextView body = new TextView(this);
                                        body.setText(content);
                                        body.setTextSize(15);
                                        body.setLineSpacing(UiKit.dp(this, 3.5f), 1f);
                                        body.setTextColor(UiKit.TEXT);
                                        body.setTextIsSelectable(true);
                                        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(
                                                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                                        bp.bottomMargin = UiKit.dp(this, 16);
                                        dh.body.addView(body, bp);
                                        dh.body.addView(Sheet.primaryBtn(this, "删除这条记忆", UiKit.DANGER_SOFT, UiKit.DANGER, x -> {
                                            dh.dismiss();
                                            new Thread(() -> {
                                                try {
                                                    JSONObject b = new JSONObject(); b.put("id", mid);
                                                    api.postJson("/api/memories/delete", b);
                                                    runOnUiThread(this::showMemoriesSheet);
                                                } catch (Exception ignored) {}
                                            }).start();
                                        }));
                                    }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "+  添加新记忆", UiKit.TEXT, Color.WHITE, v -> {
                        h.dismiss();
                        Sheet.Handle ah = Sheet.create(this, "添加新记忆", "林泽会在后续对话里自动参考");
                        EditText et = Sheet.input(this, "例如：我每周二四六晚上去健身", false, false);
                        ah.body.addView(et);
                        ah.body.addView(Sheet.primaryBtn(this, "保存记忆", UiKit.ACCENT, Color.WHITE, x -> {
                            String txt = et.getText().toString().trim();
                            if (txt.isEmpty()) return;
                            ah.dismiss();
                            new Thread(() -> {
                                try {
                                    JSONObject b = new JSONObject();
                                    b.put("category", "fact");
                                    b.put("content", txt);
                                    api.postJson("/api/memories/add", b);
                                    runOnUiThread(this::showMemoriesSheet);
                                } catch (Exception ignored) {}
                            }).start();
                        }));
                    }));
                });
            } catch (Exception ignored) {}
        }).start();
    }

    private void showVaultSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/vault");
                JSONArray arr = r.ok() ? r.json.optJSONArray("items") : new JSONArray();
                int n = arr != null ? arr.length() : 0;
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "安全保险箱", "本地加密存储 · 不进入大模型");
                    if (n == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.LOCK, "保险箱为空", "账号、密码和 API 密钥请存这里，比直接发消息更安全"));
                    } else {
                        for (int i = 0; i < n; i++) {
                            JSONObject it = arr.optJSONObject(i);
                            if (it == null) continue;
                            String u = it.optString("username", "");
                            h.body.addView(Sheet.row(this, IconView.Kind.LOCK, UiKit.WARN_SOFT, UiKit.WARN,
                                    it.optString("name", "凭据"), u.isEmpty() ? "未填写账号" : u,
                                    true, v -> { h.dismiss(); showVaultItemSheet(it); }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "+  加密新增凭据", UiKit.WARN, Color.WHITE, v -> {
                        h.dismiss();
                        showAddVaultSheet();
                    }));
                });
            } catch (Exception ignored) {}
        }).start();
    }

    private void showAddVaultSheet() {
        Sheet.Handle h = Sheet.create(this, "加密保存凭据", "本地密文存储，绝不进入聊天记录或大模型");
        h.body.addView(Sheet.label(this, "名称 / 用途"));
        EditText nameEt = Sheet.input(this, "例如：星巴克后台", false, true);
        h.body.addView(nameEt);
        h.body.addView(Sheet.label(this, "账号 / 用户名（选填）"));
        EditText userEt = Sheet.input(this, "例如：admin@example.com", false, true);
        h.body.addView(userEt);
        h.body.addView(Sheet.label(this, "密码 / 密钥"));
        EditText secEt = Sheet.input(this, "输入密码或 API Key", true, true);
        h.body.addView(secEt);
        h.body.addView(Sheet.primaryBtn(this, "加密保存", UiKit.ACCENT, Color.WHITE, v -> {
            String nm = nameEt.getText().toString().trim();
            String sec = secEt.getText().toString();
            if (nm.isEmpty() || sec.isEmpty()) {
                Toast.makeText(this, "请填写名称和密钥", Toast.LENGTH_SHORT).show();
                return;
            }
            h.dismiss();
            new Thread(() -> {
                try {
                    JSONObject b = new JSONObject();
                    b.put("name", nm);
                    b.put("username", userEt.getText().toString().trim());
                    b.put("secret", sec);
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
            }).start();
        }));
    }

    private void showVaultItemSheet(JSONObject it) {
        int vid = it.optInt("id", 0);
        String name = it.optString("name", "凭据");
        String user = it.optString("username", "");
        Sheet.Handle h = Sheet.create(this, name, user.isEmpty() ? "未填写账号" : ("账号：" + user));
        h.body.addView(Sheet.primaryBtn(this, "解密查看并复制", UiKit.ACCENT, Color.WHITE, v -> {
            h.dismiss();
            new Thread(() -> {
                try {
                    JSONObject b = new JSONObject(); b.put("id", vid);
                    ApiClient.Resp r = api.postJson("/api/vault/reveal", b);
                    String sec = r.json.optString("secret", "");
                    runOnUiThread(() -> {
                        if (r.ok()) {
                            ClipboardManager cm = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                            if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("secret", sec));
                            Sheet.Handle rh = Sheet.create(this, name, "已自动复制到剪贴板");
                            TextView sv = new TextView(this);
                            sv.setText(sec);
                            sv.setTextSize(15);
                            sv.setTypeface(Typeface.MONOSPACE);
                            sv.setTextColor(UiKit.TEXT);
                            sv.setBackground(UiKit.round(this, UiKit.SUBTLE, 14, UiKit.LINE, 1));
                            sv.setPadding(UiKit.dp(this, 14), UiKit.dp(this, 14), UiKit.dp(this, 14), UiKit.dp(this, 14));
                            sv.setTextIsSelectable(true);
                            LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                            sp.bottomMargin = UiKit.dp(this, 12);
                            rh.body.addView(sv, sp);
                            rh.body.addView(Sheet.primaryBtn(this, "完成", UiKit.TEXT, Color.WHITE, x -> rh.dismiss()));
                        } else {
                            Toast.makeText(this, r.json.optString("error", "读取失败"), Toast.LENGTH_SHORT).show();
                        }
                    });
                } catch (Exception ignored) {}
            }).start();
        }));
        h.body.addView(Sheet.primaryBtn(this, "删除凭据", UiKit.DANGER_SOFT, UiKit.DANGER, v -> {
            h.dismiss();
            Sheet.confirm(this, "删除凭据", "确认永久删除「" + name + "」？", "确认删除", true, () -> new Thread(() -> {
                try {
                    JSONObject b = new JSONObject(); b.put("id", vid);
                    api.postJson("/api/vault/delete", b);
                    runOnUiThread(this::showVaultSheet);
                } catch (Exception ignored) {}
            }).start());
        }));
    }

    private final LruCache<String, Bitmap> imgCache = new LruCache<>(24);

    private static boolean isImageAttachmentPath(String path) {
        if (path == null) return false;
        String low = path.toLowerCase();
        return low.endsWith(".png") || low.endsWith(".jpg") || low.endsWith(".jpeg")
                || low.endsWith(".webp") || low.endsWith(".gif") || low.endsWith(".bmp");
    }

    private void showImageLightbox(Bitmap bmp) {
        if (bmp == null || isFinishing()) return;
        Dialog d = new Dialog(this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
        FrameLayout fl = new FrameLayout(this);
        fl.setBackgroundColor(Color.parseColor("#E6000000"));
        ImageView full = new ImageView(this);
        full.setImageBitmap(bmp);
        full.setScaleType(ImageView.ScaleType.FIT_CENTER);
        fl.addView(full, new FrameLayout.LayoutParams(-1, -1, Gravity.CENTER));
        fl.setOnClickListener(v -> d.dismiss());
        d.setContentView(fl);
        d.show();
    }

    private void loadRemoteThumbnail(String relPath, ImageView iv) {
        Bitmap cached = imgCache.get(relPath);
        if (cached != null) {
            iv.setImageBitmap(cached);
            iv.setOnClickListener(v -> showImageLightbox(cached));
            return;
        }
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getBytes("/api/files/raw?path=" + Uri.encode(relPath), 20000);
                if (r.ok() && r.bytes != null && r.bytes.length > 0) {
                    BitmapFactory.Options bounds = new BitmapFactory.Options();
                    bounds.inJustDecodeBounds = true;
                    BitmapFactory.decodeByteArray(r.bytes, 0, r.bytes.length, bounds);
                    int sample = 1;
                    while (bounds.outWidth / sample > 1280 || bounds.outHeight / sample > 1280) sample *= 2;
                    BitmapFactory.Options opts = new BitmapFactory.Options();
                    opts.inSampleSize = sample;
                    Bitmap bmp = BitmapFactory.decodeByteArray(r.bytes, 0, r.bytes.length, opts);
                    if (bmp != null) {
                        imgCache.put(relPath, bmp);
                        runOnUiThread(() -> {
                            iv.setImageBitmap(bmp);
                            iv.setOnClickListener(v -> showImageLightbox(bmp));
                        });
                    }
                }
            } catch (Exception ignored) {}
        }).start();
    }

    private String getAppVersion() {
        try {
            String vn = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
            if (vn != null && !vn.trim().isEmpty()) return vn.trim().replaceFirst("^[vV]", "");
        } catch (Exception ignored) {}
        return "3.16.0";
    }

    private static boolean isNewerVersion(String latest, String current) {
        try {
            String[] a = latest.replaceFirst("^[vV]", "").split("\\.");
            String[] b = current.replaceFirst("^[vV]", "").split("\\.");
            int n = Math.max(a.length, b.length);
            for (int i = 0; i < n; i++) {
                int av = i < a.length ? Integer.parseInt(a[i].replaceAll("[^0-9]", "")) : 0;
                int bv = i < b.length ? Integer.parseInt(b[i].replaceAll("[^0-9]", "")) : 0;
                if (av != bv) return av > bv;
            }
        } catch (Exception ignored) {}
        return false;
    }

    private void checkUpdateSheet() {
        Toast.makeText(this, "正在检查最新版本…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            try {
                String cur = getAppVersion();
                ApiClient.Resp r = api.getJson("/api/version?force=1&client_ver=" + Uri.encode(cur));
                String latest = r.json.optString("latest", cur);
                String dl = r.json.optString("android_apk", "");
                String page = r.json.optString("html_url", "https://github.com/13220103449/LinZe/releases");
                boolean newer = isNewerVersion(latest, cur);
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, newer ? ("发现新版本 v" + latest) : "已是最新版本",
                            newer ? r.json.optString("title") : ("当前运行纯原生版 v" + cur));
                    h.body.addView(Sheet.primaryBtn(this,
                            newer && !dl.isEmpty() ? "下载新版本 APK" : "打开 GitHub 发布页",
                            UiKit.ACCENT, Color.WHITE, v -> {
                                h.dismiss();
                                startActivity(new Intent(Intent.ACTION_VIEW,
                                        Uri.parse(newer && !dl.isEmpty() ? dl : page)));
                            }));
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "检查失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private String friendlyErr(String code, String fallback) {
        if ("LLM_RATE_LIMIT".equals(code)) return "模型请求过于频繁（429），稍等几秒再试或切到备用模型。";
        if ("LLM_AUTH".equals(code)) return "模型密钥或权限验证失败（401/403），请检查模型配置。";
        if ("LLM_TIMEOUT".equals(code)) return "模型响应超时，网络恢复后重发不会重复记账。";
        if ("LLM_NETWORK".equals(code)) return "网络连接失败，请检查服务器或网络状态。";
        if ("LLM_SERVER_ERROR".equals(code)) return "模型服务临时故障（5xx），稍后重试。";
        if ("LLM_UNCONFIGURED".equals(code)) return "还没配置模型，请先到设置里填写 API Key 与模型。";
        if ("BUDGET_EXCEEDED".equals(code)) return "已触发今日调用上限保护，可在设置里调整配额。";
        if ("PRIVACY_BLOCKED".equals(code)) return "私密模式已拦截云端外发，请先启动本机 Ollama。";
        return fallback;
    }

    private void showJobsSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/jobs?limit=25");
                JSONObject st = r.ok() ? (r.json.optJSONObject("stats") != null ? r.json.optJSONObject("stats") : new JSONObject()) : new JSONObject();
                JSONArray jobs = r.ok() ? (r.json.optJSONArray("jobs") != null ? r.json.optJSONArray("jobs") : new JSONArray()) : new JSONArray();
                String sub = "排队 " + st.optInt("queued", 0) + " · 执行中 " + st.optInt("running", 0)
                        + " · 完成 " + st.optInt("done", 0) + " · 失败 " + st.optInt("failed", 0);
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "后台任务队列", sub, false, jobs.length() > 3);
                    if (jobs.length() == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.CALENDAR, "暂无后台任务",
                                "耗时任务异步入队执行，不阻塞当前对话且重启可恢复"));
                    } else {
                        for (int i = 0; i < jobs.length(); i++) {
                            JSONObject j = jobs.optJSONObject(i);
                            if (j == null) continue;
                            int jid = j.optInt("id", 0);
                            String status = j.optString("status", "queued");
                            boolean isWarn = "awaiting_approval".equals(status) || "needs_review".equals(status);
                            int bg = "done".equals(status) ? UiKit.OK_SOFT
                                    : ("failed".equals(status) ? UiKit.DANGER_SOFT
                                    : (isWarn ? 0xFFFEF3C7
                                    : ("running".equals(status) ? UiKit.ACCENT_SOFT : UiKit.SUBTLE)));
                            int fg = "done".equals(status) ? UiKit.OK
                                    : ("failed".equals(status) ? UiKit.DANGER
                                    : (isWarn ? 0xFFB45309
                                    : ("running".equals(status) ? UiKit.ACCENT : UiKit.SUB)));
                            String stLabel = "awaiting_approval".equals(status) ? "待审批"
                                    : ("needs_review".equals(status) ? "待质检" : status);
                            String title = "#" + jid + " · " + j.optString("title", "任务");
                            String desc = stLabel + " · " + j.optString("bot_name", j.optString("kind", ""));
                            h.body.addView(Sheet.row(this, "done".equals(status) ? IconView.Kind.CHECK : IconView.Kind.CALENDAR,
                                    bg, fg, title, desc, true, v -> {
                                        h.dismiss();
                                        showJobDetailSheet(j);
                                    }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "刷新队列", UiKit.SUBTLE, UiKit.TEXT, v -> {
                        h.dismiss();
                        showJobsSheet();
                    }));
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "加载失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void showJobDetailSheet(JSONObject j) {
        int jid = j.optInt("id", 0);
        String status = j.optString("status", "");
        String stLabel = "awaiting_approval".equals(status) ? "待人工审批"
                : ("needs_review".equals(status) ? "主管质检未通过" : status);
        Sheet.Handle h = Sheet.create(this, "任务 #" + jid, stLabel + " · " + j.optString("bot_name", j.optString("kind", "")));
        String detail = j.optString("result", "");
        if (detail.isEmpty()) detail = j.optString("error", "暂无输出内容");
        TextView tv = new TextView(this);
        tv.setText(formatMd(detail));
        tv.setTextSize(14);
        tv.setLineSpacing(UiKit.dp(this, 3), 1f);
        tv.setTextColor(UiKit.TEXT);
        tv.setTextIsSelectable(true);
        LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tp.bottomMargin = UiKit.dp(this, 14);
        h.body.addView(tv, tp);
        if ("queued".equals(status)) {
            EditText steerEt = Sheet.input(this, "补充指令（Steer，可选）：执行前追加要求", false, true);
            h.body.addView(steerEt);
            h.body.addView(Sheet.primaryBtn(this, "补充指令（Steer）", UiKit.ACCENT, Color.WHITE, v -> {
                String note = steerEt.getText().toString().trim();
                if (note.isEmpty()) {
                    Toast.makeText(this, "请先输入补充指令", Toast.LENGTH_SHORT).show();
                    return;
                }
                h.dismiss();
                new Thread(() -> {
                    try {
                        JSONObject b = new JSONObject(); b.put("id", jid); b.put("note", note);
                        ApiClient.Resp sr = api.postJson("/api/jobs/steer", b);
                        runOnUiThread(() -> {
                            Toast.makeText(this, sr.ok() ? "已追加补充指令" : "追加失败", Toast.LENGTH_SHORT).show();
                            showJobsSheet();
                        });
                    } catch (Exception ignored) {}
                }).start();
            }));
            h.body.addView(Sheet.primaryBtn(this, "取消任务", UiKit.DANGER_SOFT, UiKit.DANGER, v -> {
                h.dismiss();
                new Thread(() -> {
                    try {
                        JSONObject b = new JSONObject(); b.put("id", jid);
                        api.postJson("/api/jobs/cancel", b);
                        runOnUiThread(this::showJobsSheet);
                    } catch (Exception ignored) {}
                }).start();
            }));
        } else if ("failed".equals(status) || "cancelled".equals(status) || "needs_review".equals(status)) {
            h.body.addView(Sheet.primaryBtn(this, "重新排队重试", UiKit.ACCENT, Color.WHITE, v -> {
                h.dismiss();
                new Thread(() -> {
                    try {
                        JSONObject b = new JSONObject(); b.put("id", jid);
                        api.postJson("/api/jobs/retry", b);
                        runOnUiThread(this::showJobsSheet);
                    } catch (Exception ignored) {}
                }).start();
            }));
        }
    }

    private void showHandoverSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/handover");
                JSONArray list = r.ok() ? (r.json.optJSONArray("handovers") != null ? r.json.optJSONArray("handovers") : new JSONArray()) : new JSONArray();
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "跨 Agent 交接", "自动脱敏读取技能/文档并分配员工 Bot", false, list.length() > 3);
                    if (list.length() == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.SERVER, "尚未扫描本机", "点击下方按钮探测 OpenClaw / Hermes / OpenCode"));
                    } else {
                        for (int i = 0; i < list.length(); i++) {
                            JSONObject it = list.optJSONObject(i);
                            if (it == null) continue;
                            String aid = it.optString("agent_id", "");
                            JSONObject rep = it.optJSONObject("report");
                            int sc = rep != null && rep.optJSONArray("skill_files") != null ? rep.optJSONArray("skill_files").length() : 0;
                            int dc = rep != null && rep.optJSONArray("doc_files") != null ? rep.optJSONArray("doc_files").length() : 0;
                            String assigned = rep != null && rep.optJSONObject("assigned_bot") != null
                                    ? (" · 已分配：" + rep.optJSONObject("assigned_bot").optString("name")) : "";
                            h.body.addView(Sheet.row(this, IconView.Kind.SERVER, UiKit.OK_SOFT, UiKit.OK,
                                    it.optString("agent_name", aid),
                                    "技能 " + sc + " · 文档 " + dc + assigned, true, v -> {
                                        h.dismiss();
                                        Toast.makeText(this, "已加入后台交接队列：" + aid, Toast.LENGTH_SHORT).show();
                                        new Thread(() -> {
                                            try {
                                                JSONObject b = new JSONObject();
                                                b.put("kind", "handover");
                                                b.put("agent_id", aid);
                                                b.put("conversation_id", currentCid);
                                                ApiClient.Resp er = api.postJson("/api/jobs/enqueue", b);
                                                runOnUiThread(() -> Toast.makeText(this,
                                                        er.ok() ? "已入队后台交接，完成后通知对话" : "入队失败", Toast.LENGTH_SHORT).show());
                                            } catch (Exception ignored) {}
                                        }).start();
                                    }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "扫描本机其他 Agent", UiKit.ACCENT, Color.WHITE, v -> {
                        h.dismiss();
                        Toast.makeText(this, "正在扫描本机…", Toast.LENGTH_SHORT).show();
                        new Thread(() -> {
                            try {
                                api.postJson("/api/handover/scan", new JSONObject());
                                runOnUiThread(this::showHandoverSheet);
                            } catch (Exception ignored) {}
                        }).start();
                    }));
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "加载失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void showApprovalSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/approval");
                String curMode = r.ok() ? r.json.optString("mode", "autonomous") : "autonomous";
                JSONArray serverModes = r.ok() ? r.json.optJSONArray("modes") : null;
                JSONArray logs = r.ok() ? r.json.optJSONArray("logs") : new JSONArray();
                JSONArray rules = r.ok() ? r.json.optJSONArray("always_allow") : new JSONArray();
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "自主审批策略", "控制林泽自动执行与人工确认的边界", false, true);
                    java.util.List<String[]> modeList = new java.util.ArrayList<>();
                    if (serverModes != null && serverModes.length() > 0) {
                        for (int i = 0; i < serverModes.length(); i++) {
                            JSONObject mo = serverModes.optJSONObject(i);
                            if (mo == null) continue;
                            String id = mo.optString("id", "");
                            String lbl = mo.optString("label", id);
                            if (!id.isEmpty()) {
                                String title = lbl.contains("（") ? lbl.substring(0, lbl.indexOf("（")) : lbl;
                                String desc = lbl.contains("（") ? lbl.substring(lbl.indexOf("（")) : "";
                                modeList.add(new String[]{id, title, desc});
                            }
                        }
                    }
                    if (modeList.isEmpty()) {
                        modeList.add(new String[]{"autonomous", "自主执行模式（推荐）", "L0/L1 自动执行，任务已授权的 L2 自动执行，L3 重大风险确认"});
                        modeList.add(new String[]{"smart", "智能自主", "仅 L0 只读和工作区文档自动放行"});
                        modeList.add(new String[]{"full_auto", "全权托管", "除删除/发布/sudo/rm -rf/密钥红线外自动放行"});
                        modeList.add(new String[]{"strict", "严格模式", "全部敏感操作均需你手动确认"});
                    }
                    for (String[] m : modeList) {
                        boolean active = m[0].equals(curMode);
                        h.body.addView(Sheet.row(this,
                                active ? IconView.Kind.CHECK : IconView.Kind.SHIELD,
                                active ? UiKit.ACCENT_SOFT : UiKit.SUBTLE,
                                active ? UiKit.ACCENT : UiKit.SUB,
                                m[1], m[2], !active, v -> {
                                    h.dismiss();
                                    new Thread(() -> {
                                        try {
                                            JSONObject b = new JSONObject();
                                            b.put("mode", m[0]);
                                            ApiClient.Resp sr = api.postJson("/api/approval/set", b);
                                            runOnUiThread(() -> {
                                                Toast.makeText(this, sr.ok() ? ("已切换：" + m[1]) : "切换失败", Toast.LENGTH_SHORT).show();
                                                if (sr.ok()) showApprovalSheet();
                                            });
                                        } catch (Exception ignored) {}
                                    }).start();
                                }));
                    }
                    if (rules != null && rules.length() > 0) {
                        TextView rt = Sheet.label(this, "始终允许规则（点击撤销 · " + rules.length() + "）");
                        rt.setPadding(UiKit.dp(this, 2), UiKit.dp(this, 10), 0, UiKit.dp(this, 6));
                        h.body.addView(rt);
                        for (int i = 0; i < Math.min(rules.length(), 10); i++) {
                            JSONObject rl = rules.optJSONObject(i);
                            if (rl == null) continue;
                            String rkey = rl.optString("key", "");
                            h.body.addView(Sheet.row(this, IconView.Kind.SHIELD, UiKit.OK_SOFT, UiKit.OK,
                                    rl.optString("summary", rkey), "点击撤销此规则", false, v -> {
                                        h.dismiss();
                                        new Thread(() -> {
                                            try {
                                                JSONObject b = new JSONObject(); b.put("key", rkey);
                                                api.postJson("/api/approval/always_allow/revoke", b);
                                                runOnUiThread(this::showApprovalSheet);
                                            } catch (Exception ignored) {}
                                        }).start();
                                    }));
                        }
                    }
                    TextView logTitle = Sheet.label(this, "最近自主放行记录（" + (logs != null ? logs.length() : 0) + "）");
                    logTitle.setPadding(UiKit.dp(this, 2), UiKit.dp(this, 10), 0, UiKit.dp(this, 6));
                    h.body.addView(logTitle);
                    if (logs == null || logs.length() == 0) {
                        TextView empty = new TextView(this);
                        empty.setText("暂无自主审批记录，林泽自动放行低风险操作后会留痕在这里。");
                        empty.setTextSize(12.5f);
                        empty.setTextColor(UiKit.SUB);
                        h.body.addView(empty);
                    } else {
                        for (int i = 0; i < Math.min(logs.length(), 8); i++) {
                            JSONObject it = logs.optJSONObject(i);
                            if (it == null) continue;
                            TextView row = new TextView(this);
                            row.setText(it.optString("at") + " · " + it.optString("summary") + "\n原因：" + it.optString("reason"));
                            row.setTextSize(12);
                            row.setTextColor(UiKit.SUB);
                            row.setBackground(UiKit.round(this, UiKit.SUBTLE, 12, 0, 0));
                            row.setPadding(UiKit.dp(this, 10), UiKit.dp(this, 8), UiKit.dp(this, 10), UiKit.dp(this, 8));
                            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                            lp.bottomMargin = UiKit.dp(this, 6);
                            h.body.addView(row, lp);
                        }
                    }
                });
            } catch (Exception ignored) {}
        }).start();
    }

    private void showMcpSheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/mcp/servers");
                JSONArray list = r.ok() ? (r.json.optJSONArray("servers") != null ? r.json.optJSONArray("servers") : new JSONArray()) : new JSONArray();
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "MCP 工具服务", "外部工具协议接入（stdio / Streamable HTTP）", false, true);
                    if (list.length() == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.SERVER, "暂无 MCP 服务", "点击下方添加远程 HTTP MCP 服务；本地 stdio 服务也可在网页端配置"));
                    } else {
                        for (int i = 0; i < list.length(); i++) {
                            JSONObject s = list.optJSONObject(i);
                            if (s == null) continue;
                            String sid = s.optString("id", "");
                            boolean en = s.optBoolean("enabled", true);
                            String sub = s.optString("transport", "http") + " · " + s.optInt("tool_count", 0) + " 工具"
                                    + (s.optString("last_error", "").isEmpty() ? "" : " · ⚠ " + s.optString("last_error"));
                            h.body.addView(Sheet.row(this, IconView.Kind.SERVER,
                                    en ? UiKit.ACCENT_SOFT : UiKit.SUBTLE, en ? UiKit.ACCENT : UiKit.MUTED,
                                    s.optString("name", sid), sub, true, v -> {
                                        h.dismiss();
                                        Sheet.Handle dh = Sheet.create(this, s.optString("name", sid), sub);
                                        dh.body.addView(Sheet.primaryBtn(this, "刷新发现工具", UiKit.ACCENT, Color.WHITE, x -> {
                                            dh.dismiss();
                                            new Thread(() -> {
                                                try {
                                                    JSONObject b = new JSONObject(); b.put("id", sid);
                                                    ApiClient.Resp rr = api.postJson("/api/mcp/servers/refresh", b, 30000);
                                                    runOnUiThread(() -> {
                                                        Toast.makeText(this, rr.ok() ? ("已刷新 " + rr.json.optInt("tool_count", 0) + " 个工具") : ("刷新失败：" + rr.json.optString("error", "")), Toast.LENGTH_LONG).show();
                                                        showMcpSheet();
                                                    });
                                                } catch (Exception ignored) {}
                                            }).start();
                                        }));
                                        dh.body.addView(Sheet.primaryBtn(this, en ? "停用服务" : "启用服务", UiKit.SUBTLE, UiKit.TEXT, x -> {
                                            dh.dismiss();
                                            new Thread(() -> {
                                                try {
                                                    JSONObject b = new JSONObject(); b.put("id", sid); b.put("enabled", !en);
                                                    api.postJson("/api/mcp/servers/update", b);
                                                    runOnUiThread(this::showMcpSheet);
                                                } catch (Exception ignored) {}
                                            }).start();
                                        }));
                                        dh.body.addView(Sheet.primaryBtn(this, "删除服务", UiKit.DANGER_SOFT, UiKit.DANGER, x -> {
                                            dh.dismiss();
                                            new Thread(() -> {
                                                try {
                                                    JSONObject b = new JSONObject(); b.put("id", sid);
                                                    api.postJson("/api/mcp/servers/delete", b);
                                                    runOnUiThread(this::showMcpSheet);
                                                } catch (Exception ignored) {}
                                            }).start();
                                        }));
                                    }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "+ 添加 HTTP MCP 服务", UiKit.ACCENT, Color.WHITE, v -> {
                        h.dismiss();
                        Sheet.Handle ah = Sheet.create(this, "添加 HTTP MCP 服务", "支持 Streamable HTTP JSON-RPC 2.0");
                        EditText nEt = Sheet.input(this, "名称，如 GitHub / 工具服务", false, true);
                        EditText uEt = Sheet.input(this, "URL，如 https://example.com/mcp", false, true);
                        EditText tEt = Sheet.input(this, "Bearer Token（选填）", true, true);
                        ah.body.addView(nEt); ah.body.addView(uEt); ah.body.addView(tEt);
                        ah.body.addView(Sheet.primaryBtn(this, "保存并接入", UiKit.ACCENT, Color.WHITE, x -> {
                            String nm = nEt.getText().toString().trim();
                            String url = uEt.getText().toString().trim();
                            String tok = tEt.getText().toString().trim();
                            ah.dismiss();
                            new Thread(() -> {
                                try {
                                    JSONObject b = new JSONObject();
                                    b.put("name", nm); b.put("transport", "http");
                                    b.put("url", url); b.put("auth_token", tok);
                                    b.put("require_approval", true);
                                    ApiClient.Resp ar = api.postJson("/api/mcp/servers/add", b);
                                    if (ar.ok()) {
                                        JSONObject rb = new JSONObject(); rb.put("id", ar.json.optString("id"));
                                        api.postJson("/api/mcp/servers/refresh", rb, 30000);
                                    }
                                    runOnUiThread(() -> {
                                        Toast.makeText(this, ar.ok() ? "已保存并尝试探测工具" : ar.json.optString("error", "添加失败"), Toast.LENGTH_SHORT).show();
                                        showMcpSheet();
                                    });
                                } catch (Exception ignored) {}
                            }).start();
                        }));
                    }));
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "加载失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void showHarness2Sheet() {
        new Thread(() -> {
            try {
                ApiClient.Resp r = api.getJson("/api/harness2");
                JSONObject inv = r.ok() && r.json.optJSONObject("inventory") != null ? r.json.optJSONObject("inventory") : new JSONObject();
                JSONArray lib = r.ok() && r.json.optJSONArray("library") != null ? r.json.optJSONArray("library") : new JSONArray();
                String sub = "技能 " + (inv.optJSONArray("skills") != null ? inv.optJSONArray("skills").length() : 0)
                        + " · 组件 " + inv.optInt("total_files", 0) + " · 经验 " + lib.length();
                runOnUiThread(() -> {
                    Sheet.Handle h = Sheet.create(this, "Harness² 递归优化", sub, false, true);
                    if (lib.length() == 0) {
                        h.body.addView(Sheet.emptyState(this, IconView.Kind.REFRESH, "经验库为空", "发起一次 Propose–Probe–Compose 递归优化沉淀组件树"));
                    } else {
                        for (int i = 0; i < lib.length(); i++) {
                            JSONObject e = lib.optJSONObject(i);
                            if (e == null) continue;
                            String dm = e.optString("domain", "general");
                            String eid = e.optString("entry_id", "");
                            h.body.addView(Sheet.row(this, IconView.Kind.CHECK, UiKit.OK_SOFT, UiKit.OK,
                                    e.optString("title", eid) + " [" + dm + "]",
                                    e.optString("lesson", e.optString("cue", "")), true, v -> {
                                        h.dismiss();
                                        Sheet.Handle dh = Sheet.create(this, e.optString("title", eid), "领域：" + dm);
                                        dh.body.addView(Sheet.primaryBtn(this, "应用到林泽（备份并同步技能）", UiKit.ACCENT, Color.WHITE, x -> {
                                            dh.dismiss();
                                            new Thread(() -> {
                                                try {
                                                    JSONObject b = new JSONObject();
                                                    b.put("domain", dm); b.put("entry_id", eid);
                                                    ApiClient.Resp pr = api.postJson("/api/harness2/promote", b);
                                                    runOnUiThread(() -> {
                                                        Toast.makeText(this, pr.ok() ? "已应用到林泽工作区与教训库" : "应用失败", Toast.LENGTH_SHORT).show();
                                                        showHarness2Sheet();
                                                    });
                                                } catch (Exception ignored) {}
                                            }).start();
                                        }));
                                        dh.body.addView(Sheet.primaryBtn(this, "删除此经验", UiKit.DANGER_SOFT, UiKit.DANGER, x -> {
                                            dh.dismiss();
                                            new Thread(() -> {
                                                try {
                                                    JSONObject b = new JSONObject();
                                                    b.put("domain", dm); b.put("entry_id", eid);
                                                    api.postJson("/api/harness2/delete", b);
                                                    runOnUiThread(this::showHarness2Sheet);
                                                } catch (Exception ignored) {}
                                            }).start();
                                        }));
                                    }));
                        }
                    }
                    h.body.addView(Sheet.primaryBtn(this, "+ 运行递归优化（k=1 并行）", UiKit.ACCENT, Color.WHITE, v -> {
                        h.dismiss();
                        Sheet.Handle rh = Sheet.create(this, "运行 Harness² 优化", "零 Token 离线递归对比并生成候选技能");
                        EditText tEt = Sheet.input(this, "任务，如：整理星巴克周报", false, true);
                        EditText dEt = Sheet.input(this, "领域，如 starbucks", false, true);
                        dEt.setText("general");
                        rh.body.addView(tEt); rh.body.addView(dEt);
                        rh.body.addView(Sheet.primaryBtn(this, "开始运行", UiKit.ACCENT, Color.WHITE, x -> {
                            String task = tEt.getText().toString().trim();
                            String domain = dEt.getText().toString().trim();
                            if (task.isEmpty()) { Toast.makeText(this, "请先填写任务", Toast.LENGTH_SHORT).show(); return; }
                            rh.dismiss();
                            new Thread(() -> {
                                try {
                                    JSONObject b = new JSONObject();
                                    b.put("task", task);
                                    b.put("domain", domain.isEmpty() ? "general" : domain);
                                    b.put("mode", "parallel");
                                    b.put("k", 1);
                                    b.put("use_llm", false);
                                    ApiClient.Resp rr = api.postJson("/api/harness2/run", b, 30000);
                                    runOnUiThread(() -> {
                                        Toast.makeText(this, rr.ok() ? ("完成盲选：" + rr.json.optString("chosen_id") + "（" + rr.json.optString("chosen_label") + "）") : "运行失败", Toast.LENGTH_SHORT).show();
                                        showHarness2Sheet();
                                    });
                                } catch (Exception ignored) {}
                            }).start();
                        }));
                    }));
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this, "加载失败：" + e.getMessage(), Toast.LENGTH_SHORT).show());
            }
        }).start();
    }

    private void showSettingsSheet() {
        Sheet.Handle h = Sheet.create(this, "账号与设置", "林泽纯原生客户端 v3.16.0");
        h.body.addView(Sheet.row(this, IconView.Kind.SERVER, UiKit.TEAL_SOFT, UiKit.TEAL,
                "节点配对与保活", "接入分布式节点网络（含电量感知）", true, v -> {
                    h.dismiss();
                    startActivity(new Intent(this, NodePairActivity.class));
                }));
        h.body.addView(Sheet.row(this, IconView.Kind.SHIELD, UiKit.OK_SOFT, UiKit.OK,
                "自主审批策略", "控制低风险自动放行与高危人工确认", true, v -> { h.dismiss(); showApprovalSheet(); }));
        h.body.addView(Sheet.row(this, IconView.Kind.SERVER, Color.parseColor("#E0E7FF"), Color.parseColor("#4F46E5"),
                "MCP 工具服务", "接入外部 stdio / HTTP MCP 工具", true, v -> { h.dismiss(); showMcpSheet(); }));
        h.body.addView(Sheet.row(this, IconView.Kind.REFRESH, Color.parseColor("#FEF3C7"), Color.parseColor("#B45309"),
                "Harness² 递归优化", "Propose-Probe-Compose 经验库与技能提升", true, v -> { h.dismiss(); showHarness2Sheet(); }));
        h.body.addView(Sheet.row(this, IconView.Kind.SERVER, UiKit.ACCENT_SOFT, UiKit.ACCENT,
                "服务器地址", api.getBaseUrl(), true, v -> {
                    h.dismiss();
                    Sheet.Handle sh = Sheet.create(this, "修改服务器地址", "支持公网域名或局域网 IP");
                    EditText et = Sheet.input(this, "https://linze.dhmip.cn", false, true);
                    et.setText(api.getBaseUrl());
                    sh.body.addView(et);
                    sh.body.addView(Sheet.primaryBtn(this, "保存并重连", UiKit.ACCENT, Color.WHITE, x -> {
                        api.setBaseUrl(et.getText().toString());
                        sh.dismiss();
                        loadChatState();
                    }));
                }));
        h.body.addView(Sheet.row(this, IconView.Kind.SHIELD, UiKit.OK_SOFT, UiKit.OK,
                "登录账号与密码", "设置或修改网页/App 通用密码", true, v -> {
                    h.dismiss();
                    Sheet.Handle ph = Sheet.create(this, "账号与密码", "修改后网页与客户端同步生效");
                    EditText uEt = Sheet.input(this, "用户名", false, true);
                    uEt.setText(api.getUsername());
                    EditText pEt = Sheet.input(this, "新密码（至少 6 位）", true, true);
                    ph.body.addView(uEt);
                    ph.body.addView(pEt);
                    ph.body.addView(Sheet.primaryBtn(this, "保存", UiKit.ACCENT, Color.WHITE, x -> {
                        ph.dismiss();
                        new Thread(() -> {
                            try {
                                JSONObject b = new JSONObject();
                                b.put("username", uEt.getText().toString().trim());
                                b.put("password", pEt.getText().toString());
                                ApiClient.Resp r = api.postJson("/api/auth/setup", b);
                                runOnUiThread(() -> Toast.makeText(this,
                                        r.ok() ? "已更新账号密码" : r.json.optString("error", "保存失败"), Toast.LENGTH_SHORT).show());
                            } catch (Exception ignored) {}
                        }).start();
                    }));
                }));
        h.body.addView(Sheet.row(this, IconView.Kind.REFRESH, Color.parseColor("#E0E7FF"), Color.parseColor("#4F46E5"),
                "检查更新", "当前版本 v" + getAppVersion(), true, v -> { h.dismiss(); checkUpdateSheet(); }));
        h.body.addView(Sheet.row(this, IconView.Kind.LOGOUT, UiKit.DANGER_SOFT, UiKit.DANGER,
                "退出登录", "清除本地会话并返回登录页", false, v -> {
                    h.dismiss();
                    Sheet.confirm(this, "退出登录", "确认退出当前账号吗？", "退出", true, () -> new Thread(() -> {
                        api.logout();
                        runOnUiThread(() -> { startActivity(new Intent(this, LoginActivity.class)); finish(); });
                    }).start());
                }));
    }

    @Override
    public void onBackPressed() {
        if (curTab != TAB_CHAT) {
            switchTab(TAB_CHAT);
            return;
        }
        Sheet.confirm(this, "退出林泽", "确定要关闭应用吗？", "退出", false, this::finish);
    }

    @Override
    protected void onDestroy() {
        polling = false;
        handler.removeCallbacksAndMessages(null);
        if (mp != null) { try { mp.stop(); mp.release(); } catch (Exception ignored) {} }
        super.onDestroy();
    }
}
