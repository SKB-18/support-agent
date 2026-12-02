import { expect, type Page } from "@playwright/test";

export const MOCK = "http://127.0.0.1:9100";
export const HERO = "I want to cancel my annual plan and get a refund. My email is pro@demo.test and my PIN is 2222.";

/** Open the app and wait until it is connected (composer enabled). Collects console/page errors. */
export async function open(page: Page, path = "/") {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto(path);
  await expect(page.locator("#composer")).toBeEnabled({ timeout: 60_000 });
  return errors;
}

export const done = (page: Page) => page.locator('[data-testid="msg-assistant"][data-status="done"]');

export async function say(page: Page, text: string) {
  const box = page.locator("#composer");
  await box.fill(text);
  await box.press("Enter");
}

/** Send a message and wait for the n-th assistant turn to complete. */
export async function ask(page: Page, text: string, nth: number) {
  await say(page, text);
  await expect(done(page)).toHaveCount(nth);
}

export async function mockControl(page: Page, body: Record<string, unknown>) {
  await page.request.post(`${MOCK}/_control`, { data: body });
}

export const resetMock = (page: Page) => mockControl(page, { mode: null, rate: 1, latency_ms: 0, token_delay_ms: 0, verifier: null });
