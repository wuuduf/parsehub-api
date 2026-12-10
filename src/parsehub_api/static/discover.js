import { initTheme } from "/static/theme.js";
import { toast } from "/static/feedback.js";

initTheme();

const $ = (id) => document.getElementById(id);

const PLATFORM_STYLE = {
  bilibili: { color: "#fb7299", glyph: "B" },
  youtube: { color: "#ff0000", glyph: "YT" },
  zhihu: { color: "#0084ff", glyph: "知" },
  weibo: { color: "#e6162d", glyph: "微" },
  douyin: { color: "#fe2c55", glyph: "抖" },
  twitter: { color: "#1d9bf0", glyph: "X" },
};

const platformViews = new Map();
let active = "all";
let ytRegions = [];
let ytSelected = null;
let regionRequest;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function urlAttribute(value) {
  return /^https?:\/\//.test(value || "") ? esc(value) : "#";
}

function platGlyph(platform) {
  const glyph = PLATFORM_STYLE[platform]?.glyph || "↗";
  return `<span class="plat-glyph" aria-hidden="true">${esc(glyph)}</span>`;
}

function avatarCover(url, platform) {
  return `<img class="face" src="${urlAttribute(url)}" loading="lazy" alt="" data-plat="${esc(platform)}">`;
}

function coverHtml(item) {
  if (item.cover) {
    return `<img src="${urlAttribute(item.cover)}" loading="lazy" alt="" data-avatar="${esc(item.avatar || "")}" data-plat="${esc(item.platform)}">`;
  }
  return item.avatar ? avatarCover(item.avatar, item.platform) : platGlyph(item.platform);
}

function card(item) {
  const lead = item.rank === 1;
  return `<article class="rank-card${lead ? " lead" : ""}">
    <div data-rank="${esc(String(item.rank).padStart(2, "0"))}" aria-hidden="true" class="rank-cover${item.cover ? "" : item.avatar ? " avatar" : " icon"}">${coverHtml(item)}</div>
    <span class="rank-num" aria-label="第 ${esc(item.rank)} 名">${lead ? "榜首" : esc(String(item.rank).padStart(2, "0"))}</span>
    <div class="rank-body">
      <a class="rank-title" href="${urlAttribute(item.url)}" target="_blank" rel="noopener">${esc(item.title)}</a>
      ${item.author ? `<div class="rank-author">${esc(item.author)}</div>` : ""}
    </div>
  </article>`;
}

function sectionNote(section) {
  return section.items.length ? `${section.items.length} 条` : section.ok ? "暂无内容" : "抓取失败，稍后重试";
}

function gridHtml(section) {
  return section.items.map(it => card({ ...it, platform: section.platform })).join("");
}

function regionOptions() {
  return ytRegions.map(r => `<option value="${esc(r.code)}"${r.code === ytSelected ? " selected" : ""}>${esc(r.label)}</option>`).join("");
}

function createView(section) {
  const chip = document.createElement("button");
  chip.className = "chip";
  chip.dataset.p = section.platform;
  const node = document.createElement("div");
  node.className = "board-section";
  node.dataset.platform = section.platform;
  node.style.setProperty("--platform", PLATFORM_STYLE[section.platform]?.color || "#7865dc");
  node.innerHTML = `<div class="board-head"><h3 tabindex="-1"></h3><span data-note role="status"></span></div>
    <div class="rank-grid"></div>`;
  if (section.platform === "youtube") {
    node.firstElementChild.insertAdjacentHTML("beforeend",
      '<select class="region-select" data-yt-region aria-label="选择地区"></select>');
  }
  return { chip, node };
}

// Insert only new or reordered nodes; unchanged platform controls retain focus.
function placeAfter(previous, node, parent) {
  const before = previous ? previous.nextElementSibling : parent.firstElementChild;
  if (node !== before) parent.insertBefore(node, before);
}

