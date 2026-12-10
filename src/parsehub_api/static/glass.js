// Older cached page modules still import this hook and accept a null CSS fallback.
export async function tryLiquidGlass() { return null; }

export function enableGlass() {
  const eligible = matchMedia("(min-width: 760px) and (prefers-reduced-motion: no-preference)");
  let current;
  function sync() {
    current?.abort();
    if (!eligible.matches) return;
    current = new AbortController();
    mountGlass(current);
  }
  eligible.addEventListener("change", sync);
  sync();
}

async function mountGlass(controller) {
  const { signal } = controller;
  const root = document.getElementById("root");
  const panels = [...root.querySelectorAll(":scope > .glass-panel")];
  if (!panels.length || root.querySelector("#aurora")) return;
  let instance, canvas, stopAurora;
  let frame;
  const timeout = setTimeout(() => controller.abort(), 10000);
  signal.addEventListener("abort", () => {
    clearTimeout(timeout);
    cancelAnimationFrame(frame);
    stopAurora?.();
    instance?.destroy();
    canvas?.remove();
    panels.forEach(panel => panel.classList.remove("lg-active"));
  }, { once: true });
  try {
    const [{ LiquidGlass }, { startAurora }] = await Promise.all([
      import("/static/liquidglass.js"), import("/static/aurora.js"),
    ]);
    // An older cached renderer cannot safely cancel an in-flight initialization.
    if (signal.aborted || !LiquidGlass.prototype.start) return;
    instance = new LiquidGlass({ root, glassElements: panels });
    canvas = document.createElement("canvas");
    canvas.id = "aurora";
    canvas.setAttribute("aria-hidden", "true");
    root.prepend(canvas);
    stopAurora = startAurora(canvas, ["#6351c0", "#257f98", "#ab689c", "#475999"]);
    for (const panel of panels) {
      const header = panel.id === "glassHeader";
      panel.dataset.config = JSON.stringify({
        cornerRadius: header ? 4 : 16, zRadius: header ? 26 : 32, blurAmount: header ? 0.32 : 0.42,
        refraction: 0.6, brightness: -0.05, shadowOpacity: 0.25,
      });
    }
    await instance.start(signal);
    if (signal.aborted) return;
    clearTimeout(timeout);
    frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => {
        panels.forEach(panel => panel.classList.add("lg-active"));
      });
    });
  } catch (error) {
    if (!signal.aborted) {
      controller.abort();
      console.warn("LiquidGlass unavailable:", error);
    }
  }
}
