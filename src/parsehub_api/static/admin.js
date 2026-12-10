import { startAurora } from "/static/aurora.js";
import { tryLiquidGlass } from "/static/glass.js";
import { initTheme } from "/static/theme.js";

initTheme();

const $ = (id) => document.getElementById(id);
const credentialDialog = $("credentialDialog");
const secretDialog = $("secretDialog");

let adminToken = sessionStorage.getItem("parsehub_admin") || "";
let platformRows = [];
let toastTimer = 0;

/* ---------- background + liquid glass ---------- */

startAurora($("aurora"), [
  "rgba(52, 211, 153, 0.34)",
  "rgba(34, 211, 238, 0.32)",
  "rgba(84, 58, 255, 0.45)",
  "rgba(59, 130, 246, 0.34)",
]);

tryLiquidGlass({
  root: $("root"),
  elements: [$("glassHeader"), $("login")],
  configs: {
    glassHeader: { cornerRadius: 37, zRadius: 26, blurAmount: 0.32, refraction: 0.55, brightness: -0.07, shadowOpacity: 0.25 },
    login: { cornerRadius: 28, zRadius: 32, blurAmount: 0.45, refraction: 0.6, brightness: -0.05, shadowOpacity: 0.3 },
  },
});

/* ---------- helpers ---------- */

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function fmt(timestamp) {
  return timestamp ? new Date(timestamp * 1000).toLocaleString() : "从未";
}

function toast(message) {
  const node = $("toast");
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), 2400);
}

async function api(path, options = {}) {
  options.headers = { ...(options.headers || {}), "X-Admin-Token": adminToken };
  if (options.body) options.headers["Content-Type"] = "application/json";
  const response = await fetch(path, options);
  let payload;
  try {
    payload = await response.json();
  } catch {
    // A reverse proxy returning an HTML error page would otherwise surface a
    // cryptic JSON parse error; give the caller something actionable.
    throw new Error(`请求失败：HTTP ${response.status}`);
  }
  if (!payload.ok) throw new Error(payload.error?.message || `请求失败：HTTP ${response.status}`);
  return payload.data;
}

/* ---------- auth ---------- */

async function login() {
  adminToken = $("token").value;
  try {
    await api("/api/admin/status");
    sessionStorage.setItem("parsehub_admin", adminToken);
    showApp();
  } catch (error) {
    toast(error.message);
  }
}

function logout() {
  sessionStorage.removeItem("parsehub_admin");
  location.reload();
}

async function showApp() {
  $("login").hidden = true;
  $("app").hidden = false;
  await Promise.all([loadStatus(), loadKeys(), loadPlatforms(), loadShowcase()]);
}

async function loadShowcase() {
  try {
    const data = await api("/api/admin/showcase");
    $("ytKeyNote").textContent = data.youtube_configured
      ? ""
      : "YouTube 未配置 API Key，暂不展示";
    $("showcaseList").innerHTML = data.platforms.map((p) => {
      const status = p.ok === true ? `${p.count} 条` : p.ok === false ? "抓取失败" : "未刷新";
      return `<div class="item">
        <div>
          <div class="name">${esc(p.label)} <span class="pill ${p.enabled ? "on" : ""}">${p.enabled ? "展示中" : "已隐藏"}</span></div>
          <div class="muted hint">${status} · 上次更新 ${fmt(p.fetched_at)}</div>
        </div>
        <div class="row" style="margin:0; align-items:center; gap:8px">
          <input type="number" min="1" max="50" value="${p.item_limit}" data-limit="${esc(p.platform)}" style="width:72px" aria-label="条数">
          <button class="btn small" data-toggle-sc="${esc(p.platform)}" data-en="${p.enabled ? 0 : 1}">${p.enabled ? "隐藏" : "展示"}</button>
        </div>
      </div>`;
    }).join("");
    const enabled = new Set(data.youtube_regions_enabled || []);
    $("ytRegions").innerHTML = (data.youtube_regions_available || [])
      .map((r) => `<button class="chip mini ${enabled.has(r.code) ? "active" : ""}" data-region="${esc(r.code)}" type="button">${esc(r.label)}</button>`)
      .join("");
  } catch (error) {
    $("showcaseList").innerHTML = `<div class="muted">${esc(error.message)}</div>`;
  }
}

