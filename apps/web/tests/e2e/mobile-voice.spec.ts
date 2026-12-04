import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { HERO, open } from "./helpers";

test.use({
  viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] },
});

const noHScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);

test("voice mode fits a phone: controls reachable, no overflow, no serious a11y violations", async ({ page }) => {
  await open(page);
  await page.getByTestId("mode-voice").tap();
  await expect(page.getByTestId("voice-status")).toContainText(/Listening|Speaking|Thinking/, { timeout: 20_000 });
  for (const id of ["voice-interrupt", "voice-end"]) await expect(page.getByTestId(id)).toBeInViewport();
  expect(await noHScroll(page)).toBe(true);
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(r.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id)).toEqual([]);
});

test("a typed voice turn completes on mobile and the hero flow stays within the viewport", async ({ page }) => {
  await open(page);
  await page.getByTestId("mode-voice").tap();
  await expect(page.getByTestId("voice-status")).toContainText(/Listening|Speaking|Thinking/, { timeout: 20_000 });
  await page.getByLabel("Type to the voice agent").fill(HERO);
  await page.getByRole("button", { name: "Send typed message" }).tap();
  await expect(page.getByTestId("identity-chip")).toHaveText(/Verified/, { timeout: 40_000 });
  expect(await noHScroll(page)).toBe(true);
});

test("the observability drawer opens on mobile without horizontal overflow", async ({ page }) => {
  await open(page);
  await page.getByTestId("drawer-toggle").tap();
  await expect(page.getByTestId("drawer")).toBeVisible();
  expect(await noHScroll(page)).toBe(true);
});
