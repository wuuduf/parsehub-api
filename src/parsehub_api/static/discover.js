import { initTheme } from "/static/theme.js";
import { toast } from "/static/feedback.js";
import { esc, fetchData, urlAttribute } from "/static/common.js";

initTheme();

const $ = (id) => document.getElementById(id);

const PLATFORMS = {
  bilibili: { color: "#fb7299", glyph: "B", work: /^https:\/\/www\.bilibili\.com\/video\/BV[a-zA-Z0-9]+(?:[/?#]|$)/ },
  youtube: { color: "#ff0000", glyph: "YT", work: /^https:\/\/www\.youtube\.com\/watch\?v=[\w-]+(?:[&#]|$)/ },
  zhihu: { color: "#0084ff", glyph: "知", work: /^https:\/\/www\.zhihu\.com\/question\/\d+(?:[/?#]|$)/ },
  weibo: { color: "#e6162d", glyph: "微" },
  douyin: { color: "#fe2c55", glyph: "抖" },
  twitter: { color: "#1d9bf0", glyph: "X" },
};

const platformViews = new Map();
let active = "all";
let ytRegions = [];
let ytSelected = null;
let regionRequest;

function platGlyph(platform) {
  const glyph = PLATFORMS[platform]?.glyph || "↗";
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
  const lead = item.rank === 1 && item.cover;
  const parse = PLATFORMS[item.platform]?.work?.test(item.url);
  const rank = esc(String(item.rank).padStart(2, "0"));
  return `<article class="rank-card${lead ? " lead" : ""}">
    <div aria-hidden="true" class="rank-cover${item.cover ? "" : item.avatar ? " avatar" : " icon"}">${coverHtml(item)}</div>
    <span class="rank-num" aria-label="第 ${esc(item.rank)} 名">${lead ? "榜首" : rank}</span>
    <div class="rank-body">
      <a class="rank-title" href="${urlAttribute(item.url)}" target="_blank" rel="noopener">${esc(item.title)}</a>
      ${item.author || parse ? `<div class="rank-meta">
        ${item.author ? `<span class="rank-author">${esc(item.author)}</span>` : ""}
        ${parse ? `<a class="rank-parse" href="/parse?input=${encodeURIComponent(item.url)}" aria-label="去解析 ${esc(item.title)}">去解析</a>` : ""}
      </div>` : ""}
    </div>
  </article>`;
}

function sectionNote(section) {
  if (!section.items.length) return section.ok ? "暂无内容" : "抓取失败，稍后重试";
  if (section.ok) return `${section.items.length} 条`;
  if (!section.fetched_at) return "更新失败，正在显示缓存榜单";
  const minutes = Math.max(0, Math.floor((Date.now() / 1000 - section.fetched_at) / 60));
  const age = minutes >= 1440 ? `${Math.floor(minutes / 1440)} 天前`
    : minutes >= 60 ? `${Math.floor(minutes / 60)} 小时前` : minutes ? `${minutes} 分钟前` : "刚刚";
  return `更新失败，正在显示 ${age}的榜单`;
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
  node.style.setProperty("--platform", PLATFORMS[section.platform]?.color || "#7865dc");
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
  const focusedUrl = focused.closest(".rank-card a")?.href;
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
    const matching = focusedUrl && owner && [...owner.querySelectorAll(".rank-card a")].find(link => link.href === focusedUrl);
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
  const lead = cover.closest(".lead");
  if (lead) {
    lead.classList.remove("lead");
    lead.querySelector(".rank-num").textContent = "01";
  }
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
  return fetchData(url, { signal });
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
  const retrying = board.contains(document.activeElement);
  board.setAttribute("aria-busy", "true");
  board.innerHTML = '<div class="board-empty" role="status">正在加载热榜…</div>';
  try {
    const data = await fetchBoard();
    applySnapshot(data);
    if (retrying && document.activeElement === document.body) $("filters").querySelector(".active").focus();
  } catch (error) {
    board.innerHTML = `<div class="board-empty glass-card" role="alert">加载失败：${esc(error.message)}
      <button type="button" class="btn">重试</button></div>`;
    const retry = board.querySelector("button");
    retry.addEventListener("click", load);
    if (retrying && document.activeElement === document.body) retry.focus();
  } finally {
    board.removeAttribute("aria-busy");
  }
}

load();