/* ---------- status & keys ---------- */

async function loadStatus() {
  const status = await api("/api/admin/status");
  $("status").innerHTML =
    `支持平台：<b>${status.platform_count}</b><br>` +
    `动态 Key：<b>${status.api_key_count}</b><br>` +
    `Redis：<b>${status.redis ? "已启用" : "单机模式"}</b>`;
}

async function loadKeys() {
  const rows = await api("/api/admin/keys");
  $("keys").innerHTML = rows.length
    ? rows.map((key) => `<div class="item">
        <div>
          <div class="name">${esc(key.name)} <span class="pill ${key.enabled ? "on" : ""}">${key.enabled ? "启用" : "停用"}</span></div>
          <div class="muted hint">${esc(key.prefix)}… · 日额度 ${key.daily_quota || "默认"} · 最近使用 ${fmt(key.last_used_at)}</div>
        </div>
        <div class="row" style="margin:0">
          <button class="btn small" data-toggle="${esc(key.id)}" data-enabled="${key.enabled ? 0 : 1}" type="button">${key.enabled ? "停用" : "启用"}</button>
          <button class="btn danger small" data-delete="${esc(key.id)}" type="button">删除</button>
        </div>
      </div>`).join("")
    : '<div class="muted">尚未生成动态 API Key</div>';
}

async function createKey() {
  const name = $("keyName").value.trim();
  const quota = Number($("keyQuota").value) || null;
  if (!name) { toast("请输入名称"); return; }
  try {
    const created = await api("/api/admin/keys", { method: "POST", body: JSON.stringify({ name, daily_quota: quota }) });
    $("newSecret").textContent = created.api_key;
    secretDialog.showModal();
    $("keyName").value = "";
    $("keyQuota").value = "";
    await Promise.all([loadKeys(), loadStatus()]);
  } catch (error) {
    toast(error.message);
  }
}

async function toggleKey(id, enabled) {
  try {
    await api(`/api/admin/keys/${id}`, { method: "PATCH", body: JSON.stringify({ enabled }) });
    loadKeys();
  } catch (error) {
    toast(error.message);
  }
}

async function deleteKey(id) {
  if (!confirm("确定永久删除这个 API Key？")) return;
  try {
    await api(`/api/admin/keys/${id}`, { method: "DELETE" });
    loadKeys();
    loadStatus();
  } catch (error) {
    toast(error.message);
  }
}

/* ---------- platform credentials ---------- */

async function loadPlatforms() {
  platformRows = await api("/api/admin/credentials");
  $("platforms").innerHTML = platformRows.map((row, index) => {
    const policy = row.cookie_policy;
    const label = !policy.supported
      ? "不支持 Cookie"
      : row.cookie_configured
        ? "Cookie 已配置"
        : policy.required.length
          ? "需要 Cookie"
          : "Cookie 可选";
    return `<div class="platform-card">
      <div class="top">
        <div class="name">${esc(row.name)}</div>
        <span class="status ${row.cookie_configured ? "ok" : ""}">${label}</span>
      </div>
      <div class="muted hint">${policy.required.length ? "必需：" + esc(policy.required.join(", ")) : policy.supported ? "无硬性必需字段" : "当前解析器不读取 Cookie"}<br>代理：${esc(row.proxy || "默认出口")}</div>
      <div style="margin-top:11px">
        <button class="btn small" data-credential="${index}" type="button">${policy.supported ? "设置 Cookie / 代理" : "设置代理"}</button>
      </div>
    </div>`;
  }).join("");
}

function openCredential(row) {
  const policy = row.cookie_policy;
  $("platformId").value = row.platform;
  $("credentialTitle").textContent = `${row.name} 设置`;
  $("cookie").value = "";
  $("cookie").disabled = !policy.supported;
  $("proxy").value = "";
  $("proxy").placeholder = row.proxy ? `已配置 ${row.proxy}，留空保留` : "输入代理地址";
  $("removeProxy").checked = false;
  const required = policy.required.length ? `<b>必需字段：</b>${esc(policy.required.join(", "))}<br>` : "";
  const recommended = policy.recommended.length ? `<b>推荐字段：</b>${esc(policy.recommended.join(", "))}<br>` : "";
  $("cookieHint").innerHTML = required + recommended + esc(policy.note);
  credentialDialog.showModal();
}

