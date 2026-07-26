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

function icon(theme) {
  return theme === "light" ? "☀️" : "🌙";
}

export function initTheme(buttonId = "themeBtn") {
  apply(current());
  const button = document.getElementById(buttonId);
  if (!button) return;
  const sync = () => {
    const theme = document.documentElement.dataset.theme;
    button.textContent = icon(theme);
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
