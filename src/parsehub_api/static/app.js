import { toast, copyTextToClipboard } from "/static/feedback.js";
import { initTheme } from "/static/theme.js";
import { esc, fetchData, urlAttribute } from "/static/common.js";
import { createZipTracker, downloadMedia } from "/static/downloads.js";

initTheme();

const $ = (id) => document.getElementById(id);
const resultBody = $("resultBody");
const keyDialog = $("keyDialog");
const zip = createZipTracker(request);

let sourceInput = "";
let resultData = null;
let resumeParseAfterKey = false;
let mediaView = "grid";

/* ---------- helpers ---------- */

function size(bytes) {
  if (!bytes) return "";
  const units = ["B", "KB", "MB", "GB"];
  let index = 0;
  let value = bytes;
  while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
  return value.toFixed(index ? 1 : 0) + units[index];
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
  if (!key) { toast("请输入 API Key", keyDialog); return; }
  sessionStorage.removeItem("parsehub_key");
  localStorage.removeItem("parsehub_key");
  ($("remember").checked ? localStorage : sessionStorage).setItem("parsehub_key", key);
  keyDialog.close();
  toast("API Key 已保存", null);
  if (resumeParseAfterKey) {
    resumeParseAfterKey = false;
    parseLink();
  }
}

/* ---------- API client ---------- */

async function request(path, options = {}) {
  const key = getKey();
  if (!key) { openKeyDialog(); throw new Error("请先设置 API Key"); }
  return fetchData(path, { ...options, headers: { Authorization: `Bearer ${key}` } });
}

/* ---------- parse & render ---------- */

async function parseLink() {
  const button = $("parseBtn");
  if (button.disabled) return;
  const text = $("input").value.trim();
  if (!text) { $("input").focus(); toast("请粘贴链接或分享文案", null); return; }
  if (!getKey()) {
    resumeParseAfterKey = true;
    openKeyDialog();
    return;
  }
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.textContent = "解析中";
  zip.detach();
  headlineObserver.disconnect();
  $("result").hidden = false;
  resultBody.setAttribute("aria-busy", "true");
  resultBody.innerHTML = '<div class="skeleton"></div><div class="skeleton"></div>';
  try {
    resultData = await request("/api/v1/resolve", {
      method: "POST",
      body: JSON.stringify({ input: text, delivery: "auto", include_content: true }),
    });
    sourceInput = text;
    renderResult(resultData);
    document.body.classList.add("resolved");
    window.scrollTo({ top: 0, behavior: "instant" });
  } catch (error) {
    document.body.classList.remove("resolved");
    resultBody.innerHTML = `<div class="error-box" role="alert">${esc(error.message)}</div>`;
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    resultBody.removeAttribute("aria-busy");
    button.textContent = document.body.classList.contains("resolved") ? "重新解析" : "开始解析";
  }
}

function icon(paths) {
  return `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">${paths}</svg>`;
}

function preview(media, index) {
  if (media.kind === "video") {
    const source = media.qualities?.[0]?.url || media.url;
    const poster = urlAttribute(media.thumbnail_url);
    return `<video data-video="${index}" src="${urlAttribute(source)}" controls playsinline preload="metadata"
      ${poster ? `poster="${poster}"` : ""} aria-label="第 ${index + 1} 项视频"></video>`;
  }
  if (["image", "live_photo", "animation"].includes(media.kind)) {
    return `<img src="${urlAttribute(media.url)}" ${index ? 'loading="lazy"' : ""} alt="${kindName(media.kind)}预览">`;
  }
  return `<a href="${urlAttribute(media.url)}" target="_blank" rel="noopener">打开媒体</a>`;
}

function qualitySelect(media, index) {
  if (media.kind !== "video" || !media.qualities?.length) return "";
  const options = media.qualities.map((quality, position) =>
    `<option value="${position}">${esc(quality.label)}${quality.filesize ? " · " + size(quality.filesize) : ""}</option>`
  ).join("");
  return `<select data-quality="${index}" aria-label="第 ${index + 1} 项视频画质">${options}</select>`;
}

