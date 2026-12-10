const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");
const [scenario, base, output] = process.argv.slice(2);

const ok = data => ({ json: { ok: true, data } });
const failure = message => ({ status: 503, json: { ok: false, error: { message } } });
const focused = locator => locator.evaluate(el => el === document.activeElement);

async function holdNext(page, url) {
  let capture;
  const captured = new Promise(resolve => { capture = resolve; });
  await page.route(url, route => { capture(route); }, { times: 1 });
  return { respond: async response => (await captured).fulfill(response) };
}

async function admin(page) {
  const rows = ["alpha", "beta"].map(platform => ({
    platform, name: platform, cookie_policy: { supported: true, required: [], recommended: [], note: "" },
  }));
  const writes = [];
  page.on("request", req => {
    if (req.url().includes("/credentials/")) writes.push(req.method());
  });
  page.on("dialog", dialog => dialog.accept());
  await page.route("**/api/admin/**", route => {
    const endpoint = new URL(route.request().url()).pathname;
    const data = endpoint.endsWith("/keys") ? [] : endpoint.endsWith("/credentials") ? rows
      : endpoint.endsWith("/showcase") ? { platforms: [], youtube_regions_available: [{code: "JP", label: "日本"}], youtube_regions_enabled: [] } : { platform_count: 2, api_key_count: 0 };
    return route.fulfill(ok(data));
  });
  await page.route("**/api/admin/status", route => route.fulfill(failure("认证失败")), { times: 1 });
  await page.goto(base + "/admin");
  const login = page.locator("#loginBtn");
  await page.locator("#token").fill("fixture");
  await login.focus();
  await page.keyboard.press("Enter");
  await page.getByText("认证失败", { exact: true }).waitFor();
  assert.ok(await focused(login));
  await page.keyboard.press("Enter");

  const draft = page.getByRole("button", {name: "日本"});
  const stale = await holdNext(page, "**/api/admin/showcase");
  await page.locator("#refreshShowcaseBtn").click();
  await draft.click();
  await stale.respond(ok({ platforms: [], youtube_regions_available: [{code: "JP", label: "日本"}], youtube_regions_enabled: [] }));
  await page.waitForFunction(() => !document.querySelector("#refreshShowcaseBtn").hasAttribute("aria-busy"));
  assert.equal(await draft.getAttribute("aria-pressed"), "true");

  const alpha = page.locator(".platform-card").filter({ hasText: "alpha" });
  const beta = page.locator(".platform-card").filter({ hasText: "beta" });
  const save = page.locator("#saveCredentialBtn");
  const clear = page.locator("#clearCredentialBtn");
  const credential = page.locator("#credentialDialog");
  const secret = page.locator("#secretDialog");
  const generate = page.locator("#createKeyBtn");
  await page.locator("#keyName").fill("fixture");
  await page.route("**/api/admin/keys", route => route.fulfill(ok({ api_key: "fixture-result" })), { times: 1 });
  await generate.focus();
  await page.keyboard.press("Enter");
  await secret.waitFor();
  await page.keyboard.press("Escape");
  assert.ok(await focused(generate));

  await alpha.getByRole("button").click();
  const slowSave = await holdNext(page, "**/credentials/alpha");
  await save.click();
  assert.ok(await clear.isDisabled());
  await clear.evaluate(el => el.click()); // aria-disabled also guards synthetic activation
  await page.keyboard.press("Escape");
  await beta.getByRole("button").click();
  assert.ok(await save.isEnabled());
  await slowSave.respond(failure("甲保存失败"));
  await alpha.getByText(/甲保存失败/).waitFor();
  assert.equal(await credential.locator(".dialog-status").textContent(), "");
  assert.deepEqual(writes, ["PUT"]);

  const refresh = await holdNext(page, "**/api/admin/credentials");
  await save.click();
  await credential.waitFor({ state: "hidden" });
  assert.ok(await focused(beta.getByRole("button")));
  await refresh.respond(failure("刷新失败"));
  await beta.getByText(/配置已保存。列表刷新失败/).waitFor();

  await beta.getByRole("button").click();
  const slowClear = await holdNext(page, "**/credentials/beta");
  await clear.click();
  await page.keyboard.press("Escape");
  await beta.getByRole("button").click();
  assert.ok(await save.isDisabled());
  await page.locator("#proxy").fill("draft");
  await slowClear.respond(ok({}));
  await page.waitForFunction(() => !document.querySelector("#saveCredentialBtn").hasAttribute("aria-disabled"));
  assert.equal(await page.locator("#proxy").inputValue(), "draft");
  assert.equal(await credential.locator(".dialog-status").textContent(), "");
  await page.keyboard.press("Escape");
  await beta.getByText("配置已清除").waitFor();
  assert.deepEqual(writes, ["PUT", "PUT", "DELETE"]);

  await alpha.getByRole("button").click();
  await page.locator("#proxy").fill("first");
  const submitted = await holdNext(page, "**/credentials/alpha");
  await save.click();
  await page.locator("#proxy").fill("second");
  await submitted.respond(ok({}));
  await credential.getByText(/当前编辑的更改尚未保存/).waitFor();
  assert.equal(await page.locator("#proxy").inputValue(), "second");
  await page.keyboard.press("Escape");

  await page.locator("#keyName").fill("fixture");
  const pendingKey = await holdNext(page, "**/api/admin/keys");
  await generate.click();
  await alpha.getByRole("button").click();
  await pendingKey.respond(ok({ api_key: "another-fixture" }));
  await secret.waitFor();
  await page.evaluate(() => Object.defineProperty(navigator, "clipboard", {
    value: { writeText: async () => {} }, configurable: true,
  }));
  await page.locator("#copySecretBtn").click();
  await secret.getByText("密钥已复制").waitFor();
  assert.equal(await credential.locator(".dialog-status").textContent(), "");
  await page.screenshot({ path: path.join(output, "admin-feedback.png") });
}

