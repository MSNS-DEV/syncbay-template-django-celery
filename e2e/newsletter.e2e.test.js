// End-to-end tests against the running compose stack (docker compose up -d --wait).
// Run: cd e2e && npm test   (BASE_URL defaults to http://localhost:15500, Mailpit to :15525)
"use strict";

const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { chromium } = require("playwright");

const BASE_URL = process.env.BASE_URL || "http://localhost:15500";
const MAILPIT = process.env.MAILPIT_URL || "http://localhost:15525";
const PROJECT = process.env.COMPOSE_PROJECT || "tpl-django-celery";
const ADMIN_EMAIL = process.env.ADMIN_EMAIL || "admin@example.com";
const ADMIN_PASSWORD = process.env.ADMIN_PASSWORD || "local-admin-password-123";
const ROOT = path.resolve(__dirname, "..");
const SHOTS = path.join(ROOT, "docs", "screenshots");
const VIEWPORT = { width: 1280, height: 800 };
const RUN = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e4)}`;
const SUBSCRIBER = `reader-${RUN}@example.com`;

let browser;

function resetRateLimits() {
  const script = "for k in $(redis-cli --scan --pattern 'rl:*'); do redis-cli del \"$k\" >/dev/null; done";
  execFileSync("docker", ["compose", "-p", PROJECT, "exec", "-T", "redis", "sh", "-c", script], {
    cwd: ROOT,
    stdio: "inherit",
  });
}

async function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(fn, { timeout = 30000, interval = 500, what = "condition" } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (err) {
      last = err;
    }
    await sleep(interval);
  }
  throw new Error(`Timed out waiting for ${what}${last ? `: ${last.message}` : ""}`);
}

async function mailpit(pathname) {
  const response = await fetch(`${MAILPIT}${pathname}`);
  assert.equal(response.status, 200, `Mailpit ${pathname}`);
  return response.json();
}

async function messagesFor(query) {
  const data = await mailpit(`/api/v1/search?query=${encodeURIComponent(query)}&limit=200`);
  return data.messages || [];
}

async function newPage(colorScheme = "light") {
  const context = await browser.newContext({ viewport: VIEWPORT, colorScheme, baseURL: BASE_URL });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (err) => errors.push(err));
  page.on("console", (msg) => {
    if (msg.type() === "error" && !/status of 4\d\d/.test(msg.text())) errors.push(msg.text());
  });
  page.on("dialog", (dialog) => dialog.accept());
  page.jsErrors = errors;
  return page;
}

async function open(page, url = "/") {
  const response = await page.goto(url);
  await page.waitForSelector("body[data-ready=true]");
  return response;
}

async function login(page) {
  await open(page, "/accounts/login/");
  await page.getByLabel("Email").fill(ADMIN_EMAIL);
  await page.getByLabel("Password").fill(ADMIN_PASSWORD);
  await page.getByRole("button", { name: "Log in" }).click();
  await page.getByRole("heading", { level: 1, name: "Dashboard" }).waitFor();
}

before(async () => {
  resetRateLimits();
  browser = await chromium.launch();
});

after(async () => {
  if (browser) await browser.close();
});

test("health reports db, redis and a live worker", async () => {
  const data = await waitFor(
    async () => {
      const response = await fetch(`${BASE_URL}/health`);
      const body = await response.json();
      return response.status === 200 && body.checks.worker === "ok" ? body : null;
    },
    { timeout: 60000, what: "worker heartbeat" },
  );
  assert.deepEqual(data, { status: "ok", checks: { db: "ok", redis: "ok", worker: "ok" } });
  const response = await fetch(`${BASE_URL}/health`);
  assert.equal(response.headers.get("cache-control"), "no-store");
});

test("landing page in light and dark mode, with the theme toggle", async () => {
  const light = await newPage("light");
  const response = await open(light);
  assert.match(response.headers()["content-security-policy"], /frame-ancestors 'none'/);
  await light.getByRole("heading", { level: 1 }).waitFor();
  const lightBg = await light.evaluate(() => getComputedStyle(document.body).backgroundColor);
  assert.equal(lightBg, "rgb(246, 247, 249)");
  await light.screenshot({ path: path.join(SHOTS, "home-light.png") });

  const dark = await newPage("dark");
  await open(dark);
  const darkBg = await dark.evaluate(() => getComputedStyle(document.body).backgroundColor);
  assert.equal(darkBg, "rgb(13, 17, 23)");
  await dark.screenshot({ path: path.join(SHOTS, "home-dark.png") });

  // The toggle overrides the system preference and is remembered.
  await dark.getByRole("button", { name: "Switch to light theme" }).click();
  assert.equal(await dark.evaluate(() => document.documentElement.dataset.theme), "light");
  await dark.reload();
  await dark.waitForSelector("body[data-ready=true]");
  assert.equal(await dark.evaluate(() => getComputedStyle(document.body).backgroundColor), "rgb(246, 247, 249)");
  assert.deepEqual(light.jsErrors.concat(dark.jsErrors), []);
  await light.context().close();
  await dark.context().close();
});

test("subscribe shows a validation error for a bad address", async () => {
  const page = await newPage();
  await open(page);
  await page.getByLabel("Email address").fill("not-an-email");
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.url().endsWith("/subscribe/")),
    page.getByRole("button", { name: "Subscribe" }).click(),
  ]);
  assert.equal(response.status(), 400);
  await page.getByText("Enter a valid email address.").waitFor();
  assert.equal(await page.getByLabel("Email address").getAttribute("aria-invalid"), "true");
  await page.context().close();
});

test("full flow: subscribe → confirm → import → compose → send → unsubscribe", async () => {
  const page = await newPage();

  // 1. Subscribe and confirm through the email that Mailpit caught.
  await open(page);
  await page.getByLabel("Email address").fill(SUBSCRIBER);
  await page.getByLabel(/^Name/).fill("E2E Reader");
  await page.getByRole("button", { name: "Subscribe" }).click();
  await page.getByRole("heading", { name: "Check your inbox" }).waitFor();

  const [confirmation] = await waitFor(async () => {
    const found = await messagesFor(`to:${SUBSCRIBER} subject:Confirm`);
    return found.length ? found : null;
  }, { what: "confirmation email in Mailpit" });
  const confirmMessage = await mailpit(`/api/v1/message/${confirmation.ID}`);
  const confirmUrl = confirmMessage.Text.match(/https?:\/\/\S+\/confirm\/\S+\//)[0];
  assert.ok(confirmUrl.startsWith(BASE_URL), confirmUrl);
  await open(page, confirmUrl);
  await page.getByRole("heading", { name: "You're subscribed" }).waitFor();

  // 2. Staff logs in and imports a CSV; progress completes and skipped rows are listed.
  await login(page);
  await page.getByRole("link", { name: "Import CSV" }).first().click();
  const csv = [
    "email,name",
    `imp1-${RUN}@example.com,Import One`,
    `imp2-${RUN}@example.com,Import Two`,
    "this is not an email,Broken",
    `imp1-${RUN}@example.com,Duplicate`,
    `IMP3-${RUN}@Example.com,Import Three`,
    ",No Address",
  ].join("\n");
  await page.getByLabel("CSV file").setInputFiles({ name: `people-${RUN}.csv`, mimeType: "text/csv", buffer: Buffer.from(csv) });
  await page.getByRole("button", { name: "Upload and import" }).click();
  await page.waitForSelector("[data-import-task][data-done=true]", { timeout: 30000 });
  const summary = await page.locator("[data-import-summary]").textContent();
  assert.match(summary, /3 added, 0 already on the list, 3 skipped \(of 6 rows\)/);
  const reportRows = page.locator("[data-report-body] tr");
  assert.equal(await reportRows.count(), 3);
  const reportText = await page.locator("[data-report-body]").textContent();
  for (const reason of ["invalid email", "duplicate in file", "missing email"]) assert.ok(reportText.includes(reason), reason);
  assert.equal(await page.locator("progress").evaluate((el) => el.value / el.max), 1);
  await page.screenshot({ path: path.join(SHOTS, "import-report.png") });

  // 3. Compose a newsletter, preview it and save it.
  const subject = `E2E issue ${RUN}`;
  await page.getByRole("link", { name: "Newsletters" }).click();
  await page.getByRole("link", { name: "New newsletter" }).click();
  await page.getByLabel("Subject").fill(subject);
  await page.getByLabel("Body (Markdown)").fill("# Hello readers\n\nThis issue was sent by the **e2e** test.\n\n- one\n- two");
  await page.getByRole("button", { name: "Preview" }).click();
  await page.locator("[data-testid=preview] h1", { hasText: "Hello readers" }).waitFor();
  await page.getByRole("button", { name: "Save draft" }).click();
  await page.getByRole("heading", { level: 1, name: subject }).waitFor();

  // 4. Send now; the worker sends in batches and the delivery records show "Sent".
  const audience = Number((await page.getByText(/active subscribers? will receive it/).textContent()).match(/\d+/)[0]);
  assert.ok(audience >= 4, `expected at least 4 active subscribers, got ${audience}`);
  await page.getByRole("button", { name: "Send now" }).click();
  await waitFor(async () => (await page.getByTestId("newsletter-status").textContent()).trim() === "Sent", {
    timeout: 60000,
    what: "newsletter status Sent",
  });
  assert.equal(Number(await page.getByTestId("stat-sent").textContent()), audience);
  const deliveries = page.getByTestId("deliveries");
  await deliveries.getByRole("cell", { name: SUBSCRIBER }).waitFor();
  assert.equal(await deliveries.locator(".badge-failed").count(), 0);
  assert.ok((await deliveries.locator(".badge-sent").count()) >= 4);
  await page.screenshot({ path: path.join(SHOTS, "newsletter-sent.png"), fullPage: false });

  // 5. Mailpit received one email per recipient, with the one-click unsubscribe headers.
  const issued = await waitFor(async () => {
    const found = await messagesFor(`subject:"${subject}"`);
    return found.length === audience ? found : null;
  }, { what: `${audience} newsletter emails in Mailpit` });
  const mine = issued.find((m) => m.To.some((to) => to.Address === SUBSCRIBER));
  assert.ok(mine, "newsletter for the confirmed subscriber");
  const headers = await mailpit(`/api/v1/message/${mine.ID}/headers`);
  assert.deepEqual(headers["List-Unsubscribe-Post"], ["List-Unsubscribe=One-Click"]);
  const full = await mailpit(`/api/v1/message/${mine.ID}`);
  assert.ok(full.HTML.includes("<strong>e2e</strong>"));

  // 6. The unsubscribe link from the email works.
  const unsubscribeUrl = full.Text.match(/Unsubscribe: (\S+)/)[1];
  assert.equal(headers["List-Unsubscribe"][0], `<${unsubscribeUrl}>`);
  const visitor = await newPage();
  await open(visitor, unsubscribeUrl);
  await visitor.getByRole("button", { name: "Unsubscribe" }).click();
  await visitor.getByRole("heading", { name: "You're unsubscribed" }).waitFor();
  await visitor.context().close();

  await open(page, `/staff/subscribers/?q=${encodeURIComponent(SUBSCRIBER)}`);
  await page.locator("td .badge", { hasText: "Unsubscribed" }).waitFor();
  assert.deepEqual(page.jsErrors, []);
  await page.context().close();
});

test("a scheduled newsletter is sent by the embedded beat scheduler", async () => {
  // The UI schedules to the minute; schedule 8 seconds ahead through the same service function.
  const subject = `Scheduled ${RUN}`;
  const script = [
    "from datetime import timedelta",
    "from django.utils import timezone",
    "from newsletter import services",
    "from newsletter.models import Newsletter",
    `n = Newsletter.objects.create(subject=${JSON.stringify(subject)}, body_markdown="Sent by celery beat on time.")`,
    `services.schedule(n, timezone.now() + timedelta(seconds=8), ${JSON.stringify(BASE_URL)})`,
    "print(n.pk)",
  ].join("\n");
  const id = execFileSync("docker", ["compose", "-p", PROJECT, "exec", "-T", "app", "python", "manage.py", "shell", "-c", script], {
    cwd: ROOT,
    encoding: "utf8",
  }).trim().split("\n").pop();

  const page = await newPage("dark");
  await login(page);
  await open(page, `/staff/newsletters/${id}/`);
  assert.equal((await page.getByTestId("newsletter-status").textContent()).trim(), "Scheduled");
  await waitFor(async () => (await page.getByTestId("newsletter-status").textContent()).trim() === "Sent", {
    timeout: 60000,
    what: "scheduled newsletter to be sent",
  });
  const sent = Number(await page.getByTestId("stat-sent").textContent());
  assert.ok(sent >= 3, `sent ${sent}`);
  await waitFor(async () => (await messagesFor(`subject:"${subject}"`)).length === sent, { what: "scheduled emails in Mailpit" });
  await page.context().close();
});
