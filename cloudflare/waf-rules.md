# Cloudflare 免费版 WAF 与限流规则配置清单（针对 `linze.dhmip.cn`）

在 Cloudflare Dashboard 选择域名 **`dhmip.cn`** → 左侧 **Security（安全性）**：

---

## 1. 免费速率限制规则（Rate limiting rules，Free 版赠送 1 条）

- **路径**：`Security → WAF → Rate limiting rules → Create rule`
- **规则名**：`LinZe Auth Rate Limit`
- **匹配条件（Edit expression）**：
  ```text
  (http.host eq "linze.dhmip.cn" and starts_with(http.request.uri.path, "/api/auth/"))
  ```
- **阈值**：按 `IP` 统计，**10 秒内超过 10 次请求**（Free 版固定窗口 10 秒）
- **动作**：`Block`（拦截 10 秒，或用 `Managed Challenge`）

> 效果：在请求打到你家 Mac mini 之前直接拦住登录/验证码爆破。

---

## 2. 免费 WAF 自定义规则（Custom rules，Free 版赠送 5 条）

- **路径**：`Security → WAF → Custom rules → Create rule`

### 规则 A：拦截常见扫描器探测路径
- **规则名**：`LinZe Block Scanners`
- **表达式**：
  ```text
  (http.host eq "linze.dhmip.cn" and (
    http.request.uri.path contains "/.env" or
    http.request.uri.path contains "/.git" or
    http.request.uri.path contains "wp-login.php" or
    http.request.uri.path contains "wp-admin" or
    http.request.uri.path contains "phpmyadmin" or
    http.request.uri.path contains "xmlrpc.php" or
    http.request.uri.path contains "/actuator" or
    http.request.uri.path contains "config.json"
  ))
  ```
- **动作**：`Block`

### 规则 B：仅拦截明显非正常方法
- **规则名**：`LinZe Allow Only Safe Methods`
- **表达式**：
  ```text
  (http.host eq "linze.dhmip.cn" and not http.request.method in {"GET" "POST" "HEAD" "OPTIONS"})
  ```
- **动作**：`Block`

### 规则 C（可选）：对非大陆 IP 访问登录页弹出人机验证
> ⚠️ 如果你手机常开 VPN/代理访问 `linze.dhmip.cn`，**不要开这条**，否则会经常弹验证影响安卓 App。
- **表达式**：
  ```text
  (http.host eq "linze.dhmip.cn" and starts_with(http.request.uri.path, "/api/auth/") and ip.geoip.country ne "CN")
  ```
- **动作**：`Managed Challenge`

---

## 3. 顺手开启基础免费防护
- `Security → Settings → Browser Integrity Check`：**开启**
- `Security → Bots → Bot Fight Mode`：**按需**（⚠️ 若开启后拦截了安卓 App 的 Java HTTP 请求，请关闭或给 App 加自定义 header 规则放行）
- `SSL/TLS → Edge Certificates → Always Use HTTPS`：**开启**
