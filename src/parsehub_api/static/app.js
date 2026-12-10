import { startAurora } from "/static/aurora.js";
import { tryLiquidGlass } from "/static/glass.js";
import { initTheme } from "/static/theme.js";

initTheme();

const $ = (id) => document.getElementById(id);
const resultBody = $("resultBody");
const keyDialog = $("keyDialog");

let sourceInput = "";
let resultData = null;
let glassInstance = null;
let toastTimer = 0;

/* ---------- background + liquid glass ---------- */

startAurora($("aurora"), [
  "rgba(84, 58, 255, 0.55)",
  "rgba(34, 211, 238, 0.34)",
  "rgba(244, 114, 182, 0.30)",
  "rgba(59, 130, 246, 0.38)",
  "rgba(147, 92, 255, 0.30)",
]);

tryLiquidGlass({
  root: $("root"),
  elements: [$("glassHeader"), $("glassComposer")],
  configs: {
    glassHeader: { cornerRadius: 37, zRadius: 26, blurAmount: 0.32, refraction: 0.55, brightness: -0.07, shadowOpacity: 0.25 },
    glassComposer: { cornerRadius: 28, zRadius: 32, blurAmount: 0.42, refraction: 0.62, saturation: 0.15, brightness: -0.05, shadowOpacity: 0.3 },
  },
}).then((instance) => { glassInstance = instance; });

