/* Day/night theme: persists to localStorage, defaults to the OS preference,
 * and wires a toggle button. Dispatches a "parsehub:themechange" event so the
 * canvas background can repaint immediately (needed under reduced-motion, where
 * the render loop isn't running). */

const KEY = "parsehub_theme";

function current() {
  const saved = localStorage.getItem(KEY);
  if (saved === "light" || saved === "dark") return saved;
  return matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function apply(theme) {
  document.documentElement.dataset.theme = theme;
  document.dispatchEvent(new CustomEvent("parsehub:themechange", { detail: { theme } }));
}

const SUN =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/>' +
  '<path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
const MOON =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';

function icon(theme) {
  return theme === "light" ? SUN : MOON;
}

export function initTheme(buttonId = "themeBtn") {
  apply(current());
  const syncVisibility = () => document.documentElement.toggleAttribute("data-paused", document.hidden);
  syncVisibility();
  document.addEventListener("visibilitychange", syncVisibility);
  const params = new URLSearchParams(location.search);
  if (params.get("glass") === "1" && params.get("noglass") !== "1") {
    import("/static/glass.js").then(({ enableGlass }) => enableGlass()).catch(console.warn);
  }
  const button = document.getElementById(buttonId);
  if (!button) return;
  const sync = () => {
    const theme = document.documentElement.dataset.theme;
    button.innerHTML = icon(theme);
    button.setAttribute("aria-label", theme === "light" ? "切换到夜间模式" : "切换到白天模式");
  };
  sync();
  button.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    localStorage.setItem(KEY, next);
    apply(next);
    sync();
  });
}

export function isLight() {
  return document.documentElement.dataset.theme === "light";
}
