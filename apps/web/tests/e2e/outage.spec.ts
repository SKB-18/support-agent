import { expect, test } from "@playwright/test";
import { ask, mockControl, open, resetMock } from "./helpers";

// These flip global state on the shared mock LLM, so they run serially and after everything else (see config).
test.describe.configure({ mode: "serial" });
test.afterEach(async ({ page }) => resetMock(page));

test("every model provider down: a graceful degraded reply, and the session recovers afterwards", async ({ page }) => {
  await open(page);
  await mockControl(page, { mode: "503" });
  await ask(page, "What happens if my payment fails?", 1);
  await expect(page.getByTestId("msg-assistant")).toContainText(/trouble reaching my language model/i);
  await expect(page.locator("#composer")).toBeEnabled(); // not stuck

  await resetMock(page);
  await ask(page, "What happens if my payment fails?", 2);
  await expect(page.getByTestId("msg-assistant").last()).toContainText(/payment|retry|past due/i);
});

test("fact-checker down: the answer is still delivered, flagged Unverified", async ({ page }) => {
  await open(page);
  await mockControl(page, { verifier: "down" });
  await ask(page, "What happens if my payment fails?", 1);
  await expect(page.getByTestId("grounding-badge")).toHaveAttribute("data-status", "unverified");
  await expect(page.getByTestId("grounding-badge")).toContainText("Unverified");
  await expect(page.getByTestId("markdown")).toContainText(/payment|retry|past due/i);
});

test("fact-checker returning garbage fails closed into a human handoff", async ({ page }) => {
  await open(page);
  await mockControl(page, { verifier: "garbage" });
  await ask(page, "What happens if my payment fails?", 1);
  await expect(page.getByTestId("handoff-card")).toBeVisible();
});
