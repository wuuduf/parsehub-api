import { startAurora } from "/static/aurora.js";
import { tryLiquidGlass } from "/static/glass.js";
import { initTheme } from "/static/theme.js";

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

startAurora($("aurora"), [
  "rgba(84, 58, 255, 0.55)",
  "rgba(34, 211, 238, 0.34)",
  "rgba(244, 114, 182, 0.30)",
  "rgba(59, 130, 246, 0.38)",
  "rgba(147, 92, 255, 0.30)",
]);

tryLiquidGlass({
  root: $("root"),
  elements: [$("glassHeader")],
  configs: {
    glassHeader: { cornerRadius: 37, zRadius: 26, blurAmount: 0.32, refraction: 0.55, brightness: -0.07, shadowOpacity: 0.25 },
  },
});

let sections = [];
let active = "all";
let ytRegions = [];
let ytSelected = null;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function safeUrl(value) {
  return /^https?:\/\//.test(value || "") ? value : "#";
}

function platGlyph(platform) {
  const s = PLATFORM_STYLE[platform] || { color: "#7c5cff", glyph: "?" };
  return `<div class="plat-glyph" style="background:${s.color}">${esc(s.glyph)}</div>`;
}

function coverHtml(item) {
  const s = PLATFORM_STYLE[item.platform] || { color: "#7c5cff" };
  // Fallback chain: post cover → author avatar → platform icon.
  if (item.cover) {
    return `<img src="${safeUrl(item.cover)}" loading="lazy" alt="" data-avatar="${item.avatar ? safeUrl(item.avatar) : ""}" data-plat="${item.platform}">`;
  }
  if (item.avatar) {
    return `<img class="bg" src="${safeUrl(item.avatar)}" alt="" aria-hidden="true"><img class="face" src="${safeUrl(item.avatar)}" loading="lazy" alt="">`;
  }
  return platGlyph(item.platform);
}

function coverClass(item) {
  if (item.cover) return "rank-cover";
  if (item.avatar) return "rank-cover avatar";
  return "rank-cover icon";
}

function authorHtml(item) {
  const s = PLATFORM_STYLE[item.platform] || { color: "#7c5cff", glyph: "?" };
  const name = item.author ? esc(item.author) : "";
  const badge = item.avatar
    ? `<img src="${safeUrl(item.avatar)}" alt="" loading="lazy">`
    : `<span class="dot" style="background:${s.color}">${esc(s.glyph)}</span>`;
  if (!name && !item.author) return "";
  return `<div class="rank-author">${badge}<span>${name || item.label}</span></div>`;
}

function card(item, label) {
  const s = PLATFORM_STYLE[item.platform] || { color: "#7c5cff" };
  return `<article class="rank-card glass-card">
    <div class="${coverClass(item)}">
      ${coverHtml(item)}
      <span class="rank-badge" style="background:${s.color}">${esc(label)}</span>
      <span class="rank-num">${item.rank}</span>
    </div>
    <div class="rank-body">
      <a class="rank-title" href="${safeUrl(item.url)}" target="_blank" rel="noopener">${esc(item.title)}</a>
      ${authorHtml({ ...item, label })}
    </div>
  </article>`;
}

function render() {
  const board = $("board");
  const visible = sections.filter((s) => active === "all" || s.platform === active);
  if (!visible.length) {
    board.innerHTML = '<div class="board-empty glass-card">暂无榜单数据，请稍后刷新。</div>';
    return;
  }
  board.innerHTML = visible.map((section) => {
    const regionPicker = section.platform === "youtube" && ytRegions.length > 1
      ? `<select class="region-select" data-yt-region aria-label="选择地区">${ytRegions.map((r) => `<option value="${esc(r.code)}" ${r.code === ytSelected ? "selected" : ""}>${esc(r.label)}</option>`).join("")}</select>`
      : "";
    if (!section.items.length) {
      const note = section.ok ? "暂无内容" : "抓取失败，稍后重试";
      return `<div class="board-section"><div class="board-head"><h3>${esc(section.label)}</h3><span class="${section.ok ? "count" : "stale"}">${note}</span>${regionPicker}</div></div>`;
    }
    const grid = section.items.map((it) => card({ ...it, platform: section.platform }, section.label)).join("");
    return `<div class="board-section">
      <div class="board-head"><h3>${esc(section.label)}</h3><span class="count">${section.items.length} 条</span>${regionPicker}</div>
      <div class="rank-grid">${grid}</div>
    </div>`;
  }).join("");
}

function renderFilters() {
  const filters = $("filters");
  const chips = [`<button class="chip ${active === "all" ? "active" : ""}" data-p="all">全部</button>`]
    .concat(sections.map((s) => `<button class="chip ${active === s.platform ? "active" : ""}" data-p="${s.platform}">${esc(s.label)}</button>`));
  filters.innerHTML = chips.join("");
}

$("filters").addEventListener("click", (event) => {
  const chip = event.target.closest("[data-p]");
  if (!chip) return;
  active = chip.dataset.p;
  renderFilters();
  render();
});

// avatar fallback when a post cover 404s
$("board").addEventListener("error", (event) => {
  const img = event.target;
  if (img.tagName !== "IMG" || img.classList.contains("bg") || img.classList.contains("face")) return;
  const avatar = img.dataset.avatar;
  const wrap = img.closest(".rank-cover");
  if (avatar) {
    wrap.className = "rank-cover avatar";
    wrap.innerHTML = `<img class="bg" src="${avatar}" alt="" aria-hidden="true"><img class="face" src="${avatar}" alt="">` + wrap.innerHTML.replace(/<img[^>]*>/, "");
  } else if (wrap) {
    wrap.className = "rank-cover icon";
    wrap.innerHTML = platGlyph(img.dataset.plat) + (wrap.querySelector(".rank-badge")?.outerHTML || "") + (wrap.querySelector(".rank-num")?.outerHTML || "");
  }
}, true);

$("board").addEventListener("change", (event) => {
  const select = event.target.closest("[data-yt-region]");
  if (select) load(select.value);
});

async function load(region) {
  try {
    const url = region ? `/api/v1/showcase?yt_region=${encodeURIComponent(region)}` : "/api/v1/showcase";
    const response = await fetch(url);
    const payload = await response.json();
    if (!payload.ok) throw new Error(payload.error?.message || "加载失败");
    sections = payload.data.sections || [];
    ytRegions = payload.data.youtube_regions || [];
    ytSelected = payload.data.youtube_selected || null;
    renderFilters();
    render();
  } catch (error) {
    $("board").innerHTML = `<div class="board-empty glass-card">加载失败：${esc(error.message)}</div>`;
  }
}

load();
