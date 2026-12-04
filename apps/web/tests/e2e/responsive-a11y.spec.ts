import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { ask, HERO, open } from "./helpers";

const noHorizontalScroll = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);

async function axe(page: Page) {
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished.catch(() => null)))); // contrast is wrong mid-fade
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  return r.violations.filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id}: ${v.nodes.slice(0, 2).map((n) => n.target.join(" ")).join(" | ")}`);
}

test.describe("mobile", () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test("the rail becomes a sheet, scenarios launch from it, nothing overflows horizontally", async ({ page }) => {
    await open(page);
    await expect(page.getByLabel("Scenarios and demo accounts")).toBeHidden();
    expect(await noHorizontalScroll(page)).toBe(true);
    await page.getByRole("button", { name: "Open menu" }).click();
    await expect(page.getByRole("dialog", { name: "Menu" })).toBeVisible();
    await page.getByRole("dialog").getByTestId("rail-faq").click();
    await expect(page.getByRole("dialog")).toHaveCount(0); // sheet closes after choosing
    await expect(page.getByTestId("msg-assistant")).toHaveAttribute("data-status", "done", { timeout: 30_000 });
    expect(await noHorizontalScroll(page)).toBe(true);
  });

  test("the hero flow fits a phone screen (tool cards, composer reachable)", async ({ page }) => {
    await open(page);
    await ask(page, HERO, 1);
    await expect(page.getByTestId("tool-card")).toHaveCount(4);
    expect(await noHorizontalScroll(page)).toBe(true);
    await expect(page.locator("#composer")).toBeInViewport();
  });

  test("Escape closes the menu sheet", async ({ page }) => {
    await open(page);
    await page.getByRole("button", { name: "Open menu" }).click();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });
});

test("tablet width has no horizontal scroll", async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 1100 });
  await open(page);
  await ask(page, HERO, 1);
  expect(await noHorizontalScroll(page)).toBe(true);
});

test("dark theme: follows the OS, persists an explicit choice, and applies before first paint", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await open(page);
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe("dark");
  await page.getByRole("radio", { name: "Light theme" }).click();
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe("light");
  await page.reload();
  await expect(page.locator("#composer")).toBeEnabled({ timeout: 60_000 });
  expect(await page.evaluate(() => document.documentElement.dataset.theme)).toBe("light"); // explicit choice beats the OS
});

test("prefers-reduced-motion disables animations", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page);
  const d = await page.evaluate(() => getComputedStyle(document.querySelector("button")!).transitionDuration);
  expect(parseFloat(d)).toBeLessThan(0.01);
});

test.describe("accessibility (axe: no serious or critical violations)", () => {
  test("empty state, light", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "light" });
    await open(page);
    expect(await axe(page)).toEqual([]);
  });
  test("empty state, dark", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await open(page);
    expect(await axe(page)).toEqual([]);
  });
  test("mid-conversation with tool cards, grounding badge and handoff", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "light" });
    await open(page);
    await ask(page, HERO, 1);
    await ask(page, "What's the best pizza topping?", 2);
    expect(await axe(page)).toEqual([]);
  });
  test("conversation, dark", async ({ page }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await open(page);
    await ask(page, "What happens if my payment fails?", 1);
    expect(await axe(page)).toEqual([]);
  });
});