function applySnapshot(data) {
  const board = $("board");
  const filters = $("filters");
  const focused = document.activeElement || document.body;
  const focusedPlatform = focused.closest("[data-platform]")?.dataset.platform;
  const focusedUrl = focused.closest(".rank-title")?.href;
  const sections = data.sections || [];
  ytRegions = data.youtube_regions || [];
  ytSelected = data.youtube_selected || null;
  let lastChip = filters.querySelector('[data-p="all"]');
  if (!lastChip) {
    filters.innerHTML = '<button class="chip" data-p="all">全部</button>';
    lastChip = filters.firstElementChild;
  }
  board.querySelector(".board-empty")?.remove();
  for (const [platform, view] of platformViews) {
    if (sections.some(section => section.platform === platform)) continue;
    view.node.remove();
    view.chip.remove();
    platformViews.delete(platform);
  }
  let lastSection = null;
  for (const section of sections) {
    const view = platformViews.get(section.platform) || createView(section);
    const { node, chip } = view;
    platformViews.set(section.platform, view);
    placeAfter(lastSection, node, board);
    placeAfter(lastChip, chip, filters);
    lastSection = node;
    lastChip = chip;
    if (chip.textContent !== section.label) {
      chip.textContent = section.label;
      node.querySelector("h3").textContent = section.label;
    }
    const note = node.querySelector("[data-note]");
    note.className = section.ok ? "count" : "stale";
    const summary = sectionNote(section);
    view.summary = summary;
    if (note.textContent !== summary) note.textContent = summary;
    const picker = node.querySelector("[data-yt-region]");
    if (picker) {
      picker.innerHTML = regionOptions();
      picker.hidden = ytRegions.length < 2;
    }
    // Media URLs can be reissued even when the ranking itself has not changed.
    const markup = gridHtml(section);
    if (view.markup !== markup) {
      node.querySelector(".rank-grid").innerHTML = markup;
      view.markup = markup;
    }
  }
  if (!sections.length) board.innerHTML = '<div class="board-empty glass-card"><span>暂无榜单数据，请稍后刷新。</span><a class="btn" href="/parse">去解析链接</a></div>';
  selectPlatform(platformViews.has(active) ? active : "all");
  if (focused !== document.activeElement || !focused.isConnected || focused.hidden) {
    const owner = platformViews.get(focusedPlatform)?.node;
    const matching = focusedUrl && owner && [...owner.querySelectorAll(".rank-title")].find(a => a.href === focusedUrl);
    const fallback = owner?.querySelector("[data-yt-region]:not([hidden])") || owner?.querySelector("h3");
    const original = focused.isConnected && !focused.closest("[hidden]") ? focused : null;
    (original || matching || fallback || filters.querySelector('[aria-pressed="true"]')).focus({ preventScroll: true });
  }
}

function selectPlatform(platform) {
  active = platform;
  for (const chip of $("filters").querySelectorAll("[data-p]")) {
    const selected = chip.dataset.p === active;
    chip.classList.toggle("active", selected);
    chip.setAttribute("aria-pressed", String(selected));
  }
  for (const section of $("board").querySelectorAll("[data-platform]")) {
    section.hidden = active !== "all" && section.dataset.platform !== active;
  }
}

$("filters").addEventListener("click", (event) => {
  const chip = event.target.closest("[data-p]");
  if (chip && chip.dataset.p !== active) selectPlatform(chip.dataset.p);
});

// avatar fallback when a post cover 404s
$("board").addEventListener("error", (event) => {
  const img = event.target;
  if (img.tagName !== "IMG") return;
  const cover = img.closest(".rank-cover");
  if (!cover) return;
  const avatar = img.dataset.avatar;
  cover.className = "rank-cover " + (avatar ? "avatar" : "icon");
  cover.innerHTML = avatar ? avatarCover(avatar, img.dataset.plat) : platGlyph(img.dataset.plat);
}, true);

$("board").addEventListener("change", (event) => {
  const select = event.target.closest("[data-yt-region]");
  if (select) changeRegion(select);
});

async function fetchBoard(region, signal) {
  const url = region ? `/api/v1/showcase?yt_region=${encodeURIComponent(region)}` : "/api/v1/showcase";
  const response = await fetch(url, { signal });
  const payload = await response.json();
  if (!payload.ok) throw new Error(payload.error?.message || "加载失败");
  return payload.data;
}

async function changeRegion(select) {
  regionRequest?.abort();
  const controller = new AbortController();
  regionRequest = controller;
  const section = select.closest("[data-platform]");
  const grid = section.querySelector(".rank-grid");
  const note = section.querySelector("[data-note]");
  const previousNote = platformViews.get("youtube").summary;
  note.textContent = "正在切换地区…";
  grid.setAttribute("aria-busy", "true");
  try {
    const data = await fetchBoard(select.value, controller.signal);
    if (controller.signal.aborted) return;
    applySnapshot(data);
  } catch (error) {
    if (controller.signal.aborted) return;
    select.value = ytSelected;
    note.textContent = previousNote;
    toast(`地区切换失败：${error.message}`, null);
  } finally {
    if (regionRequest === controller) {
      regionRequest = null;
      grid.removeAttribute("aria-busy");
    }
  }
}

async function load() {
  const board = $("board");
  board.setAttribute("aria-busy", "true");
  try {
    const data = await fetchBoard();
    applySnapshot(data);
  } catch (error) {
    board.innerHTML = `<div class="board-empty glass-card" role="alert">加载失败：${esc(error.message)}</div>`;
  } finally {
    board.removeAttribute("aria-busy");
  }
}

load();