async function regions(page) {
  const board = (region, codes = ["US", "JP", "TW"]) => ({
    youtube_selected: region, youtube_regions: codes.map(code => ({ code, label: code })),
    sections: ["youtube", "weibo"].map(platform => ({ platform, label: platform, ok: true, fetched_at: 10,
      items: [{ title: platform === "youtube" ? region : "微博热榜", rank: 1,
        url: base + "/" + platform + (platform === "youtube" ? "/" + region : ""),
        cover: base + "/cover/" + region, avatar: base + "/avatar/" + region }] })),
  });
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/jRQAAAAASUVORK5CYII=", "base64");
  await page.route(/\/(cover|avatar)\//, route => route.fulfill({ contentType: "image/png", body: png }));
  await page.route("**/api/v1/showcase", route => route.fulfill(ok(board("US"))));
  await page.goto(base + "/");
  const select = page.getByRole("combobox");
  const weibo = page.getByRole("link", { name: "微博热榜" });
  const request = await holdNext(page, "**/showcase?yt_region=JP");
  await select.selectOption("JP");
  await page.getByText("正在切换地区…").waitFor();
  await weibo.focus();
  await request.respond(ok(board("JP")));
  await page.getByRole("link", { name: "JP" }).waitFor();
  assert.ok(await focused(weibo));
  const cover = page.locator('[data-platform="weibo"] img[data-avatar]');
  assert.equal(await cover.getAttribute("src"), base + "/cover/JP");
  assert.equal(await cover.getAttribute("data-avatar"), base + "/avatar/JP");
  const failed = await holdNext(page, "**/showcase?yt_region=TW");
  await select.focus();
  await select.selectOption("TW");
  await failed.respond(failure("稍后重试"));
  await page.getByText(/地区切换失败/).waitFor();
  assert.equal(await select.inputValue(), "JP");
  assert.ok(await focused(select));

  const cancelled = await holdNext(page, "**/showcase?yt_region=US");
  const latest = await holdNext(page, "**/showcase?yt_region=TW");
  await select.selectOption("US");
  await select.selectOption("TW");
  await latest.respond(ok(board("TW", ["TW"])));
  const heading = page.getByRole("heading", { name: "youtube" });
  await page.getByRole("link", { name: "TW" }).waitFor();
  assert.ok(await focused(heading));
  await cancelled.respond(ok(board("US")));
  assert.equal(await page.locator("[data-yt-region]").inputValue(), "TW");
  assert.equal(await page.locator("[aria-busy=true]").count(), 0);

  await page.reload();
  await page.getByRole("button", { name: "youtube" }).click();
  const hidden = await holdNext(page, "**/showcase?yt_region=JP");
  await select.focus();
  await select.selectOption("JP");
  await hidden.respond(ok({ ...board("JP"), sections: [] }));
  await page.getByText("暂无榜单数据，请稍后刷新。").waitFor();
  assert.equal(await page.locator("[data-platform], [data-p=youtube]").count(), 0);
  assert.ok(await focused(page.getByRole("button", { name: "全部" })));
}

async function glass(page) {
  await page.addInitScript(() => {
    sessionStorage.setItem("parsehub_key", "fixture");
    // Hold the real initial capture so the browser can interrupt startup at a known point.
    window.heldCaptures = [];
  });
  await page.route("**/static/liquidglass.js", async route => {
    const response = await route.fetch();
    const body = await response.text() + `
const originalStart = LiquidGlass.prototype.start;
LiquidGlass.prototype.start = function(signal) {
  // Control the asynchronous snapshots independently of the machine's font and SVG raster speed.
  this.capture.prefetchFontEmbedCSS = () => window.finishedGate ? Promise.resolve()
    : new Promise(resolve => window.heldCaptures.push(resolve));
  this.capture.captureToCanvas = async () => null;
  this.capture.captureElement = async () => {};
  return originalStart.call(this, signal).then(() => {
    if (!window.pausePresentation) return;
    const schedule = window.requestAnimationFrame.bind(window);
    const queued = [];
    window.requestAnimationFrame = callback => { queued.push(callback); return 0; };
    window.resumePresentation = () => {
      window.requestAnimationFrame = schedule;
      queued.forEach(callback => schedule(callback));
    };
  });
};`;
    await route.fulfill({ response, body });
  });
  await page.setViewportSize({ width: 800, height: 600 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(base + "/parse?glass=1", { waitUntil: "domcontentloaded", timeout: 45000 });
  assert.equal(await page.locator("#aurora").count(), 0);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.waitForFunction(() => heldCaptures.length === 1, null, { polling: 50, timeout: 20000 });
  await page.setViewportSize({ width: 600, height: 720 });
  await page.locator("#aurora").waitFor({ state: "detached" });
  // A second held initialization must fall back after the actual 10-second deadline.
  await page.setViewportSize({ width: 980, height: 720 });
  await page.waitForFunction(() => heldCaptures.length === 2);
  await page.locator("#aurora").waitFor({ state: "detached", timeout: 15000 });
  assert.equal(await page.locator("body > canvas, .glass-panel > canvas").count(), 0);

  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.waitForFunction(() => matchMedia("(prefers-reduced-motion: reduce)").matches);
  await page.setViewportSize({ width: 600, height: 720 });
  await page.evaluate(() => { window.finishedGate = true; });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.setViewportSize({ width: 980, height: 720 });
  const composer = page.locator(".composer.lg-active");
  await composer.waitFor();
  await page.evaluate(async () => {
    heldCaptures.forEach(release => release());
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  assert.equal(await page.locator("body > canvas").count(), 1);
  assert.equal(await composer.locator(":scope > canvas").count(), 1);
  await page.locator("#keyBtn").focus();
  await page.keyboard.press("Tab");
  assert.ok(await focused(page.locator("#input")));
  assert.equal(await composer.evaluate(el => getComputedStyle(el).outlineStyle), "solid");
  await page.screenshot({ path: path.join(output, "glass-focus.png") });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await composer.waitFor({ state: "detached" });
  assert.equal(await page.locator("#aurora, body > canvas, .glass-panel > canvas").count(), 0);
  await page.evaluate(() => { window.pausePresentation = true; });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.waitForFunction(() => Boolean(window.resumePresentation), null, { polling: 50 });
  // A background tab can pause presentation past the initialization deadline.
  await page.evaluate(() => new Promise(resolve => setTimeout(resolve, 10200)));
  assert.equal(await page.locator("body > canvas").count(), 1);
  await page.evaluate(() => window.resumePresentation());
  await composer.waitFor();
}

async function video(page) {
  const author = "W".repeat(30);
  const url = base + "/fixture.webm";
  await page.route("**/fixture.webm*", route => route.fulfill({
    contentType: "video/webm", path: path.join(__dirname, "fixtures", "portrait.webm"),
  }));
  const clip = { kind: "video", width: 180, height: 320, url,
    qualities: [{label: "原画", url}, {label: "备用", url: url + "?alt"}] };
  await page.route("**/api/v1/resolve", route => route.fulfill(ok({
    platform: {name: "测试平台"}, post: {title: "竖屏", author, type: "video", canonical_url: base},
    media: [clip, clip],
  })));
  await page.setViewportSize({width: 320, height: 700});
  await page.emulateMedia({reducedMotion: "reduce"});
  await page.addInitScript(() => sessionStorage.setItem("parsehub_key", "fixture"));
  await page.goto(base + "/parse?input=fixture&autoparse=1");
  await page.locator(".source-line").getByText("视频", {exact: true}).waitFor();
  await page.locator(".source-line").getByText(author).waitFor();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  const player = page.locator("video").first();
  const quality = page.locator("[data-quality]").first();
  const check = page.locator(".media-check").first();
  await quality.selectOption("1");
  await check.uncheck();
  await player.evaluate(async el => {
    window.playingVideo = el;
    el.muted = true;
    await el.play();
  });
  await page.waitForFunction(() => playingVideo.currentTime > 0.15);
  for (const view of ["grid", "list", "grid"]) {
    const time = await player.evaluate(el => el.currentTime);
    await page.locator(`[data-view="${view}"]`).click();
    assert.ok(await player.evaluate((el, before) => {
      const box = el.parentElement.getBoundingClientRect(), rect = el.getBoundingClientRect();
      return el === window.playingVideo && !el.paused && el.currentTime >= before && el.videoHeight === 320
        && rect.top >= box.top - 1 && rect.bottom <= box.bottom + 1;
    }, time));
    assert.equal(await quality.inputValue(), "1");
    assert.equal(await check.isChecked(), false);
    if (view === "list") await page.screenshot({path: path.join(output, "portrait-list.png")});
  }
}

async function compatibility(page) {
  // The previously shipped entry modules import both hooks and await the refraction result.
  const body = `
    import { startAurora } from "/static/aurora.js";
    import { tryLiquidGlass } from "/static/glass.js";
    import { toast, copyTextToClipboard } from "/static/feedback.js";
    document.getElementById("saveKeyBtn").onclick = () => toast("请输入 API Key");
    window.copyWithoutTarget = () => copyTextToClipboard("fixture", "已复制");
    startAurora(document.getElementById("aurora"), ["#112233"]);
    tryLiquidGlass({root: document.getElementById("root"), elements: []}).then(instance => instance?.markChanged());
    document.getElementById("keyBtn").onclick = () => document.getElementById("keyDialog").showModal();
  `;
  await page.route("**/static/app.js", route => route.fulfill({ contentType: "text/javascript", body }));
  await page.goto(base + "/parse");
  await page.locator("#keyBtn").click();
  await page.locator("#keyDialog[open]").waitFor();
  await page.locator("#saveKeyBtn").click();
  const status = page.locator("#keyDialog .dialog-status");
  assert.equal(await status.textContent(), "请输入 API Key");
  await page.evaluate(() => {
    Object.defineProperty(navigator, "clipboard", {value: {writeText: async () => { throw Error(); }}});
    return window.copyWithoutTarget();
  });
  assert.match(await status.textContent(), /浏览器未允许复制/);
  await page.goto(base + "/admin");
  const logout = page.locator("#logoutBtn");
  assert.equal(await logout.isVisible(), false);
  // The preceding admin entry only switched the login and app sections on authentication.
  await page.evaluate(() => {
    document.getElementById("login").hidden = true;
    document.getElementById("app").hidden = false;
  });
  assert.ok(await logout.isVisible());
}

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true,
    args: scenario === "glass" ? ["--enable-unsafe-swiftshader"] : [],
  });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(12000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await ({ admin, regions, glass, compatibility, video })[scenario](page);
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
