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
  if (!sections.length) {
    board.innerHTML = '<div class="board-empty glass-card">暂无榜单数据，请稍后刷新。</div>';
    return;
  }
  board.innerHTML = sections.map((section) => {
    const regionPicker = section.platform === "youtube" && ytRegions.length > 1
      ? `<select class="region-select" data-yt-region aria-label="选择地区">${ytRegions.map((r) => `<option value="${esc(r.code)}" ${r.code === ytSelected ? "selected" : ""}>${esc(r.label)}</option>`).join("")}</select>`
      : "";
    if (!section.items.length) {
      const note = section.ok ? "暂无内容" : "抓取失败，稍后重试";
      return `<div class="board-section" data-platform="${esc(section.platform)}"><div class="board-head"><h3>${esc(section.label)}</h3><span class="${section.ok ? "count" : "stale"}">${note}</span>${regionPicker}</div></div>`;
    }
    const grid = section.items.map((it) => card({ ...it, platform: section.platform }, section.label)).join("");
    return `<div class="board-section" data-platform="${esc(section.platform)}">
      <div class="board-head"><h3>${esc(section.label)}</h3><span class="count">${section.items.length} 条</span>${regionPicker}</div>
      <div class="rank-grid">${grid}</div>
    </div>`;
  }).join("");
}

function renderFilters() {
  const filters = $("filters");
  const chips = ['<button class="chip" data-p="all">全部</button>']
    .concat(sections.map((s) => `<button class="chip" data-p="${esc(s.platform)}">${esc(s.label)}</button>`));
  filters.innerHTML = chips.join("");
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
  const board = $("board");
  const select = board.querySelector("[data-yt-region]");
  if (select) select.disabled = true;
  board.setAttribute("aria-busy", "true");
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
    selectPlatform(sections.some(s => s.platform === active) ? active : "all");
    if (select && (document.activeElement === document.body || document.activeElement === select)) {
      board.querySelector("[data-yt-region]")?.focus({ preventScroll: true });
    }
  } catch (error) {
    if (select) {
      select.value = ytSelected;
      toast(`地区切换失败：${error.message}`);
    } else {
      board.innerHTML = `<div class="board-empty glass-card" role="alert">加载失败：${esc(error.message)}</div>`;
    }
  } finally {
    if (select) select.disabled = false;
    board.removeAttribute("aria-busy");
  }
}

load();
