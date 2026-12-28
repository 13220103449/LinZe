package com.muse.agent;

import android.content.Context;
import android.content.SharedPreferences;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** Pure native REST API client supporting both linze_session cookie and X-Muse-Token. */
public class ApiClient {
    public static final String PREFS = "linze_native_prefs";
    public static final String KEY_URL = "server_url";
    public static final String KEY_TOKEN = "access_token";
    public static final String KEY_COOKIE = "session_cookie";
    public static final String KEY_USER = "username";
    public static final String DEFAULT_URL = "https://linze.dhmip.cn";

    private final SharedPreferences prefs;

    public ApiClient(Context ctx) {
        this.prefs = ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public String getBaseUrl() {
        String u = prefs.getString(KEY_URL, DEFAULT_URL);
        if (u == null || u.trim().isEmpty()) u = DEFAULT_URL;
        return u.endsWith("/") ? u.substring(0, u.length() - 1) : u;
    }

    public void setBaseUrl(String url) {
        String u = url == null ? DEFAULT_URL : url.trim();
        if (!u.startsWith("http://") && !u.startsWith("https://")) u = "https://" + u;
        if (u.endsWith("/")) u = u.substring(0, u.length() - 1);
        prefs.edit().putString(KEY_URL, u).apply();
    }

    public String getToken() {
        return prefs.getString(KEY_TOKEN, "");
    }

    public void setToken(String tok) {
        prefs.edit().putString(KEY_TOKEN, tok == null ? "" : tok.trim()).apply();
    }

    public String getCookie() {
        return prefs.getString(KEY_COOKIE, "");
    }

    public void setCookie(String c) {
        prefs.edit().putString(KEY_COOKIE, c == null ? "" : c).apply();
    }

    public String getUsername() {
        return prefs.getString(KEY_USER, "");
    }

    public void setUsername(String u) {
        prefs.edit().putString(KEY_USER, u == null ? "" : u).apply();
    }

    public void logout() {
        try { postJson("/api/auth/logout", new JSONObject()); } catch (Exception ignored) {}
        prefs.edit().remove(KEY_COOKIE).remove(KEY_TOKEN).remove(KEY_USER).apply();
    }

    private HttpURLConnection open(String path, String method, int timeoutMs) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(getBaseUrl() + path).openConnection();
        conn.setRequestMethod(method);
        conn.setConnectTimeout(10000);
        conn.setReadTimeout(timeoutMs);
        String tok = getToken();
        if (tok != null && !tok.isEmpty()) conn.setRequestProperty("X-Muse-Token", tok);
        String ck = getCookie();
        if (ck != null && !ck.isEmpty()) conn.setRequestProperty("Cookie", ck);
        conn.setRequestProperty("Accept", "application/json");
        return conn;
    }

    private void captureCookie(HttpURLConnection conn) {
        String setCookie = conn.getHeaderField("Set-Cookie");
        if (setCookie != null && setCookie.contains("linze_session=")) {
            int start = setCookie.indexOf("linze_session=");
            int end = setCookie.indexOf(';', start);
            String val = end > start ? setCookie.substring(start, end) : setCookie.substring(start);
            if (!val.endsWith("=")) setCookie(val);
        }
    }

    private static byte[] readAll(InputStream is) throws Exception {
        if (is == null) return new byte[0];
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = is.read(buf)) >= 0) bos.write(buf, 0, n);
        is.close();
        return bos.toByteArray();
    }

    public static class Resp {
        public final int code;
        public final JSONObject json;
        public final byte[] bytes;
        public final String contentType;
        public Resp(int code, JSONObject json, byte[] bytes, String ct) {
            this.code = code; this.json = json; this.bytes = bytes; this.contentType = ct;
        }
        public boolean ok() { return code >= 200 && code < 300; }
    }

    public Resp getJson(String path) throws Exception {
        HttpURLConnection conn = open(path, "GET", 20000);
        try {
            int code = conn.getResponseCode();
            captureCookie(conn);
            byte[] raw = readAll(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            String s = new String(raw, StandardCharsets.UTF_8);
            JSONObject obj = s.trim().startsWith("{") ? new JSONObject(s) : new JSONObject();
            return new Resp(code, obj, raw, conn.getContentType());
        } finally {
            conn.disconnect();
        }
    }

    public Resp postJson(String path, JSONObject body) throws Exception {
        return postJson(path, body, 60000);
    }

    public Resp postJson(String path, JSONObject body, int timeoutMs) throws Exception {
        HttpURLConnection conn = open(path, "POST", timeoutMs);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        byte[] payload = (body == null ? "{}" : body.toString()).getBytes(StandardCharsets.UTF_8);
        try {
            OutputStream os = conn.getOutputStream();
            os.write(payload);
            os.flush();
            os.close();
            int code = conn.getResponseCode();
            captureCookie(conn);
            byte[] raw = readAll(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            String s = new String(raw, StandardCharsets.UTF_8);
            JSONObject obj = s.trim().startsWith("{") ? new JSONObject(s) : new JSONObject();
            return new Resp(code, obj, raw, conn.getContentType());
        } finally {
            conn.disconnect();
        }
    }

    public Resp getBytes(String path, int timeoutMs) throws Exception {
        HttpURLConnection conn = open(path, "GET", timeoutMs);
        conn.setRequestProperty("Accept", "*/*");
        try {
            int code = conn.getResponseCode();
            captureCookie(conn);
            byte[] raw = readAll(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            return new Resp(code, null, raw, conn.getContentType());
        } finally {
            conn.disconnect();
        }
    }

    public Resp postBytes(String path, JSONObject body, int timeoutMs) throws Exception {
        HttpURLConnection conn = open(path, "POST", timeoutMs);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);
        try {
            OutputStream os = conn.getOutputStream();
            os.write(payload);
            os.flush();
            os.close();
            int code = conn.getResponseCode();
            byte[] raw = readAll(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            return new Resp(code, null, raw, conn.getContentType());
        } finally {
            conn.disconnect();
        }
    }
}
