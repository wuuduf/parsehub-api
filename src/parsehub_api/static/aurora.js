/* Calm, dark ambient background rendered on <canvas> so LiquidGlass can sample
 * live frames. Deliberately low-contrast so hero text stays legible: a deep
 * near-black base, a few soft slow-drifting color glows at low opacity, a fine
 * drifting starfield, and an edge vignette. */

const TAU = Math.PI * 2;

export function startAurora(canvas, palette) {
  const ctx = canvas?.getContext("2d", { alpha: false });
  if (!ctx) return () => {};
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let width = 0;
  let height = 0;
  let raf = 0;

  // A handful of soft glows. Low opacity + "screen" blend keeps them from
  // blowing out to white the way additive "lighter" did.
  const blobs = palette.slice(0, 4).map((color, index) => ({
    color,
    baseX: 0.2 + 0.62 * ((index * 0.41 + 0.1) % 1),
    baseY: 0.15 + 0.7 * ((index * 0.67 + 0.2) % 1),
    ampX: 0.1 + 0.06 * ((index * 0.83) % 1),
    ampY: 0.08 + 0.06 * ((index * 0.47 + 0.3) % 1),
    speed: 0.00003 + 0.00002 * ((index * 0.73 + 0.31) % 1),
    phase: index * 1.9,
    radius: 0.42 + 0.12 * ((index * 0.59) % 1),
  }));

  // Soft pastel wash for light mode (drawn with source-over on a near-white base).
  const lightBlobs = [
    "rgba(124,92,255,0.55)",
    "rgba(56,189,248,0.5)",
    "rgba(244,114,182,0.45)",
    "rgba(96,165,250,0.5)",
  ].map((color, index) => ({
    color,
    baseX: 0.2 + 0.62 * ((index * 0.41 + 0.1) % 1),
    baseY: 0.15 + 0.7 * ((index * 0.67 + 0.2) % 1),
    ampX: 0.1 + 0.06 * ((index * 0.83) % 1),
    ampY: 0.08 + 0.06 * ((index * 0.47 + 0.3) % 1),
    speed: 0.00003 + 0.00002 * ((index * 0.73 + 0.31) % 1),
    phase: index * 1.9,
    radius: 0.4 + 0.12 * ((index * 0.59) % 1),
  }));

  const isLight = () => document.documentElement.dataset.theme === "light";

  let stars = [];
  function seedStars() {
    const count = Math.round(Math.min(90, (width * height) / 26000));
    stars = Array.from({ length: count }, () => ({
      x: Math.random(),
      y: Math.random(),
      r: 0.4 + Math.random() * 1.1,
      base: 0.12 + Math.random() * 0.33,
      tw: 0.4 + Math.random() * 1.6,
      phase: Math.random() * TAU,
    }));
  }

  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 1.6);
    width = Math.round(innerWidth * dpr);
    height = Math.round(innerHeight * dpr);
    canvas.width = width;
    canvas.height = height;
    seedStars();
  }

  function drawGlows(time, source, alpha, blend) {
    ctx.globalCompositeOperation = blend;
    const scale = Math.max(width, height);
    for (const blob of source) {
      const t = time * blob.speed + blob.phase;
      const x = (blob.baseX + Math.cos(t) * blob.ampX) * width;
      const y = (blob.baseY + Math.sin(t * 1.2) * blob.ampY) * height;
      const r = blob.radius * scale * (0.95 + 0.05 * Math.sin(t * 0.6));
      const gradient = ctx.createRadialGradient(x, y, 0, x, y, r);
      gradient.addColorStop(0, blob.color);
      gradient.addColorStop(1, "rgba(0,0,0,0)");
      ctx.globalAlpha = alpha;
      ctx.fillStyle = gradient;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, TAU);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }

  function frameLight(time) {
    ctx.globalCompositeOperation = "source-over";
    const base = ctx.createLinearGradient(0, 0, width * 0.5, height);
    base.addColorStop(0, "#eef1fb");
    base.addColorStop(0.55, "#f4f6fc");
    base.addColorStop(1, "#e9edf7");
    ctx.fillStyle = base;
    ctx.fillRect(0, 0, width, height);

    drawGlows(time, lightBlobs, 0.1, "source-over");

    // Very soft edge shading for depth (keeps it airy, not gray).
    ctx.globalCompositeOperation = "source-over";
    const vignette = ctx.createRadialGradient(
      width * 0.5, height * 0.4, Math.min(width, height) * 0.25,
      width * 0.5, height * 0.5, Math.max(width, height) * 0.8,
    );
    vignette.addColorStop(0, "rgba(255,255,255,0)");
    vignette.addColorStop(1, "rgba(120,130,170,0.14)");
    ctx.fillStyle = vignette;
    ctx.fillRect(0, 0, width, height);
  }

  function frameDark(time) {
    ctx.globalCompositeOperation = "source-over";
    const base = ctx.createLinearGradient(0, 0, width * 0.5, height);
    base.addColorStop(0, "#080a16");
    base.addColorStop(0.5, "#05060f");
    base.addColorStop(1, "#03040a");
    ctx.fillStyle = base;
    ctx.fillRect(0, 0, width, height);

    drawGlows(time, blobs, 0.16, "screen");

    // Fine drifting starfield for texture.
    ctx.globalCompositeOperation = "screen";
    for (const star of stars) {
      const twinkle = star.base * (0.55 + 0.45 * Math.sin(time * 0.001 * star.tw + star.phase));
      const drift = ((star.y + time * 0.000004) % 1) * height;
      ctx.globalAlpha = twinkle;
      ctx.fillStyle = "#cdd6ff";
      ctx.beginPath();
      ctx.arc(star.x * width, drift, star.r * (devicePixelRatio || 1) * 0.9, 0, TAU);
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    ctx.globalCompositeOperation = "source-over";
    const vignette = ctx.createRadialGradient(
      width * 0.5, height * 0.42, Math.min(width, height) * 0.2,
      width * 0.5, height * 0.5, Math.max(width, height) * 0.75,
    );
    vignette.addColorStop(0, "rgba(0,0,0,0)");
    vignette.addColorStop(1, "rgba(2,3,8,0.72)");
    ctx.fillStyle = vignette;
    ctx.fillRect(0, 0, width, height);
  }

  function frame(time) {
    if (isLight()) frameLight(time);
    else frameDark(time);
    if (!reduced) raf = requestAnimationFrame(frame);
  }

  resize();
  const onResize = () => { resize(); if (reduced) frame(4000); };
  addEventListener("resize", onResize);
  // Repaint immediately on theme toggle (essential under reduced-motion).
  const onTheme = () => { if (reduced) frame(4000); };
  document.addEventListener("parsehub:themechange", onTheme);
  frame(4000);
  return () => {
    cancelAnimationFrame(raf);
    removeEventListener("resize", onResize);
    document.removeEventListener("parsehub:themechange", onTheme);
  };
}