function dimensions(media) {
  return media.width && media.height ? `${esc(media.width)} × ${esc(media.height)}` : "";
}

function mediaCard(media, index) {
  return `<article class="media-card glass-card">
    <div class="preview">${preview(media, index)}</div>
    <div class="meta">
      <label class="meta-left">
        <input class="check media-check" type="checkbox" checked data-index="${index}" aria-label="选择第 ${index + 1} 项媒体">
        <span><span class="kind">${kindName(media.kind)} ${index + 1}</span>
          <span class="dimensions">${dimensions(media)}</span></span>
      </label>
      ${qualitySelect(media, index)}
    </div>
  </article>`;
}

const headlineObserver = new ResizeObserver(([entry]) => {
  const info = entry.target;
  const toggle = info.nextElementSibling;
  if (toggle.getAttribute("aria-expanded") === "true") return;
  const title = info.querySelector("h1");
  const author = info.querySelector(".source-line span");
  toggle.hidden = title.scrollHeight <= title.clientHeight && (!author || author.scrollWidth <= author.clientWidth);
});

function headline(post, platform, mediaCount) {
  const type = { unknown: "未知类型", image: "图片", video: "视频", multimedia: "多媒体", richtext: "富文本" }[post.type] || post.type;
  const sources = [post.author, platform.name, mediaCount === 1 ? null : type];
  return `<header class="headline">
    <div id="workInfo">
      <h1>${esc(post.title || "未命名内容")}</h1>
      <div class="source-line">${sources.filter(Boolean).map(text => `<span>${esc(text)}</span>`).join("")}</div>
    </div>
    ${mediaCount ? '<button type="button" data-action="toggle-info" aria-controls="workInfo" aria-expanded="false" hidden>展开作品信息</button>' : ""}
  </header>`;
}

function excerpt(post) {
  const original = urlAttribute(post.canonical_url);
  return `<div class="excerpt">
    ${post.content ? `<div class="post-content">${esc(post.content)}</div>` : ""}
    <div class="post-tools">
      ${post.content || post.title ? `<button class="btn small" data-action="copy" type="button">${icon('<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M15 4H3v12h2"/>')}复制文字</button>` : ""}
      ${original ? `<a class="btn small" href="${original}" target="_blank" rel="noopener">${icon('<path d="M13 4h7v7m0-7L10 14m0-9H4v15h15v-6"/>')}打开原页</a>` : ""}
    </div>
  </div>`;
}

function zipButton() {
  return `<button class="btn" type="button" data-action="download-zip" title="打包整部作品，不受勾选和画质选择影响">${icon('<path d="M3 7h18v13H3zM2 4h20v3H2zM10 11h4"/>')}整部作品 ZIP</button>`;
}

function singleFile(media) {
  const label = media.kind === "image" ? "原图" : kindName(media.kind);
  const symbol = media.kind === "video" ? '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 9 5 3-5 3z"/>'
    : '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="9" cy="9" r="1.5"/><path d="m3 18 5-5 3 3 5-6 5 6"/>';
  return `<div class="file">
    <div class="details">${icon(symbol)}<strong>${label}</strong>
      ${qualitySelect(media, 0) || dimensions(media)}${media.paired_video_url ? " · 含配对视频" : ""}
    </div>
    <div class="download">
      <button class="btn primary" type="button" data-action="download-single">${icon('<path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/>')}下载${media.kind === "live_photo" ? " " : ""}${label}</button>
      ${zipButton()}
    </div>
  </div>`;
}

