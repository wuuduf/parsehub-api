import { toast, copyTextToClipboard } from "/static/feedback.js";
import { initTheme } from "/static/theme.js";
import { esc, fetchData } from "/static/common.js";

initTheme();

const $ = (id) => document.getElementById(id);
const credentialDialog = $("credentialDialog");
const secretDialog = $("secretDialog");

let adminToken = sessionStorage.getItem("parsehub_admin") || "";
let platformRows = [];
let credentialEditor;
const sectionRequests = new Map();
let regionRevision = 0;
let regionsDirty = false;
const pendingCredentials = new Map();

/* ---------- helpers ---------- */

function fmt(timestamp) {
  return timestamp ? new Date(timestamp * 1000).toLocaleString() : "从未";
}

async function api(path, options = {}) {
  const token = adminToken;
  try {
    return await fetchData(path, { ...options, headers: { "X-Admin-Token": token } });
  } catch (error) {
    if (token === adminToken && error.status === 401 && error.code === "ADMIN_UNAUTHORIZED") {
      if (token === sessionStorage.getItem("parsehub_admin")) sessionStorage.removeItem("parsehub_admin");
      adminToken = "";
      if (!$("app").hidden) logout();
    }
    throw error;
  }
}

/* ---------- auth ---------- */

async function login(restore = false) {
  if ($("login").hasAttribute("aria-busy")) return;
  $("login").setAttribute("aria-busy", "true");
  $("loginError").textContent = "";
  $("loginBtn").textContent = "验证中";
  setBusy($("loginBtn"), true);
  setBusy($("retryLogin"), true);
  adminToken = restore ? sessionStorage.getItem("parsehub_admin") : $("token").value;
  try {
    const status = await api("/api/admin/status");
    sessionStorage.setItem("parsehub_admin", adminToken);
    $("token").value = "";
    $("login").hidden = true;
    $("app").hidden = false;
    renderStatus(status);
    loadKeys();
    loadPlatforms();
    loadShowcase();
  } catch (error) {
    $("loginError").textContent = error.message;
    $("retryLogin").hidden = !sessionStorage.getItem("parsehub_admin");
  } finally {
    $("login").removeAttribute("aria-busy");
    $("loginBtn").textContent = "进入管理台";
    setBusy($("loginBtn"), false);
    setBusy($("retryLogin"), false);
  }
}

function logout() {
  sessionStorage.removeItem("parsehub_admin");
  location.reload();
}

async function loadSection(id, path, render) {
  const section = $(id);
  const request = api(path);
  sectionRequests.set(id, request);
  section.setAttribute("aria-busy", "true");
  section.innerHTML = '<span class="muted hint" role="status">正在加载…</span>';
  try {
    const data = await request;
    if (sectionRequests.get(id) === request) render(data);
  } catch (error) {
    if (sectionRequests.get(id) !== request) return;
    section.innerHTML = `<div class="section-error" role="alert">${esc(error.message)}
      <button class="btn small" type="button">重试</button></div>`;
    section.querySelector("button").addEventListener("click", () => loadSection(id, path, render));
  } finally {
    if (sectionRequests.get(id) === request) {
      sectionRequests.delete(id);
      section.removeAttribute("aria-busy");
    }
  }
}

function loadShowcase() {
  return loadSection("showcaseList", "/api/admin/showcase", data => {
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
    $("regionSettings").hidden = !data.youtube_regions_available?.length;
    if (regionsDirty) return;
    const enabled = new Set(data.youtube_regions_enabled || []);
    $("ytRegions").innerHTML = (data.youtube_regions_available || [])
      .map((r) => `<button class="chip mini ${enabled.has(r.code) ? "active" : ""}" aria-pressed="${enabled.has(r.code)}" data-region="${esc(r.code)}" type="button">${esc(r.label)}</button>`)
      .join("");
  });
}

/* ---------- status & keys ---------- */

function loadStatus() {
  return loadSection("status", "/api/admin/status", renderStatus);
}

function renderStatus(status) {
  $("status").innerHTML =
    `支持平台：<b>${esc(status.platform_count)}</b><br>` +
    `动态 Key：<b>${esc(status.api_key_count)}</b><br>` +
    `Redis：<b>${status.redis ? "已启用" : "单机模式"}</b>`;
}

function loadKeys() {
  return loadSection("keys", "/api/admin/keys", renderKeys);
}

function renderKeys(rows) {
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
  if (!name) { toast("请输入名称", null); return; }
  const created = await api("/api/admin/keys", { method: "POST", body: JSON.stringify({ name, daily_quota: quota }) });
  $("newSecret").textContent = created.api_key;
  secretDialog.querySelector(".dialog-status")?.replaceChildren();
  secretDialog.showModal();
  $("keyName").value = "";
  $("keyQuota").value = "";
  await Promise.all([loadKeys(), loadStatus()]);
}

