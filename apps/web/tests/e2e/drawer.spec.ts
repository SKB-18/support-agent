import { expect, test } from "@playwright/test";
import { ask, open } from "./helpers";

test("observability drawer: waterfall, prompts, retrieval, metrics and guardrails for a real turn", async ({ page }) => {
  const errors = await open(page);
  await expect(page.getByTestId("drawer")).toHaveCount(0);
  await ask(page, "What happens if my payment fails?", 1);

  await page.getByTestId("drawer-toggle").click();
  const drawer = page.getByTestId("drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByTestId("span-row").first()).toBeVisible();
  await expect(drawer.getByTestId("waterfall")).toContainText("retrieve");
  await expect(drawer.getByTestId("waterfall")).toContainText("llm_call[0]");

  await drawer.getByRole("tab", { name: "Prompts" }).click();
  await drawer.getByTestId("prompt-call").first().locator("summary").click();
  await expect(drawer.getByTestId("prompt-call").first()).toContainText("payment");

  await drawer.getByRole("tab", { name: "Retrieval" }).click();
  expect(await drawer.getByTestId("retrieval-row").count()).toBeGreaterThan(0);

  await drawer.getByRole("tab", { name: "Metrics" }).click();
  await expect(drawer.getByTestId("metrics")).toContainText("Tokens in");
  await expect(drawer.getByTestId("metrics")).toContainText("Est. cost");

  await drawer.getByRole("tab", { name: "Guardrails" }).click();
  await expect(drawer.getByTestId("guardrails")).toContainText("passed");

  await page.getByRole("button", { name: "Close observability" }).click();
  await expect(drawer).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("clicking a message's latency chip inspects that specific turn", async ({ page }) => {
  await open(page);
  await ask(page, "What happens if my payment fails?", 1);
  await ask(page, "How do I change my billing email?", 2);
  await page.getByTestId("inspect").first().click();
  await expect(page.getByTestId("drawer")).toBeVisible();
  await page.getByRole("tab", { name: "Prompts" }).click();
  await page.getByTestId("prompt-call").first().locator("summary").click();
  await expect(page.getByTestId("prompt-call").first()).toContainText("payment");
});

test("drawer shows tool failures as red spans (chaos)", async ({ page }) => {
  await open(page);
  await page.getByTestId("devtools").click();
  await page.getByTestId("chaos-tool_500").check();
  await ask(page, "I want to cancel my annual plan and get a refund. My email is pro@demo.test and my PIN is 2222.", 1);
  await page.getByTestId("drawer-toggle").click();
  await expect(page.getByTestId("waterfall")).toContainText(/tool\[/);
});

test("System tab shows live service stats that include the turn just made", async ({ page }) => {
  await open(page);
  await ask(page, "What happens if my payment fails?", 1);
  await page.getByTestId("drawer-toggle").click();
  await page.getByRole("tab", { name: "System" }).click();
  const sys = page.getByTestId("system");
  await expect(sys).toContainText("Turns served");
  await expect(sys).toContainText("Latency p50 / p95");
  await expect(sys).toContainText(/answered \d+/);
});

for (const width of [1024, 1280, 1440]) {
  test(`header does not overflow or wrap with the drawer open at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await open(page);
    await page.getByTestId("drawer-toggle").click();
    await expect(page.getByTestId("drawer")).toBeVisible();
    const r = await page.locator("header").first().evaluate((h) => ({
      overflow: h.scrollWidth - h.clientWidth,
      wrapped: [...h.querySelectorAll("button, kbd, span")].filter((e) => !e.closest("details > div") && (e as HTMLElement).offsetHeight > 44).length,
      chat: (() => { const b = h.querySelector('[data-testid="mode-chat"]')!.getBoundingClientRect(); return b.width; })(),
    }));
    expect(r.overflow).toBeLessThanOrEqual(1);
    expect(r.wrapped).toBe(0);
    expect(r.chat).toBeGreaterThan(40);
  });
}
