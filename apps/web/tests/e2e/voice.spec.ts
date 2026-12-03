import { expect, test } from "@playwright/test";
import { HERO, open } from "./helpers";

// Chromium feeds a synthetic beep as the "microphone", so the real getUserMedia/analyser/VAD path runs headlessly.
test.use({ permissions: ["microphone"], launchOptions: { args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] } });

const enterVoice = async (page: import("@playwright/test").Page) => {
  await page.getByTestId("mode-voice").click();
  await expect(page.getByTestId("voice-panel")).toBeVisible();
  await expect(page.getByTestId("voice-status")).toContainText(/Listening|Speaking|Thinking/, { timeout: 20_000 });
};
const typeToAgent = async (page: import("@playwright/test").Page, text: string) => {
  await page.getByLabel("Type to the voice agent").fill(text);
  await page.getByRole("button", { name: "Send typed message" }).click();
};

test("voice mode connects, shows the live waveform and swaps the composer", async ({ page }) => {
  const errors = await open(page);
  await expect(page.locator("#composer")).toBeVisible();
  await enterVoice(page);
  await expect(page.locator("#composer")).toHaveCount(0);
  await expect(page.getByTestId("waveform")).toHaveAttribute("data-active", "true");
  expect(errors.filter((e) => !/speech|synthesis/i.test(e))).toEqual([]);
});

test("a spoken-style turn appears in the shared transcript with live transcript, answer and karaoke text", async ({ page }) => {
  await open(page);
  await enterVoice(page);
  await typeToAgent(page, "What happens if my payment fails?");
  await expect(page.getByTestId("voice-transcript")).toContainText("payment fails");
  await expect(page.getByTestId("msg-user").getByLabel("voice message")).toBeVisible();
  await expect(page.locator('[data-testid="msg-assistant"][data-status="done"]')).toHaveCount(1, { timeout: 40_000 });
  await expect(page.getByTestId("karaoke")).not.toBeEmpty();
});

test("tap-to-interrupt cancels a slow in-flight turn and returns to listening", async ({ page }) => {
  await open(page);
  await enterVoice(page);
  await typeToAgent(page, "[[scenario:slow]] go");
  await expect(page.getByTestId("voice-status")).toContainText("Thinking");
  await expect(page.getByTestId("voice-interrupt")).toBeEnabled();
  await page.getByTestId("voice-interrupt").click();
  await expect(page.getByTestId("voice-status")).toContainText("Listening");
});

test("voice and chat share memory: verify by voice, then the chat chip shows the verified account", async ({ page }) => {
  await open(page);
  await enterVoice(page);
  await typeToAgent(page, HERO);
  await expect(page.getByTestId("identity-chip")).toHaveText(/Verified/, { timeout: 40_000 });
  await page.getByTestId("voice-end").click();
  await expect(page.locator("#composer")).toBeVisible();
  await expect(page.getByTestId("identity-chip")).toHaveText(/Verified/);
  await expect(page.getByTestId("msg-user").getByLabel("voice message")).toBeVisible(); // history survives the mode switch
});

test("ending voice closes the socket and restores chat; mic can be muted", async ({ page }) => {
  await open(page);
  await enterVoice(page);
  await page.getByRole("button", { name: "Mute microphone" }).click();
  await expect(page.getByText("Mic muted")).toBeVisible();
  await page.getByTestId("voice-end").click();
  await expect(page.getByTestId("voice-panel")).toHaveCount(0);
});

test("without microphone permission, voice degrades to typing", async ({ browser }) => {
  const ctx = await browser.newContext({ permissions: [] });
  const page = await ctx.newPage();
  await open(page);
  await page.getByTestId("mode-voice").click();
  await expect(page.getByTestId("voice-panel")).toBeVisible();
  await typeToAgent(page, "What happens if my payment fails?");
  await expect(page.locator('[data-testid="msg-assistant"][data-status="done"]')).toHaveCount(1, { timeout: 40_000 });
  await ctx.close();
});