async function toggleKey(id, enabled) {
  try {
    await api(`/api/admin/keys/${id}`, { method: "PATCH", body: JSON.stringify({ enabled }) });
    loadKeys();
  } catch (error) {
    toast(error.message, null);
  }
}

async function deleteKey(id) {
  if (!confirm("确定永久删除这个 API Key？")) return;
  try {
    await api(`/api/admin/keys/${id}`, { method: "DELETE" });
    loadKeys();
    loadStatus();
  } catch (error) {
    toast(error.message, null);
  }
}

/* ---------- platform credentials ---------- */

function needsCookie(row) {
  return row.cookie_policy.supported && !row.cookie_configured && row.cookie_policy.required.length > 0;
}

function loadPlatforms() {
  $("noPlatforms").hidden = true;
  $("platformFilter").disabled = true;
  return loadSection("platforms", "/api/admin/credentials", renderPlatforms);
}

function renderPlatforms(rows) {
  $("platformFilter").disabled = false;
  platformRows = rows.sort((first, second) => Number(needsCookie(second)) - Number(needsCookie(first)));
  $("platforms").innerHTML = platformRows.map((row, index) => {
    return `<div class="platform-card">
      <div class="name">${esc(row.name)}</div>
      <span class="status"></span>
      <div class="muted hint" data-details></div>
      <div class="muted hint" data-updated></div>
      <button class="btn small" data-credential="${index}" type="button" aria-label="编辑 ${esc(row.name)}">编辑</button>
      <div class="hint" role="status" data-feedback></div>
    </div>`;
  }).join("");
  platformRows.forEach(renderPlatform);
  filterPlatforms();
}

function filterPlatforms() {
  const filter = $("platformFilter").value;
  let count = 0;
  platformRows.forEach((row, index) => {
    const visible = filter === "all" || (filter === "required" && needsCookie(row))
      || (filter === "configured" && row.cookie_configured) || (filter === "proxy" && row.proxy);
    platformCard(index).hidden = !visible;
    if (visible) count++;
  });
  $("noPlatforms").hidden = count > 0;
}

function platformCard(index) {
  return $("platforms").querySelector(`[data-credential="${index}"]`).closest(".platform-card");
}

function renderPlatform(row, index) {
  const policy = row.cookie_policy;
  const label = !policy.supported
    ? "不支持 Cookie"
    : row.cookie_configured
      ? "Cookie 已配置"
      : policy.required.length
        ? "需要 Cookie"
        : "Cookie 可选";
  const card = platformCard(index);
  const status = card.querySelector(".status");
  status.textContent = label;
  status.classList.toggle("ok", row.cookie_configured);
  status.classList.toggle("required", needsCookie(row));
  card.querySelector("[data-details]").textContent = row.proxy || "默认出口";
  card.querySelector("[data-updated]").textContent = row.updated_at ? `更新于 ${fmt(row.updated_at)}` : "尚未配置";
}

function openCredential(row) {
  credentialEditor = { row, revision: 0 };
  credentialDialog.querySelector(".dialog-status")?.replaceChildren();
  syncCredentialButtons();
  const policy = row.cookie_policy;
  $("platformId").value = row.platform;
  $("credentialTitle").textContent = `${row.name} 设置`;
  $("cookie").value = "";
  $("cookie").disabled = !policy.supported;
  $("proxy").value = "";
  updateProxyHint(row);
  $("removeProxy").checked = false;
  const required = policy.required.length ? `<b>必需字段：</b>${esc(policy.required.join(", "))}<br>` : "";
  const recommended = policy.recommended.length ? `<b>推荐字段：</b>${esc(policy.recommended.join(", "))}<br>` : "";
  $("cookieHint").innerHTML = required + recommended + esc(policy.note);
  credentialDialog.showModal();
}

function updateProxyHint(row) {
  $("proxy").placeholder = row.proxy ? `已配置 ${row.proxy}，留空保留` : "输入代理地址";
}

function setBusy(button, busy) {
  if (busy) {
    button.setAttribute("aria-disabled", "true");
    button.setAttribute("aria-busy", "true");
  } else {
    button.removeAttribute("aria-disabled");
    button.removeAttribute("aria-busy");
  }
}

function syncCredentialButtons() {
  const pending = pendingCredentials.get(credentialEditor.row.platform);
  for (const [id, method, idle, working] of [
    ["saveCredentialBtn", "PUT", "保存", "保存中"],
    ["clearCredentialBtn", "DELETE", "清除配置", "清除中"],
  ]) {
    const button = $(id);
    setBusy(button, pending === method);
    if (pending) button.setAttribute("aria-disabled", "true");
    button.textContent = pending === method ? working : idle;
  }
}