/* ---------- helpers ---------- */

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function safeUrl(value) {
  if (!/^https?:\/\//.test(value || "")) return "";
  return String(value).replace(/["']/g, (c) => (c === '"' ? "%22" : "%27"));
}

function toast(message) {
  const node = $("toast");
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove("show"), 2600);
}

function size(bytes) {
  if (!bytes) return "";
  const units = ["B", "KB", "MB", "GB"];
  let index = 0;
  let value = bytes;
  while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
  return value.toFixed(index ? 1 : 0) + units[index];
}

function slug(value) {
  return String(value || "").replace(/[\\/:*?"<>|]/g, "_").slice(0, 60) || "parsehub";
}

function kindName(kind) {
  return { video: "视频", image: "图片", animation: "动图", live_photo: "Live Photo", unknown: "媒体" }[kind] || "媒体";
}

/* ---------- API key handling ---------- */

function getKey() {
  return sessionStorage.getItem("parsehub_key") || localStorage.getItem("parsehub_key") || "";
}

function openKeyDialog() {
  $("apiKey").value = getKey();
  $("remember").checked = Boolean(localStorage.getItem("parsehub_key"));
  keyDialog.showModal();
}

function saveKey() {
  const key = $("apiKey").value.trim();
  if (!key) { toast("请输入 API Key"); return; }
  sessionStorage.removeItem("parsehub_key");
  localStorage.removeItem("parsehub_key");
  ($("remember").checked ? localStorage : sessionStorage).setItem("parsehub_key", key);
  keyDialog.close();
  toast("API Key 已保存");
  if (new URLSearchParams(location.search).get("autoparse") === "1" && $("input").value.trim()) parseLink();
}

/* ---------- API client ---------- */

async function request(path, options = {}) {
  const key = getKey();
  if (!key) { openKeyDialog(); throw new Error("请先设置 API Key"); }
  options.headers = { ...(options.headers || {}), Authorization: `Bearer ${key}` };
  if (options.body) options.headers["Content-Type"] = "application/json";
  const response = await fetch(path, options);
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    const payload = await response.json();
    if (!payload.ok) {
      const error = new Error(payload.error.message);
      error.status = response.status;
      error.retryAfter = payload.error.details?.retry_after;
      throw error;
    }
    return payload.data;
  }
  if (!response.ok) throw new Error(`请求失败：HTTP ${response.status}`);
  return response;
}

/* ---------- parse & render ---------- */

async function parseLink() {
  const text = $("input").value.trim();
  if (!text) { toast("请粘贴链接或分享文案"); return; }
  const button = $("parseBtn");
  button.disabled = true;
  button.innerHTML = '<span class="loader"></span>解析中';
  $("result").hidden = false;
  resultBody.innerHTML = '<div class="skeleton"></div><div style="height:14px"></div><div class="skeleton" style="height:220px"></div>';
  try {
    resultData = await request("/api/v1/resolve", {
      method: "POST",
      body: JSON.stringify({ input: text, delivery: "auto", include_content: true }),
    });
    sourceInput = text;
    renderResult(resultData);
  } catch (error) {
    resultBody.innerHTML = `<div class="error-box">${esc(error.message)}</div>`;
  } finally {
    button.disabled = false;
    button.innerHTML = "<span>开始解析</span>";
  }
  glassInstance?.markChanged?.();
}

function mediaCard(media, index) {
  const dimensions = media.width && media.height ? `${media.width} × ${media.height}` : "";
  let preview;
  if (media.kind === "video") {
    const source = media.qualities?.[0]?.url || media.url;
    preview = `<video data-video="${index}" src="${safeUrl(source)}" controls playsinline preload="metadata" poster="${safeUrl(media.thumbnail_url || "")}"></video>`;
  } else if (media.kind === "image" || media.kind === "live_photo" || media.kind === "animation") {
    preview = `<img src="${safeUrl(media.url)}" loading="lazy" alt="媒体预览">`;
  } else {
    preview = `<a href="${safeUrl(media.url)}" target="_blank" rel="noopener">打开媒体</a>`;
  }
  const options = media.kind === "video"
    ? (media.qualities || []).map((quality, n) =>
        `<option value="${n}">${esc(quality.label)}${quality.filesize ? " · " + size(quality.filesize) : ""}</option>`
      ).join("")
    : "";
  return `<article class="media-card glass-card">
    <div class="preview">${preview}</div>
    <div class="meta">
      <div class="meta-left">
        <input class="check media-check" type="checkbox" checked data-index="${index}" aria-label="选择此媒体">
        <div>
          <div class="kind">${kindName(media.kind)} ${index + 1}</div>
          <div class="dimensions">${dimensions}</div>
        </div>
      </div>
      ${options ? `<select data-quality="${index}" aria-label="选择画质">${options}</select>` : ""}
    </div>
  </article>`;
}

function renderResult(data) {
  const post = data.post;
  const items = data.media || [];
  let html = `<article class="post-card glass-panel">
    <div>
      <div class="platform-tag">${esc(data.platform.name)} · ${esc(post.type)}</div>
      <h3>${esc(post.title || "未命名内容")}</h3>
      <div class="post-content">${esc(post.content || "暂无文字内容")}</div>
    </div>
    <div class="post-tools">
      <button class="btn small" data-action="copy" type="button">复制文字</button>
      <a class="btn small" href="${safeUrl(post.canonical_url)}" target="_blank" rel="noopener">打开原页</a>
    </div>
  </article>
  <div class="media-head">
    <h3>媒体预览</h3>
    <span class="hint">${items.length} 个项目</span>
  </div>`;

  if (!items.length) {
    html += '<div class="empty glass-card">这个内容没有可下载媒体，可以复制上方文字。</div>';
  } else {
    html += `<div class="media-grid">${items.map((media, index) => mediaCard(media, index)).join("")}</div>
    <div class="download-bar glass-panel">
      <div><b id="selectedCount">${items.length}</b> 项已选择</div>
      <div class="group">
        <button class="btn small" data-action="toggle-all" type="button">全选 / 取消</button>
        <button class="btn small" data-action="download-selected" type="button">下载所选</button>
        <button class="btn primary small" data-action="download-zip" type="button">打包下载</button>
      </div>
    </div>`;
  }
  resultBody.innerHTML = html;
  updateSelected();
  $("result").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/* ---------- selection & downloads ---------- */

function selectedIndexes() {
  return [...resultBody.querySelectorAll(".media-check:checked")].map((box) => Number(box.dataset.index));
}

function updateSelected() {
  const counter = $("selectedCount");
  if (counter) counter.textContent = selectedIndexes().length;
}

function toggleAll() {
  const boxes = [...resultBody.querySelectorAll(".media-check")];
  const all = boxes.every((box) => box.checked);
  boxes.forEach((box) => { box.checked = !all; });
  updateSelected();
}

function changeQuality(index, value) {
  const media = resultData.media[index];
  const quality = media.qualities?.[Number(value)];
  if (!quality) return;
  const video = resultBody.querySelector(`[data-video="${index}"]`);
  if (!video) return;
  video.pause();
  video.src = quality.url;
  video.load();
}

function chosenUrl(index) {
  const media = resultData.media[index];
  if (media.kind !== "video") return media.url;
  const select = resultBody.querySelector(`[data-quality="${index}"]`);
  return media.qualities?.[Number(select?.value || 0)]?.url || media.url;
}

async function downloadSelected() {
  const indexes = selectedIndexes();
  if (!indexes.length) { toast("请先选择媒体"); return; }
  for (const [n, index] of indexes.entries()) {
    const media = resultData.media[index];
    const select = resultBody.querySelector(`[data-quality="${index}"]`);
    const extension = media.qualities?.[Number(select?.value || 0)]?.extension || media.extension || "bin";
    const base = `${slug(resultData.post.title)}_${index + 1}`;
    const files = [[chosenUrl(index), `${base}.${extension}`]];
    if (media.paired_video_url) files.push([media.paired_video_url, `${base}_live.${media.paired_video_extension || "mp4"}`]);
    for (const [url, name] of files) {
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = name;
      anchor.click();
    }
    if (n < indexes.length - 1) await new Promise((resolve) => setTimeout(resolve, 450));
  }
  toast("已发起下载；浏览器可能询问是否允许多个文件");
}

let zipTracking;
const jobStorage = "parsehub_zip_job";

function jobStatus(message, action) {
  $("jobPanel").hidden = false;
  $("jobMessage").textContent = message;
  $("resumeJob").hidden = !action;
  if (action) $("resumeJob").textContent = action;
}

function waitForZip(ms, signal) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    const cancel = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, ms);
    signal.addEventListener("abort", cancel, { once: true });
  });
}

