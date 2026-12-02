import { expect, test } from "@playwright/test";
import { ask, done, HERO, open, say } from "./helpers";

test("network failure shows an error bubble and Retry recovers without a duplicate user message", async ({ page }) => {
  await open(page);
  let fail = true;
  await page.route("**/v1/chat/stream", (route) => (fail ? route.abort("failed") : route.continue()));
  await say(page, "What happens if my payment fails?");
  await expect(page.getByTestId("error-bubble")).toContainText(/couldn.t reach the server/i);
  await expect(page.locator("#composer")).toBeEnabled();
  fail = false;
  await page.getByRole("button", { name: /Retry/ }).click();
  await expect(done(page)).toHaveCount(1);
  await expect(page.getByTestId("msg-user")).toHaveCount(1);
  await expect(page.getByTestId("error-bubble")).toHaveCount(0);
});

test("server error (500) is surfaced with its message", async ({ page }) => {
  await open(page);
  await page.route("**/v1/chat/stream", (route) => route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: 500, message: "boom" } }) }));
  await say(page, "What happens if my payment fails?");
  await expect(page.getByTestId("error-bubble")).toContainText("boom");
});

test("chaos: LLM rate limit falls back to the backup model and says so", async ({ page }) => {
  await open(page);
  await page.getByTestId("devtools").click();
  await page.getByTestId("chaos-llm_429").check();
  await ask(page, "What happens if my payment fails?", 1);
  await expect(page.getByTestId("banner-degraded")).toContainText("mock-fallback");
  await expect(page.getByTestId("degraded-note")).toBeVisible();
  await expect(page.getByTestId("markdown")).toContainText(/payment|retry|past due/i); // still answered
});

test("chaos: tool failures are visible on the card and the turn still finishes", async ({ page }) => {
  await open(page);
  await page.getByTestId("devtools").click();
  await page.getByTestId("chaos-tool_500").check();
  await ask(page, HERO, 1);
  const card = page.getByTestId("tool-card").first();
  await expect(card).toHaveAttribute("data-status", "error");
  await expect(card).toContainText("Upstream service error");
  await expect(card).toContainText("retryable");
  await expect(page.getByTestId("identity-chip")).toHaveText(/Not verified/); // identity was never established
});

test("a hallucinated draft is shown as discarded and replaced by a grounded answer", async ({ page }) => {
  await open(page);
  await ask(page, "[[scenario:hallucinate]] how long is the refund window for monthly plans", 1);
  await expect(page.getByTestId("retraction-note")).toContainText(/couldn.t verify/i);
  const answer = page.getByTestId("markdown").last();
  await expect(answer).toContainText("According to our policy");
  await expect(answer).not.toContainText("90 days");
  await expect(page.getByTestId("grounding-badge")).toHaveAttribute("data-status", "grounded");
});

test("a model that keeps hallucinating is escalated, never shown", async ({ page }) => {
  await open(page);
  await ask(page, "[[scenario:stubborn]] how long is the refund window for monthly plans", 1);
  await expect(page.getByTestId("handoff-card")).toContainText(/couldn.t verify my answer/i);
  await expect(page.getByTestId("markdown").last()).not.toContainText("90 days");
});

test("sleeping backend: shows a warming banner, keeps polling, then connects", async ({ page }) => {
  let calls = 0;
  await page.route("**/healthz", (route) => (++calls <= 5 ? route.fulfill({ status: 503, body: "waking" }) : route.continue()));
  await page.goto("/");
  await expect(page.getByTestId("banner-warming")).toBeVisible({ timeout: 20_000 });
  await expect(page.locator("#composer")).toBeDisabled();
  await expect(page.locator("#composer")).toBeEnabled({ timeout: 60_000 });
  await expect(page.getByTestId("banner-warming")).toHaveCount(0);
  await ask(page, "What happens if my payment fails?", 1);
});

test("unreachable backend shows the offline banner and Try again works after it returns", async ({ page }) => {
  let up = false;
  await page.route("**/healthz", (route) => (up ? route.continue() : route.abort("connectionrefused")));
  await page.goto("/");
  await expect(page.getByTestId("banner-offline")).toBeVisible({ timeout: 90_000 });
  up = true;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.locator("#composer")).toBeEnabled({ timeout: 30_000 });
});
