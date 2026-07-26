/* Animated aurora background rendered on <canvas> so LiquidGlass can
 * sample live frames through its fast drawImage path. */

const TAU = Math.PI * 2;

export function startAurora(canvas, palette) {
  const ctx = canvas.getContext("2d", { alpha: false });
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let width = 0;
  let height = 0;
  let raf = 0;

  const blobs = palette.map((color, index) => ({
    color,
    // Deterministic but varied orbits per blob.
    baseX: 0.15 + 0.7 * ((index * 0.37) % 1),
    baseY: 0.12 + 0.72 * ((index * 0.61 + 0.23) % 1),
    ampX: 0.16 + 0.1 * ((index * 0.83) % 1),
    ampY: 0.13 + 0.11 * ((index * 0.47 + 0.5) % 1),
    speed: 0.00006 + 0.00004 * ((index * 0.73 + 0.31) % 1),
    phase: index * 1.7,
    radius: 0.34 + 0.16 * ((index * 0.59 + 0.11) % 1),
  }));

  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 1.6);
    width = Math.round(innerWidth * dpr);
    height = Math.round(innerHeight * dpr);
    canvas.width = width;
    canvas.height = height;
  }

  function frame(time) {
    ctx.globalCompositeOperation = "source-over";
    const base = ctx.createLinearGradient(0, 0, width * 0.4, height);
    base.addColorStop(0, "#0a0e24");
    base.addColorStop(0.55, "#070a1c");
    base.addColorStop(1, "#04050f");
    ctx.fillStyle = base;
    ctx.fillRect(0, 0, width, height);

    ctx.globalCompositeOperation = "lighter";
    const scale = Math.max(width, height);
    for (const blob of blobs) {
      const t = time * blob.speed + blob.phase;
      const x = (blob.baseX + Math.cos(t) * blob.ampX) * width;
      const y = (blob.baseY + Math.sin(t * 1.3) * blob.ampY) * height;
      const r = blob.radius * scale * (0.92 + 0.08 * Math.sin(t * 0.7));
      const gradient = ctx.createRadialGradient(x, y, 0, x, y, r);
      gradient.addColorStop(0, blob.color);
      gradient.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = gradient;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, TAU);
      ctx.fill();
    }

    if (!reduced) raf = requestAnimationFrame(frame);
  }

  resize();
  addEventListener("resize", () => { resize(); if (reduced) frame(4000); });
  frame(4000);
  return () => cancelAnimationFrame(raf);
}