async function zipRequest(path, method, signal) {
  for (;;) {
    try {
      const data = await request(path, { method, signal });
      signal.throwIfAborted();
      return data;
    } catch (error) {
      if (error.status !== 429) throw error;
      await waitForZip(1000 * (error.retryAfter || 5), signal);
    }
  }
}

async function pollZip(id, signal) {
  const path = `/api/v1/jobs/${id}`;
  let delay = 1000;
  for (;;) {
    const state = await zipRequest(path, "GET", signal);
    if (state.status === "succeeded") {
      const ticket = await zipRequest(`${path}/download-ticket`, "POST", signal);
      signal.throwIfAborted();
      const anchor = document.createElement("a");
      anchor.href = ticket.url;
      anchor.download = "";
      anchor.click();
      sessionStorage.removeItem(jobStorage);
      jobStatus("ZIP 已交给浏览器下载。", null);
      return;
    }
    if (["failed", "cancelled", "expired"].includes(state.status)) {
      sessionStorage.removeItem(jobStorage);
      throw new Error(state.error || "打包任务已结束，请重新创建。");
    }
    jobStatus(state.status === "queued" ? "等待打包…" : `打包中 ${state.completed_files}/${state.total_files}`, null);
    await waitForZip(delay, signal);
    delay = Math.min(10000, Math.round(delay * 1.5));
  }
}

async function trackZip(button, id, input) {
  zipTracking?.abort();
  const controller = new AbortController();
  const { signal } = controller;
  zipTracking = controller;
  button.disabled = true;
  jobStatus(id ? "正在查询打包任务…" : "正在创建打包任务…", null);
  try {
    if (!id) {
      const job = await request("/api/v1/jobs", { method: "POST", body: JSON.stringify({ input }), signal });
      signal.throwIfAborted();
      id = job.id;
      sessionStorage.setItem(jobStorage, id);
    }
    await pollZip(id, signal);
  } catch (error) {
    if (signal.aborted) return;
    if (id && error.status === 404) sessionStorage.removeItem(jobStorage);
    jobStatus(error.message, sessionStorage.getItem(jobStorage) ? "继续下载" : null);
  } finally {
    if (zipTracking === controller) zipTracking = null;
    button.disabled = false;
  }
}

function createZip(button) {
  if (sourceInput) return trackZip(button, null, sourceInput);
}

$("resumeJob").addEventListener("click", () => {
  const id = sessionStorage.getItem(jobStorage);
  if (id) trackZip($("resumeJob"), id);
});
if (sessionStorage.getItem(jobStorage)) jobStatus("有一个等待下载的打包任务。", "继续下载");

function copyText() {
  navigator.clipboard.writeText(resultData?.post?.content || resultData?.post?.title || "");
  toast("文字已复制");
}

/* ---------- events ---------- */

$("keyBtn").addEventListener("click", openKeyDialog);
$("saveKeyBtn").addEventListener("click", saveKey);
$("cancelKeyBtn").addEventListener("click", () => keyDialog.close());
$("parseBtn").addEventListener("click", parseLink);

$("input").addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") parseLink();
});

resultBody.addEventListener("click", (event) => {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const action = button.dataset.action;
  if (action === "copy") copyText();
  else if (action === "toggle-all") toggleAll();
  else if (action === "download-selected") downloadSelected();
  else if (action === "download-zip") createZip(button);
});

resultBody.addEventListener("change", (event) => {
  if (event.target.classList.contains("media-check")) updateSelected();
  if (event.target.dataset.quality !== undefined) changeQuality(Number(event.target.dataset.quality), event.target.value);
});

/* ---------- boot ---------- */

const query = new URLSearchParams(location.search);
const shared = query.get("input");
if (shared) $("input").value = shared;
if (!getKey()) setTimeout(openKeyDialog, 400);
else if (shared && query.get("autoparse") === "1") setTimeout(parseLink, 250);
