const assert = require("node:assert/strict");
const path = require("node:path");
const { randomBytes } = require("node:crypto");
const { chromium } = require("playwright-core");

const [base, output] = process.argv.slice(2);

async function checkBrowser(browser) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => {
    window.policyErrors = [];
    document.addEventListener("securitypolicyviolation", e => window.policyErrors.push(e.effectiveDirective));
  });

  for (const [route, selector] of [["docs", "#swagger-ui .opblock"], ["redoc", ".redoc-wrap h1"]]) {
    await page.goto(base + "/" + route);
    await page.locator(selector).first().waitFor();
    assert.match(await page.locator("body").innerText(), /ParseHub API/i);
    assert.deepEqual(await page.evaluate(() => window.policyErrors), [], route);
  }

  const sections = [{ platform: "bilibili", label: "哔哩哔哩" }, { platform: "weibo", label: "微博" }]
    .map(section => ({ ...section, ok: true, items: [{ title: "平台热榜", rank: 1, url: base }] }));
  await page.route("**/api/v1/showcase", route => route.fulfill({ json: { ok: true, data: { sections } } }));
  await page.goto(base + "/");
  const chip = page.getByRole("button", { name: "微博", exact: true });
  await chip.focus();
  await page.keyboard.press("Enter");
  assert.equal(await chip.getAttribute("aria-pressed"), "true");
  assert.ok(await chip.evaluate(element => element === document.activeElement));
  assert.equal(await page.locator(".board-section:visible h3").textContent(), "微博");
  await page.getByRole("button", { name: "全部", exact: true }).click();
  assert.equal(await page.locator(".board-section:visible").count(), 2);
  await page.screenshot({ path: path.join(output, "discover.png") });
  assert.equal(await page.evaluate(() => performance.getEntriesByType("resource")
    .filter(r => /\/(aurora|liquidglass|glass)\.js$/.test(r.name)).length), 0);

  await page.goto(base + "/parse");
  assert.equal(await page.locator("#keyDialog").evaluate(el => el.open), false);
  await page.locator("#keyBtn").click();
  await page.locator("#saveKeyBtn").click();
  assert.match(await page.locator("#keyDialog .dialog-status").innerText(), /输入 API Key/);
  await page.locator("#apiKey").fill("fixture-a");
  await page.locator("#saveKeyBtn").click();
  await page.locator("#input").fill("https://www.xiaohongshu.com/explore/browser-fixture");
  await page.emulateMedia({ colorScheme: "light" });
  if (await page.locator("html").getAttribute("data-theme") !== "light") await page.locator("#themeBtn").click();
  await page.locator("#toast.show").waitFor({ state: "hidden" });
  await page.screenshot({ path: path.join(output, "parse-light.png") });
  await page.locator("#themeBtn").click();
  await page.screenshot({ path: path.join(output, "parse-dark.png") });
  let releaseParse;
  const held = new Promise(resolve => { releaseParse = resolve; });
  let requests = 0;
  await page.route("**/api/v1/resolve", async route => {
    requests += 1;
    await held;
    await route.continue();
  });
  await page.locator("#parseBtn").click();
  await page.locator("#parseBtn[aria-busy=true]:disabled").waitFor();
  await page.locator("#input").press("Control+Enter");
  releaseParse();
  await page.locator(".media-check").waitFor();
  assert.equal(requests, 1);
  await page.locator("[data-action=toggle-all]").click();
  assert.equal(await page.locator("#selectedCount").innerText(), "0");
  await page.getByRole("button", { name: "列表", exact: true }).click();
  assert.equal(await page.locator(".media-grid").getAttribute("data-layout"), "list");
  assert.equal(await page.locator(".media-check").isChecked(), false);
  await page.getByRole("button", { name: "网格", exact: true }).click();
  await page.locator(".media-check").check();
  await page.screenshot({ path: path.join(output, "desktop.png") });

  // Interrupt the first status check after the server has accepted the real job.
  const statusUrl = /\/api\/v1\/jobs\/job_[a-f0-9]+$/;
  await page.route(statusUrl, route => route.abort("aborted"), { times: 1 });
  await page.locator("[data-action=download-zip]").click();
  await page.locator("#resumeJob").waitFor();
  await page.reload();
  const savedId = () => page.evaluate(() => sessionStorage.getItem("parsehub_zip_job"));
  const firstId = await savedId();
  assert.ok(firstId);
  const firstPath = base + "/api/v1/jobs/" + firstId;
  await page.route(firstPath, route => route.fulfill({
    json: { ok: true, data: { status: "queued" } },
  }));
  await page.locator("#resumeJob").click();
  await page.getByText("等待打包…", { exact: true }).waitFor();
  const secondInput = "https://www.xiaohongshu.com/explore/browser-fixture-b";
  await page.locator("#input").fill(secondInput);
  await page.locator("#parseBtn").click();
  await page.locator(".media-check").waitFor();
  const creation = page.waitForResponse(response =>
    response.url() === base + "/api/v1/jobs" && response.request().method() === "POST");
  await page.route(new RegExp(`/api/v1/jobs/(?!${firstId}$)job_[a-f0-9]+$`), route => route.abort("aborted"), { times: 1 });
  await page.locator("[data-action=download-zip]").click();
  const response = await creation;
  assert.equal(response.request().postDataJSON().input, secondInput);
  const secondId = (await response.json()).data.id;
  assert.notEqual(secondId, firstId);
  await page.waitForFunction(id => sessionStorage.getItem("parsehub_zip_job") === id, secondId);
  await page.locator("#resumeJob:enabled").waitFor();
  await page.reload();
  const createsOnResume = [];
  page.on("request", req => {
    if (req.method() === "POST" && req.url() === base + "/api/v1/jobs") createsOnResume.push(req.url());
  });
  const statePath = base + "/api/v1/jobs/" + secondId;
  const ticketPath = statePath + "/download-ticket";
  let ticketLimited = false;
  const retryRequests = [];
  await page.route(ticketPath, route => {
    ticketLimited = true;
    return route.fulfill({ status: 429, json: { ok: false, error: { message: "请稍后重试", details: { retry_after: 1 } } } });
  }, { times: 1 });
  page.on("request", req => {
    if (ticketLimited && [statePath, ticketPath].includes(req.url())) retryRequests.push(req.url());
  });
  const downloadEvent = page.waitForEvent("download");
  await page.locator("#resumeJob").click();
  const download = await downloadEvent;
  assert.deepEqual(retryRequests, [ticketPath]);
  assert.deepEqual(createsOnResume, []);
  assert.equal(new URL(download.url()).origin, process.env.BROWSER_ARTIFACT_ORIGIN);
  await download.saveAs(path.join(output, "download.zip"));
  assert.equal(await download.failure(), null);
  assert.equal(await page.evaluate(() => sessionStorage.getItem("parsehub_zip_job")), null);

  await page.goto(base + "/admin");
  await page.screenshot({ path: path.join(output, "admin-login.png") });
  await page.locator("#token").fill(process.env.BROWSER_ADMIN_TOKEN);
  await page.locator("#loginBtn").click();
  const card = page.locator(".platform-card").filter({ hasText: "小红书" });
  await card.getByRole("button").click();
  const proxy = new URL("http://proxy.example:8888");
  proxy.username = "browser-user";
  proxy.password = randomBytes(12).toString("hex");
  await page.locator("#proxy").fill(proxy.href);
  await page.route("**/api/admin/credentials/*", route => route.fulfill({
    status: 503, json: { ok: false, error: { message: "稍后重试" } },
  }), { times: 1 });
  await page.locator("#saveCredentialBtn").click();
  await page.locator("#credentialDialog").getByText("稍后重试", { exact: true }).waitFor();
  assert.ok(await page.locator("#saveCredentialBtn").isEnabled());
  await page.locator("#saveCredentialBtn").click();
  await card.getByText(/proxy\.example:8888/).waitFor();
  await card.getByRole("button").click();
  assert.equal(await page.locator("#proxy").inputValue(), "");
  const shown = await card.innerText();
  assert.ok(!shown.includes(proxy.username) && !shown.includes(proxy.password));
  await page.locator("#saveCredentialBtn").click();
  await page.locator("#credentialDialog").waitFor({ state: "hidden" });
  await page.reload();
  await card.getByText(/proxy\.example:8888/).waitFor();

  await card.getByRole("button").click();
  await page.locator("#removeProxy").check();
  await page.locator("#saveCredentialBtn").click();
  await card.getByText(/默认出口/).waitFor();

  const mobile = await browser.newPage({
    viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, reducedMotion: "reduce",
  });
  await mobile.goto(base + "/parse");
  await mobile.locator("#input").fill("手机分享");
  await mobile.locator("#toast.show").waitFor({ state: "hidden" });
  await mobile.screenshot({ path: path.join(output, "mobile-parse.png") });
  await mobile.locator("#parseBtn").click();
  await mobile.locator("#apiKey").fill("fixture-b");
  await mobile.locator("#saveKeyBtn").click();
  await mobile.locator("[data-action=download-zip]").waitFor();
  assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.equal(await mobile.locator(".ambient").evaluate(el => getComputedStyle(el, "::before").animationName), "none");
  await mobile.emulateMedia({ reducedMotion: "no-preference" });
  assert.notEqual(await mobile.locator(".ambient").evaluate(el => getComputedStyle(el, "::before").animationName), "none");
  await mobile.locator("#toast.show").waitFor({ state: "hidden" });
  assert.ok(await mobile.locator(".top-actions").evaluate(actions =>
    actions.getBoundingClientRect().right <= actions.closest("header").getBoundingClientRect().right));
  await mobile.screenshot({ path: path.join(output, "mobile.png"), fullPage: true });
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try { await checkBrowser(browser); }
  finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
