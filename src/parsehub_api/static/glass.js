// The optional desktop refraction samples a live canvas. CSS handles the default surface.
export async function enableGlass() {
  const eligible = matchMedia("(min-width: 760px) and (prefers-reduced-motion: no-preference)");
  if (!eligible.matches) return;

  const root = document.getElementById("root");
  const panels = [...root.querySelectorAll(":scope > .glass-panel")];
  const probe = document.createElement("canvas");
  const gl = probe.getContext("webgl2") || probe.getContext("webgl");
  if (!gl) return;
  gl.getExtension("WEBGL_lose_context")?.loseContext();

  const [{ LiquidGlass }, { startAurora }] = await Promise.all([
    import("/static/liquidglass.js"), import("/static/aurora.js"),
  ]);
  if (!eligible.matches) return;
  const canvas = document.createElement("canvas");
  canvas.id = "aurora";
  canvas.setAttribute("aria-hidden", "true");
  root.prepend(canvas);
  const stopAurora = startAurora(canvas, ["#6351c0", "#257f98", "#ab689c", "#475999"]);
  for (const panel of panels) {
    const header = panel.id === "glassHeader";
    panel.dataset.config = JSON.stringify({
      cornerRadius: header ? 37 : 28, zRadius: header ? 26 : 32, blurAmount: header ? 0.32 : 0.42,
      refraction: 0.6, brightness: -0.05, shadowOpacity: 0.25,
    });
  }
  let instance;
  let stopped = false;
  function stop() {
    stopped = true;
    clearTimeout(timeout);
    eligible.removeEventListener("change", stop);
    stopAurora();
    instance?.destroy();
    canvas.remove();
    panels.forEach(panel => panel.classList.remove("lg-active"));
  }
  const timeout = setTimeout(stop, 10000);
  eligible.addEventListener("change", stop);
  try {
    instance = await LiquidGlass.init({ root, glassElements: panels });
    if (stopped) { instance.destroy(); return; }
    clearTimeout(timeout);
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    if (!stopped) panels.forEach(panel => panel.classList.add("lg-active"));
  } catch (error) {
    stop();
    console.warn("LiquidGlass unavailable:", error);
  }
}