function collection(items) {
  return `<div class="media-head">
    <h2>媒体 <small>${items.length}</small></h2>
    <div class="view-switch" role="group" aria-label="媒体视图">
      ${[["grid", "网格"], ["list", "列表"]].map(([view, label]) =>
        `<button type="button" data-view="${view}" aria-pressed="${mediaView === view}">${label}</button>`).join("")}
    </div>
  </div>
  <div class="media-grid" data-layout="${mediaView}">${items.map(mediaCard).join("")}</div>
  <div class="download-bar glass-panel">
    <button class="btn small" data-action="toggle-all" type="button">取消全选</button>
    <div class="group">
      <button class="btn primary" data-action="download-selected" type="button" aria-live="polite">下载所选</button>
      ${zipButton()}
    </div>
  </div>`;
}

function renderResult({ post, platform, media = [] }) {
  const single = media.length === 1;
  const text = headline(post, platform, media.length) + excerpt(post);
  if (single) {
    resultBody.innerHTML = `<article class="single-work">
      <div class="art">${preview(media[0], 0)}</div>${text}${singleFile(media[0])}
    </article>`;
  } else {
    resultBody.innerHTML = `<article class="post-card glass-panel">${text}</article>${media.length ? collection(media) : ""}`;
    if (media.length) updateSelected();
  }
  if (media.length) headlineObserver.observe($("workInfo"));
}

/* ---------- selection & downloads ---------- */

function selectedIndexes() {
  return [...resultBody.querySelectorAll(".media-check:checked")].map((box) => Number(box.dataset.index));
}

function updateSelected() {
  const count = selectedIndexes().length;
  const button = resultBody.querySelector("[data-action=download-selected]");
  button.textContent = `下载所选（${count}）`;
  button.disabled = !count;
  resultBody.querySelector("[data-action=toggle-all]").textContent = count === resultData.media.length ? "取消全选" : "全选";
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

function downloadSelected(indexes) {
  const selections = indexes.map(index => {
    const select = resultBody.querySelector(`[data-quality="${index}"]`);
    return { index, qualityIndex: Number(select?.value || 0) };
  });
  if (selections.length) downloadMedia(resultData, selections);
}

function copyText() {
  return copyTextToClipboard(resultData?.post?.content || resultData?.post?.title || "", "文字已复制", null);
}

/* ---------- events ---------- */

$("keyBtn").addEventListener("click", openKeyDialog);
$("keyForm").noValidate = true;
$("keyForm").addEventListener("submit", event => {
  event.preventDefault();
  saveKey();
});
keyDialog.addEventListener("cancel", () => { resumeParseAfterKey = false; });
$("cancelKeyBtn").addEventListener("click", () => {
  resumeParseAfterKey = false;
  keyDialog.close();
});
$("parseBtn").addEventListener("click", parseLink);

$("input").addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") parseLink();
});

resultBody.addEventListener("click", (event) => {
  const view = event.target.closest("[data-view]");
  if (view) {
    mediaView = view.dataset.view;
    resultBody.querySelector(".media-grid").dataset.layout = mediaView;
    for (const option of resultBody.querySelectorAll("[data-view]")) {
      option.setAttribute("aria-pressed", String(option === view));
    }
    return;
  }
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const action = button.dataset.action;
  if (action === "toggle-info") {
    const expand = button.getAttribute("aria-expanded") === "false";
    button.setAttribute("aria-expanded", String(expand));
    button.textContent = expand ? "收起作品信息" : "展开作品信息";
  } else if (action === "copy") copyText();
  else if (action === "toggle-all") toggleAll();
  else if (action === "download-selected") downloadSelected(selectedIndexes());
  else if (action === "download-single") downloadSelected([0]);
  else if (action === "download-zip") zip.create(button, sourceInput);
});

resultBody.addEventListener("change", (event) => {
  if (event.target.classList.contains("media-check")) updateSelected();
  if (event.target.dataset.quality !== undefined) changeQuality(Number(event.target.dataset.quality), event.target.value);
});

/* ---------- boot ---------- */

const query = new URLSearchParams(location.search);
const shared = query.get("input");
if (shared) $("input").value = shared;
if (shared && query.get("autoparse") === "1") parseLink();