async function changeCredential(method) {
  const editor = credentialEditor;
  const { platform, name } = editor.row;
  const revision = editor.revision;
  if (pendingCredentials.has(platform)) return;
  if (method === "DELETE" && !confirm("清除这个平台的 Cookie 和代理？")) return;
  const cardIndex = platformRows.findIndex(row => row.platform === platform);
  const feedback = platformCard(cardIndex).querySelector("[data-feedback]");
  const options = { method };
  if (method === "PUT") {
    const cookie = $("cookie").disabled ? null : ($("cookie").value || null);
    const proxy = $("removeProxy").checked ? null : ($("proxy").value.trim() || undefined);
    options.body = JSON.stringify({ cookie, proxy });
  }

  pendingCredentials.set(platform, method);
  syncCredentialButtons();
  feedback.textContent = "";
  credentialDialog.querySelector(".dialog-status")?.replaceChildren();
  try {
    const result = await api(`/api/admin/credentials/${platform}`, options);
    const warnings = result?.warnings || [];
    const outcome = (method === "PUT" ? "配置已保存" : "配置已清除") + (warnings.length ? "；" + warnings.join("；") : "");
    if (credentialEditor === editor && credentialDialog.open) {
      if (editor.revision === revision) credentialDialog.close();
      else toast(outcome + "。当前编辑的更改尚未保存。", credentialDialog);
    }
    feedback.textContent = outcome;
    try {
      const rows = await api("/api/admin/credentials");
      const updated = rows.find(row => row.platform === platform);
      if (!updated) throw new Error("平台信息缺失");
      platformRows[cardIndex] = updated;
      renderPlatform(updated, cardIndex);
      filterPlatforms();
      if (platformCard(cardIndex).hidden) toast(`${name} · ${outcome}`, null);
      if (credentialDialog.open && credentialEditor.row.platform === platform) updateProxyHint(updated);
    } catch {
      feedback.textContent = outcome + "。列表刷新失败，请重新加载页面。";
    }
  } catch (error) {
    feedback.textContent = `${name}：${error.message}`;
    if (credentialEditor === editor && credentialDialog.open) toast(error.message, credentialDialog);
  } finally {
    pendingCredentials.delete(platform);
    syncCredentialButtons();
  }
}

function copySecret() {
  const secret = $("newSecret").textContent;
  return copyTextToClipboard(secret, "密钥已复制", secretDialog, () => secretDialog.open && $("newSecret").textContent === secret);
}

/* ---------- events ---------- */

function bindAction(id, pendingLabel, action) {
  const button = $(id);
  const label = button.textContent;
  button.addEventListener("click", async () => {
    if (button.getAttribute("aria-busy") === "true") return;
    setBusy(button, true);
    button.textContent = pendingLabel;
    try {
      await action();
    } catch (error) {
      toast(error.message, null);
    } finally {
      button.textContent = label;
      setBusy(button, false);
    }
  });
}

credentialDialog.addEventListener("input", () => { credentialEditor.revision++; });

$("loginBtn").addEventListener("click", () => login());
$("retryLogin").addEventListener("click", () => login(true));
$("platformFilter").addEventListener("change", filterPlatforms);
$("logoutBtn").addEventListener("click", logout);
bindAction("createKeyBtn", "生成中", createKey);
$("saveCredentialBtn").addEventListener("click", () => changeCredential("PUT"));
$("clearCredentialBtn").addEventListener("click", () => changeCredential("DELETE"));
$("closeCredentialBtn").addEventListener("click", () => credentialDialog.close());
$("copySecretBtn").addEventListener("click", copySecret);
$("closeSecretBtn").addEventListener("click", () => secretDialog.close());

$("token").addEventListener("keydown", (event) => { if (event.key === "Enter") $("loginBtn").click(); });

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
    toast(error.message, null);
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
  if (!chip) return;
  regionRevision++;
  regionsDirty = true;
  chip.setAttribute("aria-pressed", String(chip.classList.toggle("active")));
});

bindAction("saveRegionsBtn", "保存中", async () => {
  const submitted = regionRevision;
  const regions = [...document.querySelectorAll("#ytRegions .chip.active")].map((c) => c.dataset.region);
  await api("/api/admin/showcase/youtube-regions", { method: "PUT", body: JSON.stringify({ regions }) });
  toast("地区已保存，下次刷新生效", null);
  try {
    await api("/api/admin/showcase/refresh", { method: "POST" });
  } finally {
    if (submitted === regionRevision) regionsDirty = false;
    await loadShowcase();
  }
});

bindAction("refreshShowcaseBtn", "刷新中", async () => {
  const result = await api("/api/admin/showcase/refresh", { method: "POST" });
  toast(result.refreshed ? "已刷新" : "榜单正在刷新", null);
  await loadShowcase();
});

/* ---------- boot ---------- */

if (adminToken) login(true);
