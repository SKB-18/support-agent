// Not part of the normal run: `SHOTS=1 npx playwright test screenshots` regenerates the README images in docs/img.
import path from "node:path";
import { test } from "@playwright/test";
import { ask, HERO, open } from "./helpers";

const out = (n: string) => path.resolve(__dirname, "../../../../docs/img", n);
test.skip(!process.env.SHOTS, "set SHOTS=1");
test.use({ viewport: { width: 1440, height: 900 }, permissions: ["microphone"], launchOptions: { args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"] } });

test("readme screenshots", async ({ page }) => {
  await open(page);
  await page.screenshot({ path: out("empty.png") });
  await ask(page, HERO, 1);
  await page.screenshot({ path: out("tools.png") });
  await page.getByTestId("drawer-toggle").click();
  await page.screenshot({ path: out("drawer.png") });
  await page.getByRole("tab", { name: "Guardrails" }).click();
  await page.getByTestId("mode-voice").click();
  await page.getByLabel("Type to the voice agent").fill("What happens if my payment fails?");
  await page.getByRole("button", { name: "Send typed message" }).click();
  await page.waitForTimeout(3000);
  await page.screenshot({ path: out("voice.png") });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.getByTestId("voice-end").click();
  await page.getByRole("radio", { name: "Dark theme" }).click();
  await page.screenshot({ path: out("dark.png") });
});
