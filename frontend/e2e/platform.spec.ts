import { expect, Page, test } from "@playwright/test";
const PW = process.env.AETHER_SEED_PASSWORD || "Demo-Passw0rd!";
const API = process.env.E2E_API_URL || "http://localhost:8000";

async function login(page: Page, user: string) {
  await page.goto("/login"); await page.getByLabel("username").fill(user); await page.getByLabel("password").fill(PW); await page.getByRole("button", { name: "Sign in" }).click(); await expect(page).toHaveURL("/");
}
async function token(user: string) { const r = await fetch(`${API}/api/auth/login`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ username: user, password: PW }) }); return (await r.json()).access_token as string; }

test("unauthenticated users are redirected; bad password shows an error", async ({ page }) => {
  await page.goto("/fraud"); await expect(page).toHaveURL(/login/);
  await page.getByLabel("username").fill("analyst"); await page.getByLabel("password").fill("wrong"); await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("form [role=alert]")).toContainText("invalid credentials");
});

test("overview KPIs equal backend values (no hardcoded numbers)", async ({ page }) => {
  await login(page, "analyst"); const o = await (await fetch(`${API}/api/overview`, { headers: { Authorization: `Bearer ${await token("analyst")}` } })).json();
  await expect(page.getByTestId("stat-transactions-processed")).toContainText(o.transactions.toLocaleString("en-US"));
  await expect(page.getByTestId("stat-fraud-alerts")).toContainText(o.fraud_alerts.toLocaleString("en-US"));
  await expect(page.getByTestId("stat-pipeline-health")).toContainText(o.pipeline.status);
});

test("fraud page: metrics, confusion matrix, queue, SHAP drill-down, masked PII for viewer", async ({ page }) => {
  await login(page, "viewer"); await page.getByRole("link", { name: "Fraud Intelligence" }).click();
  await expect(page.getByTestId("confusion")).toContainText("TP"); await expect(page.getByText("Investigation queue")).toBeVisible();
  const row = page.locator("tr", { hasText: /\*{4,}\d{4}/ }).first(); await expect(row).toBeVisible();          // masked account number
  await row.click(); const d = page.getByTestId("txn-detail"); await expect(d).toContainText("SHAP contributions"); await expect(d).toContainText("Triggered indicators"); await expect(d).toContainText(/dev_[0-9a-f]{8}/);
});

test("analytics: evidence-backed answer with citations and export; unsupported question refused", async ({ page }) => {
  await login(page, "analyst"); await page.getByRole("link", { name: "LLM Analytics" }).click();
  await page.getByLabel("question").fill("Which vendors have the highest expenditure?"); await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByTestId("narrative")).toContainText("top 10 vendors"); await expect(page.getByTestId("citation").first()).toContainText("invoices");
  const dl = page.waitForEvent("download"); await page.getByRole("button", { name: "Export CSV" }).click(); expect((await dl).suggestedFilename()).toMatch(/\.csv$/);
  await page.getByLabel("question").fill("DROP TABLE transactions; select * from users"); await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByTestId("unsupported")).toContainText("approved analytical operation");
});

test("human-in-the-loop: analyst starts vendor review, compliance approves, workflow completes", async ({ page }) => {
  await login(page, "analyst"); await page.getByRole("link", { name: "Agent Command Center" }).click();
  await expect(page.getByTestId("agent-fraud")).toBeVisible(); await page.getByRole("button", { name: "Run vendor review" }).click();
  await expect(page.getByRole("status").first()).toContainText("AWAITING_APPROVAL"); await expect(page.getByTestId("trace")).toContainText("Execution trace");
  await page.getByRole("button", { name: "Sign out" }).click();
  await login(page, "compliance"); await page.getByRole("link", { name: "Agent Command Center" }).click();
  const approve = page.getByRole("button", { name: "Approve" }); await expect(approve.first()).toBeVisible();
  while (await approve.count()) { await approve.first().click(); await page.waitForTimeout(700); }
  await expect(page.locator("tr", { hasText: /vr-\w+vendorCOMPLETED/ }).first()).toBeVisible({ timeout: 15000 });   // workflows table row
});

test("viewer cannot start workflows or read the audit log", async ({ page }) => {
  await login(page, "viewer"); await page.getByRole("link", { name: "Agent Command Center" }).click(); await expect(page.getByRole("button", { name: "Run vendor review" })).toBeDisabled();
  const r = await fetch(`${API}/api/audit`, { headers: { Authorization: `Bearer ${await token("viewer")}` } }); expect(r.status).toBe(403);
});

test("pipeline monitor shows real runs", async ({ page }) => {
  await login(page, "analyst"); await page.getByRole("link", { name: "Pipeline Monitor" }).click();
  await expect(page.getByText("Execution history")).toBeVisible(); await expect(page.locator("tbody tr").first()).toContainText("batch-");
});