async function saveCredential() {
  const platform = $("platformId").value;
  const cookie = $("cookie").disabled ? null : ($("cookie").value || null);
  const proxy = $("removeProxy").checked ? null : ($("proxy").value.trim() || undefined);
  try {
    const result = await api(`/api/admin/credentials/${platform}`, { method: "PUT", body: JSON.stringify({ cookie, proxy }) });
    credentialDialog.close();
    toast(result.warnings.length ? `已保存；${result.warnings.join("；")}` : "已保存");
    loadPlatforms();
  } catch (error) {
    toast(error.message);
  }
}

async function clearCredential() {
  const platform = $("platformId").value;
  if (!confirm("清除这个平台的 Cookie 和代理？")) return;
  await api(`/api/admin/credentials/${platform}`, { method: "DELETE" });
  credentialDialog.close();
  loadPlatforms();
}

function copySecret() {
  navigator.clipboard.writeText($("newSecret").textContent);
  toast("已复制");
}

/* ---------- events ---------- */

$("loginBtn").addEventListener("click", login);
$("logoutBtn").addEventListener("click", logout);
$("createKeyBtn").addEventListener("click", createKey);
$("saveCredentialBtn").addEventListener("click", saveCredential);
$("clearCredentialBtn").addEventListener("click", clearCredential);
$("closeCredentialBtn").addEventListener("click", () => credentialDialog.close());
$("copySecretBtn").addEventListener("click", copySecret);
$("closeSecretBtn").addEventListener("click", () => secretDialog.close());

$("token").addEventListener("keydown", (event) => { if (event.key === "Enter") login(); });

$("keys").addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-toggle]");
  if (toggle) { toggleKey(toggle.dataset.toggle, toggle.dataset.enabled === "1"); return; }
  const remove = event.target.closest("[data-delete]");
  if (remove) deleteKey(remove.dataset.delete);
});

$("platforms").addEventListener("click", (event) => {
  const button = event.target.closest("[data-credential]");
  if (button) openCredential(platformRows[Number(button.dataset.credential)]);
});

async function setShowcase(platform, body) {
  try {
    await api(`/api/admin/showcase/${platform}`, { method: "PUT", body: JSON.stringify(body) });
    loadShowcase();
  } catch (error) {
    toast(error.message);
  }
}

$("showcaseList").addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-toggle-sc]");
  if (toggle) setShowcase(toggle.dataset.toggleSc, { enabled: toggle.dataset.en === "1" });
});

$("showcaseList").addEventListener("change", (event) => {
  const input = event.target.closest("[data-limit]");
  if (input) {
    const value = Math.max(1, Math.min(50, Number(input.value) || 12));
    setShowcase(input.dataset.limit, { item_limit: value });
  }
});

$("ytRegions").addEventListener("click", (event) => {
  const chip = event.target.closest("[data-region]");
  if (chip) chip.classList.toggle("active");
});

$("saveRegionsBtn").addEventListener("click", async () => {
  const regions = [...document.querySelectorAll("#ytRegions .chip.active")].map((c) => c.dataset.region);
  try {
    await api("/api/admin/showcase/youtube-regions", { method: "PUT", body: JSON.stringify({ regions }) });
    toast("地区已保存，下次刷新生效");
    await api("/api/admin/showcase/refresh", { method: "POST" });
    loadShowcase();
  } catch (error) {
    toast(error.message);
  }
});

$("refreshShowcaseBtn").addEventListener("click", async () => {
  const btn = $("refreshShowcaseBtn");
  btn.disabled = true;
  btn.textContent = "刷新中…";
  try {
    const result = await api("/api/admin/showcase/refresh", { method: "POST" });
    toast(result.refreshed ? "已刷新" : "榜单正在刷新");
    loadShowcase();
  } catch (error) {
    toast(error.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "立即刷新榜单";
  }
});

/* ---------- boot ---------- */

if (adminToken) {
  api("/api/admin/status").then(showApp).catch(() => sessionStorage.removeItem("parsehub_admin"));
}
