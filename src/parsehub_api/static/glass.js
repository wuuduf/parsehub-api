/* Progressive-enhancement bootstrap for the WebGL LiquidGlass effect.
 * Falls back silently to the CSS glass styling in theme.css whenever
 * WebGL is unavailable, the viewport is small, or init takes too long. */

export async function tryLiquidGlass({ root, elements, configs = {} }) {
  const panels = Array.from(elements);
  if (!panels.length) return null;
  if (new URLSearchParams(location.search).get("noglass") === "1") return null;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return null;
  if (innerWidth < 760) return null;

  const probe = document.createElement("canvas");
  if (!probe.getContext("webgl2") && !probe.getContext("webgl")) return null;

  for (const panel of panels) {
    const config = configs[panel.id];
    if (config) panel.dataset.config = JSON.stringify(config);
  }

  // In a hidden tab requestAnimationFrame never fires, so the render
  // loop cannot produce a first frame. Wait for visibility before
  // swapping the CSS glass out for the WebGL surface.
  if (document.visibilityState === "hidden") {
    await new Promise((resolve) => {
      document.addEventListener("visibilitychange", function onChange() {
        if (document.visibilityState === "visible") {
          document.removeEventListener("visibilitychange", onChange);
          resolve();
        }
      });
    });
  }

  try {
    const { LiquidGlass } = await import("/static/liquidglass.js");
    const instance = await Promise.race([
      LiquidGlass.init({ root, glassElements: panels }),
      new Promise((_, reject) => setTimeout(() => reject(new Error("liquidglass init timeout")), 10000)),
    ]);
    // Let the render loop draw a couple of frames before swapping the
    // CSS glass out, so panels never flash transparent.
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    for (const panel of panels) panel.classList.add("lg-active");
    return instance;
  } catch (error) {
    console.warn("LiquidGlass unavailable, using CSS glass fallback:", error);
    return null;
  }
}
